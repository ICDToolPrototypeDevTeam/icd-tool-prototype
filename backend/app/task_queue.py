# -*- coding: utf-8 -*-
"""业务用户按账号 FIFO 队列（Celery 模式）。

目标：业务用户同一时刻仍只运行 1 个任务，但可以连续提交多个任务；多余任务
等待，前一个任务结束后自动开始下一个（先进先出）。

实现要点：

- 账号是否串行由 ``Job.serialize_per_user`` 决定（管理员为 ``False``，直接
  走原入队路径）；``Job.user_queue_waiting=True`` 表示该任务正在账号队列中
  等待，尚未投递到 Celery，不占用运行槽位；
- 「占用账号运行槽位」的定义：同账号、需串行、状态为 ``pending``/``running``
  且不是 ``user_queue_waiting``（包含已投递 Celery 但还未被 Worker 领取的
  ``pending`` 任务，避免同账号两个任务同时被不同 Worker 领取）；
- 状态权威仍是各任务目录下的 ``job.json``（API 与 Worker 共享输出卷），
  每次检查/推进都从磁盘 manifest 读，因此 Worker 任务结束、API 终止任务、
  进程重启后都能基于同一份事实推进队列；
- 「检查 + 推进 + 投递」在 Redis 分布式锁内完成（API 与 Worker 多进程）；
  单 API / 无 Redis（inline）模式不走本模块（inline 见 ``job_scheduler``）；
- 触发推进的时机：
  1. 新任务提交 / 续跑（``submit_job``）；
  2. Worker 任务结束（``app.execution.tasks`` finally 调 ``on_job_terminal``）；
  3. API 终止 / 强制终止 / 放弃任务后（路由在同锁内更新终态并推进）；
  4. reaper 收尾失联任务后；
  5. API 启动扫描后以及后台周期性兜底巡检（``start_promoter``），覆盖
     Worker 被 OOM/强杀、强制退出未跑 finally 等场景。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from app.execution import config as execution_config
from app.execution import control
from app.execution import dispatcher
from app.job_manager import MANIFEST_NAME, Job, JobStatus
from app.v4.config import get_output_root

# 排队中的业务任务提示文案（前端任务状态 / 未完成任务列表直接展示）。
QUEUE_WAIT_MESSAGE = (
    "当前账号已有任务在执行，本任务已排队，等待前一个任务完成后自动开始"
)
QUEUE_RETRY_MESSAGE = (
    "当前账号已有任务在执行，本任务已排队（调度服务暂不可用，稍后自动重试）"
)

_DISPATCH_LOCK_KEY = "icd:queue:dispatch_lock"
_DISPATCH_LOCK_TTL_MS = 60_000
_DISPATCH_LOCK_WAIT_S = 5.0
PROMOTE_INTERVAL_S = 10.0

_ACTIVE_STATUSES = frozenset({JobStatus.PENDING, JobStatus.RUNNING})

# 同一线程内 guard_for 可重入（路由持锁后调 on_job_terminal 不能再抢同一把锁）
_guard_state = threading.local()


@contextmanager
def _dispatch_lock() -> Iterator[None]:
    """Redis 分布式锁，串行化 API / Worker 的队列检查与推进。"""
    token = uuid.uuid4().hex
    deadline = time.monotonic() + _DISPATCH_LOCK_WAIT_S
    while True:
        try:
            acquired = control.acquire_lock(
                _DISPATCH_LOCK_KEY, token, _DISPATCH_LOCK_TTL_MS
            )
        except control.RedisUnavailable as exc:
            raise dispatcher.QueueUnavailable(f"任务队列不可用: {exc}") from exc
        if acquired:
            break
        if time.monotonic() >= deadline:
            raise dispatcher.QueueUnavailable("任务调度锁繁忙，请稍后重试")
        time.sleep(0.02)
    try:
        yield
    finally:
        try:
            control.release_lock(_DISPATCH_LOCK_KEY, token)
        except control.RedisUnavailable as exc:
            print(
                f"[queue] release dispatch lock failed: {exc}",
                file=sys.stderr,
            )


@contextmanager
def guard_for(job: Optional[Job]) -> Iterator[None]:
    """业务用户 Celery 任务的账号队列锁（非业务 / 非 Celery 为空操作）。

    终止 / 放弃等入口在修改 manifest 与推进下一个排队任务时持有该锁，避免
    「用户刚取消排队任务，调度恰好把它投递出去」的竞态；同线程内可重入。
    """
    if (
        job is None
        or not execution_config.use_celery()
        or not job.serialize_per_user
        or not job.owner_id
    ):
        yield
        return
    if getattr(_guard_state, "depth", 0) > 0:
        yield
        return
    with _dispatch_lock():
        _guard_state.depth = 1
        try:
            yield
        finally:
            _guard_state.depth = 0


def _v4_root() -> Path:
    return get_output_root() / "v4"


def _load_jobs() -> list[Job]:
    """读取全部任务 manifest（只取能解析的；损坏 / 被删除的目录跳过）。"""
    root = _v4_root()
    if not root.is_dir():
        return []
    try:
        manifests = list(root.glob(f"*/{MANIFEST_NAME}"))
    except OSError:
        return []
    jobs: list[Job] = []
    for manifest in manifests:
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            jobs.append(Job.from_manifest(data, manifest.parent))
        except Exception:  # noqa: BLE001 — 单个坏 manifest 不影响其他任务
            continue
    return jobs


def _is_occupying(job: Job) -> bool:
    """该任务是否占用所属账号的运行槽位。"""
    return (
        job.serialize_per_user
        and job.status in _ACTIVE_STATUSES
        and not job.user_queue_waiting
    )


def _owner_has_active(
    owner_id: str, jobs: list[Job], *, exclude_job_id: Optional[str] = None
) -> bool:
    return any(
        job.job_id != exclude_job_id
        and job.owner_id == owner_id
        and _is_occupying(job)
        for job in jobs
    )


def _queue_sort_key(job: Job) -> tuple:
    queued = job.queued_at or job.created_at
    return (queued, job.created_at, job.job_id)


def _queued_candidates(
    owner_id: str, jobs: list[Job], *, exclude_job_id: Optional[str] = None
) -> list[Job]:
    """该账号正在排队的任务，按入队时间 FIFO。"""
    candidates = [
        job
        for job in jobs
        if job.job_id != exclude_job_id
        and job.owner_id == owner_id
        and job.serialize_per_user
        and job.status == JobStatus.PENDING
        and job.user_queue_waiting
    ]
    candidates.sort(key=_queue_sort_key)
    return candidates


def _queue_job(job: Job) -> None:
    """把任务标记为排队中并落盘（不投递 Celery）。

    预先调用 ``control.prepare`` 清掉上一轮可能残留的 cancel/force/abandon
    意图（续跑一个曾被终止的排队任务时尤其重要），否则 API 读取控制面快照
    会把排队中的任务误显示为已终止。
    """
    try:
        control.prepare(job.job_id, job.run_token)
    except control.RedisUnavailable as exc:
        raise dispatcher.QueueUnavailable(f"任务队列不可用: {exc}") from exc
    job.user_queue_waiting = True
    job.queued_at = datetime.now(timezone.utc)
    job.update(JobStatus.PENDING, QUEUE_WAIT_MESSAGE)


def _dispatch_queued(job: Job) -> bool:
    """把队首任务投递到 Celery；失败时恢复排队状态等待下次重试。"""
    previous_queued_at = job.queued_at
    job.user_queue_waiting = False
    job.queued_at = None
    try:
        dispatcher.submit_reverse(job)
        return True
    except dispatcher.QueueUnavailable as exc:
        job.user_queue_waiting = True
        job.queued_at = previous_queued_at or datetime.now(timezone.utc)
        try:
            job.update(JobStatus.PENDING, QUEUE_RETRY_MESSAGE)
        except Exception:  # noqa: BLE001 — 回写失败不掩盖调度失败
            pass
        print(
            f"[queue] dispatch queued job {job.job_id} failed: {exc}",
            file=sys.stderr,
        )
        return False


def _promote_owner_locked(owner_id: str, jobs: list[Job]) -> bool:
    """调用方必须已持有调度锁：空闲则投递该账号队首任务。"""
    if _owner_has_active(owner_id, jobs):
        return False
    candidates = _queued_candidates(owner_id, jobs)
    if not candidates:
        return False
    return _dispatch_queued(candidates[0])


def submit_job(job: Job) -> None:
    """Celery 模式统一提交入口（新任务 / 续跑）。

    - 管理员 / 不串行任务：直接调用 ``dispatcher.submit_reverse``，语义不变；
    - 业务用户：该账号当前没有已投递任务且没有等待队列 → 立即投递；否则进入
      账号队列；若存在「无活动任务但有排队任务」的异常遗留，先推进队首。
    """
    if not execution_config.use_celery():
        raise RuntimeError("submit_job 只用于 Celery 执行模式")

    job.user_queue_waiting = False
    job.queued_at = None
    if not job.serialize_per_user or not job.owner_id:
        dispatcher.submit_reverse(job)
        return

    owner_id = str(job.owner_id)
    with guard_for(job):
        jobs = _load_jobs()
        busy = _owner_has_active(owner_id, jobs, exclude_job_id=job.job_id)
        existing = _queued_candidates(owner_id, jobs, exclude_job_id=job.job_id)
        if busy or existing:
            _queue_job(job)
            if not busy:
                # 队列遗留（上一进程异常退出等）：先按 FIFO 推进原队首
                _promote_owner_locked(owner_id, _load_jobs())
            return
        dispatcher.submit_reverse(job)


def on_job_terminal(job: Optional[Job]) -> None:
    """任务结束后推进所属账号的下一个排队任务（失败由周期巡检兜底）。"""
    if (
        job is None
        or not execution_config.use_celery()
        or not job.serialize_per_user
        or not job.owner_id
    ):
        return
    try:
        with guard_for(job):
            _promote_owner_locked(str(job.owner_id), _load_jobs())
    except dispatcher.QueueUnavailable as exc:
        print(
            f"[queue] promote after job {job.job_id} failed: {exc}",
            file=sys.stderr,
        )


def reconcile_all() -> int:
    """周期性兜底：为「有排队任务且无活动任务」的账号各推进队首；返回推进数。"""
    if not execution_config.use_celery():
        return 0
    try:
        with _dispatch_lock():
            jobs = _load_jobs()
            owners = sorted(
                {
                    job.owner_id
                    for job in jobs
                    if job.owner_id
                    and job.serialize_per_user
                    and job.status == JobStatus.PENDING
                    and job.user_queue_waiting
                }
            )
            promoted = 0
            for owner_id in owners:
                if _owner_has_active(owner_id, jobs):
                    continue
                if _promote_owner_locked(owner_id, jobs):
                    promoted += 1
            return promoted
    except dispatcher.QueueUnavailable as exc:
        print(f"[queue] reconcile skipped: {exc}", file=sys.stderr)
        return 0


def start_promoter(interval_s: float = PROMOTE_INTERVAL_S) -> threading.Event:
    """启动后台队列兜底巡检线程，返回停止事件（lifespan 结束时 set）。"""
    stop = threading.Event()

    def _loop() -> None:
        while not stop.wait(interval_s):
            try:
                count = reconcile_all()
                if count:
                    print(f"[queue] promoted {count} queued job(s)")
            except Exception as exc:  # noqa: BLE001 — 巡检线程不能死
                print(
                    f"[queue] promoter unexpected error: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )

    threading.Thread(target=_loop, daemon=True, name="user-queue-promoter").start()
    return stop

# -*- coding: utf-8 -*-
"""V4.0 任务状态管理。

Job 状态默认只在内存；当调用方通过 ``Job.set_dir()`` 绑定了任务输出目录（API
路径），此后每次状态变更都会额外原子写一份 ``job.json`` manifest，使进程重启
后仍能重建任务并支持「继续 / 放弃」。CLI 等未绑定目录的调用方行为与之前完全
一致（不落盘）。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

from app.execution import config as execution_config
from app.job_log import current_job


MANIFEST_NAME = 'job.json'
MANIFEST_SCHEMA_VERSION = 1

# set_progress 的落盘节流窗口：每个 case 都写一次磁盘会让 12 万条场景产生
# 大量原子写；阶段切换或超过该间隔才落盘（内存值始终即时更新）。
PROGRESS_PERSIST_INTERVAL_S = 5.0

# token 累加的落盘节流窗口。每次 LLM 响应都可能调用 add_token_usage，
# 若逐次写盘，长任务会产生大量原子写；前端读取的是内存值，不受影响。
TOKEN_PERSIST_INTERVAL_S = 5.0

# 终态：进入后写入 finished_at
_TERMINAL_STATUSES = frozenset({
    'completed', 'failed', 'canceled', 'abandoned',
})

# 保护 manifest 写盘（写盘来自管线线程，启动扫描来自主线程）
_LOCK = threading.Lock()


class JobStatus(str, Enum):
    PENDING = 'pending'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'
    # 进程重启时由启动扫描写入：任务未跑完，进程就消失了
    INTERRUPTED = 'interrupted'
    # 用户主动放弃继续（不删除任何文件）
    ABANDONED = 'abandoned'
    # 用户在前端主动终止（不删除任何文件；与 ABANDONED 语义不同：
    # ABANDONED 指「中断任务被用户放弃」，本状态指「运行中的任务被终止」）
    CANCELED = 'canceled'


class JobCancelled(BaseException):
    """用户请求终止任务。

    刻意继承 ``BaseException`` 而非 ``Exception``：仓库内存在十余处
    ``except Exception`` 兜底（``comparison/semantic_judge.py``、
    ``comparison/re_review.py``、``matching/hlr_labeler.py`` 等）。若继承
    ``Exception``，取消会被这些兜底吞成「一条失败判定」，取消静默失效。
    与 ``KeyboardInterrupt`` / ``asyncio.CancelledError`` 的处理惯例一致。

    调用方必须**先**捕获 ``JobCancelled``，再捕获 ``Exception``。
    """


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp, path)


def _parse_dt(raw, fallback):
    if not isinstance(raw, str) or not raw:
        return fallback
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return fallback


def _restore_token_usage(job: 'Job', raw_token_usage) -> None:
    """把 manifest 的 token_usage 恢复到 Job（兼容旧式裸数字 / 布尔值）。

    旧 manifest 没有该键 → 不标记为已统计（前端/报告显示为空）；
    新 manifest 即使是 0 也标记（MOCK 的 0 是有效值）。
    """
    job.token_usage_tracked = True
    raw_by_provider = None
    if isinstance(raw_token_usage, dict):
        raw_total = raw_token_usage.get('total_tokens')
        raw_by_provider = raw_token_usage.get('by_provider')
    elif isinstance(raw_token_usage, bool):
        raw_total = None
    elif isinstance(raw_token_usage, (int, float)):
        raw_total = raw_token_usage
    else:
        raw_total = None
    try:
        job.total_tokens = max(0, int(raw_total)) if raw_total is not None else 0
    except (TypeError, ValueError):
        job.total_tokens = 0
    # 旧 manifest 只有 total_tokens：分项为空，单模型报告回落到 0。
    restored: dict[str, int] = {}
    if isinstance(raw_by_provider, dict):
        for key, value in raw_by_provider.items():
            if not isinstance(key, str) or not key.strip() or isinstance(value, bool):
                continue
            try:
                amount = int(value)
            except (TypeError, ValueError):
                continue
            if amount > 0:
                restored[key.strip()] = amount
    job.tokens_by_provider = restored


def _clean_owner(value: object) -> Optional[str]:
    """归属字段只接受字符串；缺失 / 非法类型一律归一为 None（未归属）。"""
    return value if isinstance(value, str) else None


class Job:
    def __init__(
        self,
        task_type: str = "correctness",
        owner_id: str | None = None,
        owner_username: str | None = None,
        serialize_per_user: bool = False,
    ):
        self.job_id: str = str(uuid.uuid4())
        self.task_type: str = task_type          # "correctness" | "completeness"
        # —— 归属（创建时由登录用户写入；随 manifest 持久化）——
        # owner_id 是权限判断键；owner_username 冗余保存，仅用于展示。
        # 旧 manifest / CLI 场景没有归属 → None（未归属，后续按管理员可见处理）。
        self.owner_id: Optional[str] = _clean_owner(owner_id)
        self.owner_username: Optional[str] = _clean_owner(owner_username)
        # —— 按账号串行执行 / 排队（任务队列；随 manifest 持久化）——
        # 业务用户同一时刻只运行 1 个任务，可继续提交多个进入队列；
        # 管理员不串行（serialize_per_user=False）。
        self.serialize_per_user: bool = bool(serialize_per_user)
        # True = 已在账号队列中等待（尚未投递到 Celery / 执行层），不占用运行槽位。
        self.user_queue_waiting: bool = False
        self.queued_at: Optional[datetime] = None
        self.status: JobStatus = JobStatus.PENDING
        self.message: Optional[str] = None
        self.created_at: datetime = datetime.now(timezone.utc)
        self.updated_at: datetime = datetime.now(timezone.utc)
        self.result: Optional[dict] = None
        # 任务输出目录与参数快照；为 None 时不落盘（CLI 场景）
        self.job_dir: Optional[Path] = None
        self.params: dict = {}
        # 恢复运行标记与实时复用计数（API 路径使用；随 manifest 持久化）
        self.resumed: bool = False
        self.reuse: Optional[dict] = None
        # —— Token 用量（累计整个任务；随 manifest 持久化）——
        # 只存总量：一次真实 LLM 响应的 usage 计一次，续跑后继续累加。
        self.total_tokens: int = 0
        # 分 provider 用量（反向单模型报告用）：provider 名 → 累计 token。
        # 正向只有一份报告，不需要分模型统计（set_token_usage 只写总量）。
        self.tokens_by_provider: dict[str, int] = {}
        # 是否启用统计（仅内存）：API 任务在 _begin_job_run 置 True；
        # CLI 未绑定任务、旧 manifest 无该字段时为 False，报告据此决定是否写
        # Token 用量行 —— 不能把「未统计」伪装成 0。
        self.token_usage_tracked: bool = False
        # —— 可观测性与任务控制（Issue：服务器可观测与任务控制）——
        # 结构化进度：由 pipeline 每步 / 每 case 上报，避免从 message 正则解析
        self.progress: Optional[dict] = None
        # 结构化失败信息：{category, title, stage, ..., hint, at}
        self.error: Optional[dict] = None
        # 本次运行是否 MOCK 模式（结果页据此提示「模拟数据不可用于验收」）
        self.mock: bool = False
        self.finished_at: Optional[datetime] = None
        # 取消：Event 供管线检查点轮询，cancel_requested 供前端展示「正在终止…」
        self.cancel_event = threading.Event()
        self.cancel_requested: bool = False
        # 强制终止（不等待检查点）：hard_killed 后本任务的一切回写都被忽略；
        # thread_ident 是本任务管线线程的 ident，供注入 JobCancelled
        self.hard_killed: bool = False
        self.thread_ident: Optional[int] = None
        # 队列代次票据（仅内存，多输入批量并行 Step 2）：由
        # :func:`app.job_scheduler.submit` 每次入队时写入；工作线程出队时比对，
        # 不一致说明这张票已被「终止后又继续」的重新入队取代，跳过执行 ——
        # 防止同一任务被两张票跑两遍（见 app/job_scheduler.py）
        self.queue_token: Optional[object] = None
        # 跨进程运行代次票据（Celery 模式）：每次 launch / 续跑生成新的随机值，
        # 随 manifest 落盘。队列里的旧消息、旧 Worker 的心跳都按它识别并丢弃，
        # 防止「终止后又继续」的任务被上一轮消息再跑一遍。
        self.run_token: str = ""
        # 节流窗口的起点取「构造时刻」：若取 0.0，首条进度必然满足
        # ``now - 0.0 >= 5.0``（time.monotonic 是系统运行时长），
        # 于是每个任务的第一次上报都会写盘，节流对首个 case 形同虚设。
        self._last_progress_persist: float = time.monotonic()
        # token 累加可能来自多个模型调用线程：锁内只做加法，落盘在锁外。
        self._token_lock = threading.Lock()
        self._last_token_persist: float = time.monotonic()
        # 进度线程与 token 线程都会写同一份 job.json：把「构造 payload + 原子写」
        # 整体串行化，避免旧 payload 在新值之后落盘、把 token 写回旧值。
        self._persist_lock = threading.Lock()
        # 反向管线 case 并行后，多个线程会同时 set_progress：progress 的
        # 复制-修改-赋值必须串行，否则后写的线程可能用旧快照覆盖新进度。
        self._progress_lock = threading.Lock()
        # 复用计数回调在锁外执行，并行时可能乱序到达；锁 + 单调合并保证
        # 前端看到的 reused/rerun 不会倒退。
        self._reuse_lock = threading.Lock()

    def set_dir(self, job_dir: Path, params: dict) -> None:
        """绑定输出目录与任务参数快照，并立即落盘 manifest。

        参数快照只存相对 job_dir 的路径 + 不可从产物反推的运行参数
        （judge_providers / use_mock_llm / controller_profile 等），
        供进程重启后按原参数重建任务。
        """
        self.job_dir = Path(job_dir)
        self.params = dict(params)
        self._persist()

    def _persist(self) -> None:
        """原子写 manifest；任何 I/O / 序列化异常都不得影响任务本身。

        ``set_progress`` 在管线热循环里被每个 case 调用一次，落盘失败（磁盘满、
        输出目录被删、Windows 文件锁、值不可序列化）若向上抛，会被 ``runner``
        的 ``except Exception`` 转成 FAILED —— 进度持久化失败就影响了主流程。
        因此与 :meth:`app.job_log.LogBuffer._persist` 一致，静默降级为「仅内存」。
        """
        if self.job_dir is None:
            return
        path = self.job_dir / MANIFEST_NAME
        try:
            # 每 Job 一把锁：进度线程与 token 线程并发写时，构造 payload 与
            # 原子写必须是一个整体，否则旧快照可能后落盘、覆盖更大的 token 值。
            with self._persist_lock:
                with self._token_lock:
                    total_tokens = max(0, int(self.total_tokens))
                    by_provider = {
                        str(key): max(0, int(value))
                        for key, value in self.tokens_by_provider.items()
                    }
                payload = {
                    'schema_version': MANIFEST_SCHEMA_VERSION,
                    'job_id': self.job_id,
                    'task_type': self.task_type,
                    'owner_id': self.owner_id,
                    'owner_username': self.owner_username,
                    'serialize_per_user': self.serialize_per_user,
                    'user_queue_waiting': self.user_queue_waiting,
                    'queued_at': self.queued_at.isoformat() if self.queued_at else None,
                    'status': self.status.value,
                    'message': self.message,
                    # 结果必须落盘：Celery 模式下 API 与 Worker 不在同一进程，
                    # 结果页只能从共享卷重建（计数无法从 87.9MB 的中间 JSON 反读）。
                    'result': self.result,
                    'run_token': self.run_token,
                    'created_at': self.created_at.isoformat(),
                    'updated_at': self.updated_at.isoformat(),
                    'params': self.params,
                    'resumed': self.resumed,
                    'reuse': self.reuse,
                    'progress': self.progress,
                    'error': self.error,
                    'mock': self.mock,
                    'finished_at': self.finished_at.isoformat() if self.finished_at else None,
                    'cancel_requested': self.cancel_requested,
                    'token_usage': {
                        'total_tokens': total_tokens,
                        'by_provider': by_provider,
                    },
                }
                text = json.dumps(payload, indent=2, ensure_ascii=False)
                with _LOCK:
                    _atomic_write(path, text)
        except Exception:  # noqa: BLE001 — 磁盘满 / 权限不足 / 目录被删时静默降级为「仅内存」
            pass

    def update(self, status: JobStatus, message: Optional[str] = None):
        if self.hard_killed:
            # 强制终止后：线程可能还卡在某个 C 调用里多跑一会儿，它的回写
            # 一律忽略——否则状态会被改回 running/completed，半成品会被当成结果
            return
        self.status = status
        if message is not None:
            self.message = message
        self.updated_at = datetime.now(timezone.utc)
        if status.value in _TERMINAL_STATUSES:
            self.finished_at = self.updated_at
        self._persist()

    def set_reuse_stats(self, reused: int, rerun: int) -> None:
        """更新恢复运行的实时复用计数并落盘（管线每完成一个 case 调用一次）。

        并发 case 下 ``ReuseTracker`` 的回调可能在锁外乱序到达：计数只允许
        单调增加，避免较早的快照后落盘把前端数字改小。
        """
        try:
            new_reused = max(0, int(reused))
            new_rerun = max(0, int(rerun))
        except (TypeError, ValueError):
            return
        with self._reuse_lock:
            current = self.reuse or {}
            try:
                old_reused = max(0, int(current.get('reused', 0)))
            except (TypeError, ValueError):
                old_reused = 0
            try:
                old_rerun = max(0, int(current.get('rerun', 0)))
            except (TypeError, ValueError):
                old_rerun = 0
            self.reuse = {
                'reused': max(old_reused, new_reused),
                'rerun': max(old_rerun, new_rerun),
            }
            self.updated_at = datetime.now(timezone.utc)
        self._persist()

    def _token_should_flush(self, force_flush: bool) -> bool:
        """判断本次 token 变更是否需要落盘（调用方必须已持有 ``_token_lock``）。"""
        now = time.monotonic()
        terminal = self.status.value in _TERMINAL_STATUSES
        if force_flush or terminal or (now - self._last_token_persist) >= TOKEN_PERSIST_INTERVAL_S:
            self._last_token_persist = now
            return True
        return False

    def add_token_usage(
        self,
        total: int,
        *,
        provider: Optional[str] = None,
        force_flush: bool = False,
    ) -> int:
        """累加本次 LLM 响应消耗的 token（增量，线程安全）。

        刻意不受 ``hard_killed`` 限制：强制终止后迟到的调用仍真实消耗了 token，
        数字应如实记录；本方法也不改 ``updated_at``，避免让已终止的任务看起来
        又活动过。

        ``total`` 非法或为负时按 0 处理（仍标记为已统计：MOCK 的 0 也是有效值）。
        传入 ``provider`` 时同步累加该 provider 的分项用量（反向单模型报告用）；
        分项是旁路信息，解析失败不影响总量。返回累加后的总量。
        """
        try:
            delta = int(total)
        except (TypeError, ValueError):
            delta = 0
        if delta < 0:
            delta = 0
        provider_key = provider.strip() if isinstance(provider, str) else ""
        with self._token_lock:
            self.total_tokens = max(0, int(self.total_tokens) + delta)
            if provider_key and delta > 0:
                self.tokens_by_provider[provider_key] = (
                    max(0, int(self.tokens_by_provider.get(provider_key, 0))) + delta
                )
            self.token_usage_tracked = True
            current = self.total_tokens
            should_flush = self._token_should_flush(force_flush)
        if should_flush:
            self._persist()
        return current

    def token_usage_snapshot(self) -> tuple[int, dict[str, int]]:
        """取「总量 + 分 provider 用量」的一致快照（报告生成用）。

        在同一把锁内复制，避免报告生成期间迟到的调用让总量与分项互相对不上。
        """
        with self._token_lock:
            total = max(0, int(self.total_tokens))
            by_provider = {
                str(key): max(0, int(value))
                for key, value in self.tokens_by_provider.items()
            }
        return total, by_provider

    def set_token_usage(self, total: int, *, force_flush: bool = False) -> int:
        """绝对赋值 token 总量（正向管线对账用；线程安全）。

        只用于「同一任务已有一个更可靠的累计值」的场景，不能与
        :meth:`add_token_usage` 混用来累加同一批调用，否则会重复计数。
        """
        try:
            value = max(0, int(total))
        except (TypeError, ValueError):
            value = 0
        with self._token_lock:
            self.total_tokens = value
            self.token_usage_tracked = True
            should_flush = self._token_should_flush(force_flush)
        if should_flush:
            self._persist()
        return value

    def set_progress(
        self,
        *,
        message: Optional[str] = None,
        stage: Optional[str] = None,
        stage_index: Optional[int] = None,
        stage_total: Optional[int] = None,
        case_index: Optional[int] = None,
        case_total: Optional[int] = None,
        force_flush: bool = False,
    ) -> None:
        """上报结构化进度。内存立即更新；job.json 按窗口节流落盘。

        ``message`` 与既有契约一致（``_parse_progress`` 仍在解析它），额外的
        stage_* / case_* 字段让前端不必再靠正则从 message 里猜。
        """
        should_flush = False
        with self._progress_lock:
            if self.hard_killed:
                # 已强制终止：不让「正在生成报告」之类的进度文字盖在已终止的任务上
                return
            if message is not None:
                self.message = message
            progress = dict(self.progress or {})
            for key, value in (
                ('stage', stage),
                ('stage_index', stage_index),
                ('stage_total', stage_total),
                ('case_index', case_index),
                ('case_total', case_total),
            ):
                if value is not None:
                    progress[key] = value
            progress['message'] = self.message
            self.progress = progress
            self.updated_at = datetime.now(timezone.utc)

            now = time.monotonic()
            if force_flush or (now - self._last_progress_persist) >= PROGRESS_PERSIST_INTERVAL_S:
                self._last_progress_persist = now
                should_flush = True
        if should_flush:
            self._persist()

    def set_error(self, error: dict) -> None:
        """记录结构化失败信息；``result`` 已存在时同步刷新其 ``errors`` 字段。

        刻意**不**为不存在的 ``result`` 建字典：取消的任务不得留下任何
        ``job.result``，否则半成品有被当作结果展示的风险（spec §6.C）。
        """
        if self.hard_killed:
            # 强制终止后的异常来自我们自己的注入，不是真实失败信息，不覆盖终止说明
            return
        self.error = dict(error)
        if self.result is not None:
            self.result['errors'] = [
                f"{error.get('error_type', 'Error')}: {error.get('message', '')}"
            ]
        self.updated_at = datetime.now(timezone.utc)
        self._persist()

    def request_cancel(self) -> None:
        """请求终止任务（协作式：管线在检查点抛出 JobCancelled）。

        **不覆盖** ``self.message``：前端仍靠它解析「当前在第几步」。
        """
        self.cancel_event.set()
        self.cancel_requested = True
        self.updated_at = datetime.now(timezone.utc)
        self._persist()

    def raise_if_cancelled(self) -> None:
        """取消检查点：被请求取消时抛出 JobCancelled。"""
        if self.cancel_event.is_set():
            raise JobCancelled('任务已被用户终止')

    def bind_thread(self) -> None:
        """记录本任务管线线程的 ident（供强制终止注入异常）。"""
        self.thread_ident = threading.get_ident()

    def unbind_thread(self) -> None:
        """线程退出前解除绑定。

        ident 在**线程完全退出后**可能被后续线程复用，不摘掉的话，一次迟到的
        强制终止会把异常打进另一个任务（很可能是另一次「重新执行」）的线程里。
        线程的 ``finally`` 一定早于线程退出，因此这里摘掉后就不存在这个窗口。
        """
        self.thread_ident = None

    def force_cancel(self) -> bool:
        """强制终止：立即置终态，并尽力中断本任务的管线线程。

        与 :meth:`request_cancel` 的区别是**不等检查点**：适用于管线卡在没有
        检查点的地方（例如报告生成里的长循环）。完成后本任务的一切回写（状态、
        进度、错误、结果）都被 ``hard_killed`` 挡掉，因此即使线程还在某个 C 调用
        里多跑几十秒，也不会把状态改回去、更不会写出半成品结果。

        只作用于**本任务自己的**线程（按 ident 注入），不重启进程、不改全局状态、
        不影响其他任务。

        返回是否真的注入成功（无绑定线程 / 线程已结束时为 ``False``，此时任务
        仍然已经被标记为终止）。
        """
        # 先落终态再置 hard_killed：update() 自己也被 hard_killed 挡着
        self.cancel_event.set()
        self.cancel_requested = True
        self.update(JobStatus.CANCELED, '已强制终止（不保留结果，不支持续跑）')
        self.hard_killed = True
        return self._inject_cancel()

    def _inject_cancel(self) -> bool:
        """向本任务线程注入 ``JobCancelled``（CPython 私有接口，尽力而为）。

        线程正在执行的 Python 字节码边界上会立刻抛出该异常，因此纯 Python 循环
        （解析逐行、报告逐行写入）是毫秒级退出；若线程正阻塞在 C 调用 / 网络
        读取里，异常要等那次调用返回才送达——这也是本方法只承诺「尽力而为」的
        原因，任务状态不依赖它（``force_cancel`` 已先落了终态）。
        """
        ident = self.thread_ident
        if not ident:
            return False
        import ctypes

        set_async_exc = ctypes.pythonapi.PyThreadState_SetAsyncExc
        set_async_exc.argtypes = [ctypes.c_ulong, ctypes.py_object]
        set_async_exc.restype = ctypes.c_int
        try:
            # 传类而不是实例：CPython 会用无参构造，JobCancelled() 合法
            count = set_async_exc(ctypes.c_ulong(ident), ctypes.py_object(JobCancelled))
        except Exception:  # noqa: BLE001 — 注入失败不影响「已终止」这个事实
            return False
        if count > 1:
            # 不该发生：一次只应命中一个线程。命中多个说明 ident 有歧义，立即撤销
            try:
                set_async_exc(ctypes.c_ulong(ident), None)
            except Exception:  # noqa: BLE001
                pass
            return False
        return count == 1

    def clear_cancel(self) -> None:
        """复位取消标志，使任务可以再次运行（续跑已终止的任务前调用）。

        取消分两步落位：``cancel_event`` 置位 + ``cancel_requested`` 落盘。
        进程重启重建 Job 时由 ``from_manifest`` 复位，但**同一进程内**续跑一个
        已终止的任务没有这道保障 —— 不复位则续跑后的第一个检查点会立刻再抛
        ``JobCancelled``，任务刚从 ``canceled`` 转 ``running`` 就又变回去。
        """
        self.cancel_event.clear()
        self.cancel_requested = False
        # 强制终止留下的 hard_killed 也必须复位：它挡着本任务的一切状态回写，
        # 不复位的话，任务一旦被「继续」就会永远停在 canceled（用户点了继续却毫无反应）
        self.hard_killed = False
        self._persist()

    def apply_manifest_state(self, data: dict, control: Optional[dict] = None) -> None:
        """用共享卷上的 manifest（以及 Redis 控制意图）覆盖本进程内的快照。

        只在 Celery 模式下、API 进程读取任务时调用。Worker 是 manifest 的唯一
        写入者，API 端这里只读不写，避免两个进程互相覆盖。

        ``control`` 是 Redis 控制面快照：用于把「已请求终止 / 放弃」但 Worker
        还没来得及写 manifest 的短暂窗口如实展示出来。
        """
        if not isinstance(data, dict):
            return
        try:
            status = JobStatus(str(data.get('status', self.status.value)))
        except ValueError:
            status = self.status

        self.message = data.get('message', self.message)
        self.updated_at = _parse_dt(data.get('updated_at'), self.updated_at)
        if 'serialize_per_user' in data:
            self.serialize_per_user = bool(data.get('serialize_per_user'))
        self.user_queue_waiting = bool(data.get('user_queue_waiting', False))
        self.queued_at = _parse_dt(data.get('queued_at'), None)
        if 'result' in data:
            raw_result = data.get('result')
            self.result = raw_result if isinstance(raw_result, dict) else None
        raw_progress = data.get('progress')
        self.progress = raw_progress if isinstance(raw_progress, dict) else None
        raw_error = data.get('error')
        self.error = raw_error if isinstance(raw_error, dict) else None
        self.mock = bool(data.get('mock', self.mock))
        self.resumed = bool(data.get('resumed', self.resumed))
        raw_reuse = data.get('reuse')
        self.reuse = raw_reuse if isinstance(raw_reuse, dict) else None
        self.finished_at = _parse_dt(data.get('finished_at'), None)
        if 'run_token' in data:
            self.run_token = str(data.get('run_token') or '')
        if 'token_usage' in data and data.get('token_usage') is not None:
            _restore_token_usage(self, data.get('token_usage'))
        self.cancel_requested = bool(data.get('cancel_requested', False))

        if control:
            if control.get('abandon'):
                status = JobStatus.ABANDONED
            elif control.get('force') and status in (
                JobStatus.PENDING, JobStatus.RUNNING,
            ):
                status = JobStatus.CANCELED
            elif (
                control.get('cancel')
                and status == JobStatus.PENDING
                and not control.get('claimed_token')
            ):
                # 排队中且没有 Worker 占用：Worker 永远不会消费这条消息了
                status = JobStatus.CANCELED
            if (
                control.get('cancel')
                or control.get('force')
                or control.get('abandon')
            ):
                self.cancel_requested = True

        self.status = status
        if status.value in _TERMINAL_STATUSES and self.finished_at is None:
            self.finished_at = self.updated_at

    @classmethod
    def from_manifest(cls, data: dict, job_dir: Path) -> 'Job':
        """按 manifest 重建 Job；字段缺失 / 格式非法时抛异常，由调用方跳过。

        例外：归属字段缺失 / 非法不抛异常 —— 升级前的旧 manifest 没有
        ``owner_id`` / ``owner_username``，必须能按「未归属」正常恢复。
        """
        owner_id = _clean_owner(data.get('owner_id'))
        job = cls(
            task_type=data.get('task_type', 'correctness'),
            owner_id=owner_id,
            owner_username=_clean_owner(data.get('owner_username')),
            # 旧 manifest 没有该字段：有归属的旧任务一律按串行处理（保守口径，
            # 避免升级后旧任务仍在跑时又并行启动同账号新任务）；明确写入 false
            # 的才是管理员/不串行任务。
            serialize_per_user=bool(
                data.get('serialize_per_user', owner_id is not None)
            ),
        )
        job.job_id = data['job_id']
        job.status = JobStatus(data.get('status', 'pending'))
        job.message = data.get('message')
        job.user_queue_waiting = bool(data.get('user_queue_waiting', False))
        job.queued_at = _parse_dt(data.get('queued_at'), None)
        job.created_at = datetime.fromisoformat(data['created_at'])
        job.updated_at = datetime.fromisoformat(data['updated_at'])
        job.job_dir = Path(job_dir)
        job.params = data.get('params') or {}
        job.run_token = str(data.get('run_token') or '')
        raw_result = data.get('result')
        job.result = raw_result if isinstance(raw_result, dict) else None
        job.resumed = bool(data.get('resumed', False))
        raw_reuse = data.get('reuse')
        job.reuse = raw_reuse if isinstance(raw_reuse, dict) else None
        raw_progress = data.get('progress')
        job.progress = raw_progress if isinstance(raw_progress, dict) else None
        raw_error = data.get('error')
        job.error = raw_error if isinstance(raw_error, dict) else None
        job.mock = bool(data.get('mock', False))
        # token：旧 manifest 没有该键 → 不标记为已统计（前端/报告显示为空）；
        # 新 manifest 即使是 0 也标记（MOCK 的 0 是有效值）。
        raw_token_usage = data.get('token_usage')
        if raw_token_usage is not None:
            _restore_token_usage(job, raw_token_usage)
        raw_finished = data.get('finished_at')
        job.finished_at = datetime.fromisoformat(raw_finished) if raw_finished else None
        # 刻意不恢复「已请求取消」：重启后新进程应从干净状态开始
        job.cancel_requested = False
        return job


def _bound_job() -> Optional[Job]:
    """当前线程绑定的 Job；CLI / 单元测试未绑定时为 None。"""
    job = current_job()
    return job if isinstance(job, Job) else None


def raise_if_cancelled() -> None:
    """取消检查点（模块级）。

    供无法直接拿到 ``job`` 对象的深层层级（``_judge_with_degradation``、
    ``re_review``）调用。无绑定任务时静默 no-op，
    因此 CLI 路径行为完全不变。
    """
    job = _bound_job()
    if job is not None:
        job.raise_if_cancelled()


def report_progress(**kwargs) -> None:
    """进度上报（模块级）；无绑定任务时静默 no-op。"""
    job = _bound_job()
    if job is not None:
        job.set_progress(**kwargs)


class JobManager:
    def __init__(self):
        self._jobs: dict[str, Job] = {}

    def create_job(self, task_type: str = "correctness") -> Job:
        """Create a new Job."""
        job = Job(task_type=task_type)
        self._jobs[job.job_id] = job
        return job

    def new_job(
        self,
        task_type: str = "correctness",
        owner_id: str | None = None,
        owner_username: str | None = None,
        serialize_per_user: bool = False,
    ) -> Job:
        """构造一个**尚未登记**的任务（不进任务列表）。

        上传接口按此创建：请求还要经过「保存上传文件」与「自动识别系统类型」
        两步，任一步失败（文件过大 413、追溯表格式错 422、识别不出系统类型）请求
        就结束了，管线线程根本不会启动。若在创建时就登记，这条记录会永远停在
        ``pending``：前端显示「等待开始」，没有线程可终止，也不满足 abandon 的
        门槛 —— 用户只能看着它，没有任何操作能去掉它。登记因此推迟到真正要启动
        线程的 :meth:`register`（由 ``launch_*_pipeline`` 调用）。
        """
        return Job(
            task_type=task_type,
            owner_id=owner_id,
            owner_username=owner_username,
            serialize_per_user=serialize_per_user,
        )

    def register(self, job: Job) -> Job:
        """把任务登记进任务列表（幂等）。"""
        self._jobs[job.job_id] = job
        return job

    def _refresh_from_manifest(self, job: Job) -> None:
        """Celery 模式：把 Worker 写下的 manifest 合并进本进程的内存快照。"""
        if job.job_dir is None:
            return
        try:
            data = json.loads(
                (Path(job.job_dir) / MANIFEST_NAME).read_text(encoding='utf-8')
            )
        except Exception:  # noqa: BLE001 — 读不到就保持当前内存状态
            return
        if not isinstance(data, dict):
            return
        ctl = None
        if data.get('status') in (
            JobStatus.PENDING.value, JobStatus.RUNNING.value,
        ):
            # 控制面只在任务尚未落终态时有意义；Redis 不可达时返回 None，
            # apply_manifest_state 不会据此改状态。
            from app.execution import control

            try:
                ctl = control.snapshot(job.job_id)
            except Exception:  # noqa: BLE001
                ctl = None
        job.apply_manifest_state(data, ctl)

    def get_job(self, job_id: str) -> Optional[Job]:
        job = self._jobs.get(job_id)
        if job is not None and execution_config.use_celery():
            self._refresh_from_manifest(job)
        return job

    def list_jobs(self) -> list[Job]:
        jobs = list(self._jobs.values())
        if execution_config.use_celery():
            for job in jobs:
                self._refresh_from_manifest(job)
        return jobs

    def forget(self, job_id: str) -> bool:
        """把任务从内存登记表摘掉（历史结果被硬删除后调用）。

        目录已经连同 ``job.json`` 一起被删，内存里再留着这条记录，任务列表里
        就会出现一条指向已删目录的幽灵任务：点「继续」报文件缺失、点日志报
        目录不存在，且它既不会被启动扫描扫到，也不会再有任何产物。返回是否
        确实摘掉了记录。
        """
        return self._jobs.pop(job_id, None) is not None

    def load_interrupted(self, v4_root: Path) -> int:
        """启动扫描：载入磁盘上未跑完的任务。

        inline 模式（历史行为）：内存状态随上一个进程消失，仍处于 pending /
        running 的 manifest 必然来自上次进程 → 全部标记 interrupted。

        Celery 模式不能这样判断：Redis 队列在 API 重启后仍然存在，Worker 可能
        正在跑或即将执行任务。规则改为：

        - ``pending``：保持 pending（消息还在 Redis 队列里，Worker 会消费）；
        - ``running`` 且心跳新鲜：保持 running；
        - ``running`` 且心跳超时：按控制面意图落 canceled / abandoned，否则
          interrupted（可续跑）；
        - Redis 不可达：**不做判断**，保留 running，等 reaper 恢复后再收尾。

        ``updated_at`` 保留为最后一次进度时间（不刷新为扫描时刻），前端据此展示
        「中断前的进度」。

        已标记为 interrupted 的 manifest 同样载入（不再重复写盘）：用户可能在
        未处理中断任务的情况下再次关闭程序，若此处跳过，任务会从列表中永久消失。

        只载入未完成任务；completed / failed 不载入（历史结果走 /api/v4/history）。
        目录不存在或 manifest 损坏时跳过，绝不影响启动。
        """
        if not v4_root.is_dir():
            return 0

        celery = execution_config.use_celery()
        redis_ok = False
        control_mod = None
        if celery:
            from app.execution import control as control_mod

            redis_ok = control_mod.ping()

        count = 0
        for manifest in sorted(v4_root.glob(f'*/{MANIFEST_NAME}')):
            try:
                data = json.loads(manifest.read_text(encoding='utf-8'))
                if data.get('status') not in (
                    JobStatus.PENDING.value,
                    JobStatus.RUNNING.value,
                    JobStatus.INTERRUPTED.value,
                ):
                    continue
                job = Job.from_manifest(data, manifest.parent)
            except Exception as e:  # noqa: BLE001 — 单个坏 manifest 不得影响启动
                print(
                    f'[job] skip unreadable manifest {manifest}: {type(e).__name__}: {e}',
                    file=sys.stderr,
                )
                continue

            if celery:
                if job.status == JobStatus.PENDING:
                    # 消息仍在 Redis 队列；API 重启不影响 Worker 执行
                    self._jobs[job.job_id] = job
                    count += 1
                    continue
                if job.status == JobStatus.RUNNING:
                    ctl = None
                    if redis_ok:
                        try:
                            ctl = control_mod.snapshot(job.job_id)
                        except Exception:  # noqa: BLE001
                            ctl = None
                    if ctl is not None and control_mod.is_fresh(ctl):
                        job.apply_manifest_state(data, ctl)
                        self._jobs[job.job_id] = job
                        count += 1
                        continue
                    if ctl is None:
                        # 控制面不可达：无法区分「Worker 还活着」与「刚失联」
                        self._jobs[job.job_id] = job
                        count += 1
                        continue
                    if ctl.get('abandon'):
                        job.status = JobStatus.ABANDONED
                        job.message = 'Worker 已失联，任务按用户先前的放弃请求收尾'
                        job.finished_at = datetime.now(timezone.utc)
                    elif ctl.get('cancel') or ctl.get('force'):
                        job.status = JobStatus.CANCELED
                        job.message = 'Worker 已失联，任务按用户先前的终止请求收尾'
                        job.finished_at = datetime.now(timezone.utc)
                    else:
                        job.status = JobStatus.INTERRUPTED
                        job.message = (
                            '进程重启时任务未跑完，已标记为中断，可继续执行'
                        )
                    job._persist()
                    self._jobs[job.job_id] = job
                    count += 1
                    continue

            if job.status != JobStatus.INTERRUPTED:
                job.status = JobStatus.INTERRUPTED
                job._persist()
            self._jobs[job.job_id] = job
            count += 1

        if count:
            print(f'[job] {count} unfinished job(s) restored from {v4_root}')
        return count


job_manager = JobManager()

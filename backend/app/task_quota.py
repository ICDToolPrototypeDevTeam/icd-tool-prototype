# -*- coding: utf-8 -*-
"""按账号的任务并发配额（ADR-013）。

规则：

- 业务用户（``user``）：同一时刻最多 1 个 ``pending`` / ``running`` 任务；
- 系统管理员（``admin``）：不做每账号限制，同时运行总数由 Celery Worker
  池（默认 20 个子进程）自然限制；
- ``interrupted`` / ``canceled`` / ``completed`` / ``failed`` / ``abandoned``
  不占用配额（``interrupted`` / ``canceled`` 可以续跑，但续跑本身会重新计数）；
- 正确性 / 完整性任务的创建与 ``resume`` 续跑都走同一套检查；
- 计数以 ``job_manager`` 为准（Celery 模式下每次从 manifest 刷新），
  「检查 + 登记 + 投递」在进程级锁内完成，避免两个并发请求同时通过。

本模块不 import Beanie 账号模型（仅 TYPE_CHECKING），便于无 Mongo 环境下的
单元测试；审计写入延迟 import，fail-open。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator, Optional

from fastapi import HTTPException

from app.auth.roles import ROLE_ADMIN, effective_role
from app.job_manager import JobStatus, job_manager

if TYPE_CHECKING:  # pragma: no cover - 仅类型标注
    from fastapi import Request

    from app.auth.models import User

# 业务用户同时允许的 pending/running 任务数。管理员不适用。
USER_MAX_ACTIVE_JOBS = 1

_ACTIVE_STATUSES = frozenset({JobStatus.PENDING, JobStatus.RUNNING})

# 「检查 + 登记 + 投递」的临界区。当前后端是单 uvicorn 进程；未来多副本
# 部署时需要换成 Redis 锁 / 原子配额。
_submission_lock = threading.Lock()


class QuotaExceeded(HTTPException):
    """业务用户同时任务数已达上限；路由以 429 返回。"""

    def __init__(self, active: int, limit: int = USER_MAX_ACTIVE_JOBS) -> None:
        self.active = active
        self.limit = limit
        super().__init__(
            status_code=429,
            detail=(
                f"当前账号已有 {active} 个任务在运行或排队（上限 {limit} 个）。"
                "请等待其完成，或先终止 / 放弃现有任务后再提交。"
            ),
        )


def is_admin(user: "User") -> bool:
    """管理员不做每账号配额（含历史 is_superuser 兼容账号）。"""
    return effective_role(user) == ROLE_ADMIN


def active_job_count(owner_id: str) -> int:
    """该账号当前处于 pending / running 的任务数。"""
    return sum(
        1
        for job in job_manager.list_jobs()
        if job.owner_id == owner_id and job.status in _ACTIVE_STATUSES
    )


def _record_rejection(
    user: "User",
    request: Optional["Request"],
    task_type: str,
    action: str,
    target_id: Optional[str],
    active: int,
) -> None:
    """写一条配额拒绝审计；审计不可用时静默（fail-open）。"""
    try:
        from app.audit import catalog
        from app.audit.service import record_event

        record_event(
            request=request,
            category=catalog.CATEGORY_OPERATION,
            module="jobs",
            action=action,
            summary="提交任务被拒绝：账号同时任务数已达上限",
            user=user,
            target_type="job",
            target_id=target_id,
            target_label="分析任务",
            detail={
                "任务类型": catalog.task_type_label(task_type),
                "当前活动任务数": active,
                "上限": USER_MAX_ACTIVE_JOBS,
            },
            result=catalog.RESULT_FAILURE,
            error="quota exceeded",
        )
    except Exception:  # noqa: BLE001 — 审计失败不影响配额拒绝
        pass


def ensure_can_submit(
    user: "User",
    *,
    request: Optional["Request"] = None,
    task_type: str = "correctness",
    action: str = "task_create",
    target_id: Optional[str] = None,
) -> None:
    """管理员直接放行；业务用户活动任务数达到上限时抛 429。"""
    if is_admin(user):
        return
    active = active_job_count(str(user.id))
    if active < USER_MAX_ACTIVE_JOBS:
        return
    _record_rejection(user, request, task_type, action, target_id, active)
    raise QuotaExceeded(active)


@contextmanager
def submission_slot(
    user: "User",
    *,
    request: Optional["Request"] = None,
    task_type: str = "correctness",
    action: str = "task_create",
    target_id: Optional[str] = None,
) -> Iterator[None]:
    """在进程级锁内重新检查配额，覆盖「检查 + 登记 + 投递」的竞态窗口。"""
    with _submission_lock:
        ensure_can_submit(
            user,
            request=request,
            task_type=task_type,
            action=action,
            target_id=target_id,
        )
        yield

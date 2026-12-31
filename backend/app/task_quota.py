# -*- coding: utf-8 -*-
"""按账号执行串行策略（原 ADR-013「按账号任务并发限制」的排队化修订）。

规则：

- 业务用户（``user``）：同一时刻最多 1 个任务真正运行（含已投递 Celery、
  尚未被 Worker 领取的 ``pending`` 任务）；可以继续提交多个任务，多余任务
  进入账号队列，等前一个任务结束后自动开始（详见 :mod:`app.task_queue`）；
- 系统管理员（``admin``）：不做每账号限制，同时运行总数由 Celery Worker
  池（默认 20 个子进程）自然限制；
- 角色判断集中在本模块，避免各入口各写一套。

本模块只做策略判断，不读写任务状态、不连接 Redis。
"""
from __future__ import annotations

from app.auth.roles import ROLE_ADMIN, effective_role

# 业务用户同一时刻允许真正运行的任务数（排队中的任务不计入）。管理员不适用。
USER_MAX_RUNNING_JOBS = 1


def is_admin(user) -> bool:
    """管理员不做每账号串行限制（含历史 is_superuser 兼容账号）。"""
    return effective_role(user) == ROLE_ADMIN


def serialize_per_user(user) -> bool:
    """该账号新建 / 续跑的任务是否需要按账号串行排队。"""
    return not is_admin(user)

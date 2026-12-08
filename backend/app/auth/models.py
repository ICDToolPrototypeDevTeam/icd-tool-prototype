# -*- coding: utf-8 -*-
"""用户文档模型。"""
from __future__ import annotations

from datetime import datetime, timezone

from beanie import Document, Indexed
from pydantic import Field

from app.auth.security_levels import SECURITY_PUBLIC


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Document):
    """账号文档。

    以 `email` 字段承载“用户名”（保持 fastapi-users 的字段约定），
    写入前统一转小写，因此登录用户名大小写不敏感。
    """

    email: Indexed(str, unique=True)
    hashed_password: str
    is_active: bool = True
    is_superuser: bool = False
    # 四值角色：user / admin / authorizer / auditor。历史账号没有该字段，
    # 读取时由 ``app.auth.roles.effective_role`` 按 is_superuser 兼容回退。
    role: str | None = None
    # ---- 三员管理扩展 ----
    # 姓名（可选，仅展示）
    display_name: str | None = None
    # 密级：public / commercial_secret；本阶段只记录与展示
    security_level: str = SECURITY_PUBLIC
    # 所属组织机构（单组织归属，可为空）
    org_id: str | None = None
    # 软删除：删除后保留账号信息，用户名不可复用
    deleted_at: datetime | None = None
    deleted_by: str | None = None
    deleted_reason: str | None = None
    # 乐观锁：每次变更 +1，审批生效时比对，避免覆盖审批期间的改动
    version: int = 0
    is_verified: bool = True
    token_version: int = 0
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    class Settings:
        # 固定集合名，供运维文档与 mongosh 恢复命令使用。
        name = 'users'

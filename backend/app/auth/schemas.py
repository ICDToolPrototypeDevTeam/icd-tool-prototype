# -*- coding: utf-8 -*-
"""认证接口使用的请求/响应数据结构。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

RoleValue = Literal["user", "admin", "authorizer", "auditor"]
SecurityLevelValue = Literal["public", "commercial_secret"]


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r'^\S+$')
    password: str = Field(min_length=8, max_length=128)
    # 新字段；旧前端只传 is_admin 时按 is_admin 推导角色。
    role: RoleValue | None = None
    is_admin: bool = False
    display_name: str | None = Field(default=None, max_length=64)
    security_level: SecurityLevelValue = "public"
    org_id: str | None = None

    @model_validator(mode="after")
    def _check_role_conflict(self) -> "UserCreateRequest":
        if self.role is not None and self.is_admin and self.role != "admin":
            raise ValueError("is_admin 与 role 冲突")
        return self

    @field_validator("display_name")
    @classmethod
    def _strip_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @property
    def resolved_role(self) -> str:
        if self.role is not None:
            return self.role
        return "admin" if self.is_admin else "user"


class UserUpdateRequest(BaseModel):
    password: str | None = Field(default=None, min_length=8, max_length=128)
    is_active: bool | None = None
    # 兼容旧前端；新前端统一传 role。
    is_superuser: bool | None = None
    role: RoleValue | None = None
    security_level: SecurityLevelValue | None = None
    display_name: str | None = Field(default=None, max_length=64)
    org_id: str | None = None

    @model_validator(mode="after")
    def _check_role_conflict(self) -> "UserUpdateRequest":
        if self.role is not None and self.is_superuser is not None:
            if self.is_superuser != (self.role == "admin"):
                raise ValueError("is_superuser 与 role 冲突")
        return self

    @field_validator("display_name")
    @classmethod
    def _strip_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class UserRead(BaseModel):
    id: str
    username: str
    is_active: bool
    is_superuser: bool
    role: RoleValue
    role_label: str
    is_authorizer: bool
    is_auditor: bool
    display_name: str | None = None
    security_level: SecurityLevelValue
    security_level_label: str
    org_id: str | None = None
    org_name: str | None = None
    is_deleted: bool = False
    deleted_at: datetime | None = None
    deleted_reason: str | None = None
    created_at: datetime


class UserDeleteRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


class MeResponse(BaseModel):
    id: str
    username: str
    is_admin: bool
    is_authorizer: bool
    is_auditor: bool
    role: RoleValue
    role_label: str
    security_level: SecurityLevelValue
    security_level_label: str


class RoleInfo(BaseModel):
    """内置角色只读说明（角色不可在运行期增删改）。"""

    value: RoleValue
    label: str
    description: str
    permissions: str


class RoleListResponse(BaseModel):
    roles: list[RoleInfo]


class OrgOption(BaseModel):
    id: str
    name: str

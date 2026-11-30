# -*- coding: utf-8 -*-
"""组织机构接口的请求 / 响应模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class OrgCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    code: str | None = Field(default=None, max_length=64)
    parent_id: str | None = None
    sort_order: int = 0
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name", "code", "description")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class OrgUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    code: str | None = Field(default=None, max_length=64)
    parent_id: str | None = None
    sort_order: int | None = None
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name", "code", "description")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class OrgDeleteRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


class OrgNode(BaseModel):
    id: str
    name: str
    code: str | None = None
    parent_id: str | None = None
    sort_order: int = 0
    description: str | None = None
    member_count: int = 0
    is_deleted: bool = False
    deleted_at: datetime | None = None
    deleted_reason: str | None = None
    children: list["OrgNode"] = Field(default_factory=list)


class OrgListResponse(BaseModel):
    items: list[OrgNode]
    total: int


class OrgRead(BaseModel):
    id: str
    name: str
    code: str | None = None
    parent_id: str | None = None
    sort_order: int = 0
    description: str | None = None
    member_count: int = 0
    is_deleted: bool = False
    deleted_at: datetime | None = None
    deleted_reason: str | None = None

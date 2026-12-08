# -*- coding: utf-8 -*-
"""组织机构 MongoDB 文档模型。"""
from __future__ import annotations

from datetime import datetime, timezone

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Organization(Document):
    """树形组织机构。

    - ``parent_id`` 为空表示根组织；
    - 删除为软删除，节点与其信息保留在库中；
    - ``version`` 用于审批乐观锁。
    """

    name: str
    code: str | None = None
    parent_id: str | None = None
    sort_order: int = 0
    description: str | None = None
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    deleted_at: datetime | None = None
    deleted_by: str | None = None
    deleted_reason: str | None = None
    version: int = 0

    class Settings:
        name = "organizations"
        indexes = [
            IndexModel([("parent_id", ASCENDING)], name="org_parent"),
            IndexModel([("name", ASCENDING)], name="org_name"),
        ]

# -*- coding: utf-8 -*-
"""变更工单 MongoDB 文档模型。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, DESCENDING, IndexModel


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


STATUS_PENDING = "pending"
STATUS_APPLIED = "applied"
STATUS_REJECTED = "rejected"
STATUS_CANCELLED = "cancelled"
STATUS_FAILED = "failed"
STATUS_REVOKED = "revoked"

STATUS_LABELS = {
    STATUS_PENDING: "待审批",
    STATUS_APPLIED: "已生效",
    STATUS_REJECTED: "已驳回",
    STATUS_CANCELLED: "已撤回",
    STATUS_FAILED: "执行失败",
    STATUS_REVOKED: "已撤销",
}


class ChangeRequest(Document):
    """一条变更申请。

    - ``payload`` 中密码只保存哈希，接口响应统一脱敏；
    - ``before`` 为提交时的目标快照，用于审批页差异展示与撤销回滚；
    - ``version`` 字段为 Beanie 文档版本（内部用），业务版本在 ``base_version`` /
      ``applied_version``。
    """

    op_type: str
    target_type: str
    target_id: str | None = None
    target_label: str | None = None
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    before: dict[str, Any] | None = None

    requested_by_id: str
    requested_username: str
    requested_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    status: str = STATUS_PENDING
    reviewed_by_id: str | None = None
    reviewed_username: str | None = None
    reviewed_at: datetime | None = None
    review_comment: str | None = None

    applied_at: datetime | None = None
    apply_error: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    base_version: int | None = None
    applied_version: int | None = None
    revertible: bool = True

    # 撤销工单：指向原工单；原工单被撤销后记录撤销人 / 时间
    revoke_of: str | None = None
    revoke_reason: str | None = None
    revoked_at: datetime | None = None
    revoked_by_id: str | None = None
    revoked_by_username: str | None = None

    dedupe_key: str = ""

    class Settings:
        name = "change_requests"
        indexes = [
            IndexModel(
                [("status", ASCENDING), ("requested_at", DESCENDING)],
                name="change_status_requested",
            ),
            IndexModel(
                [("requested_by_id", ASCENDING), ("requested_at", DESCENDING)],
                name="change_requester_requested",
            ),
            IndexModel(
                [("dedupe_key", ASCENDING), ("status", ASCENDING)],
                name="change_dedupe_status",
            ),
            IndexModel(
                [("target_id", ASCENDING), ("requested_at", DESCENDING)],
                name="change_target_requested",
            ),
        ]

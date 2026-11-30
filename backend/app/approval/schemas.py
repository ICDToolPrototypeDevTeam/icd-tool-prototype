# -*- coding: utf-8 -*-
"""授权审批接口的请求 / 响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.approval.models import STATUS_LABELS, ChangeRequest
from app.approval.registry import operation_label

_SENSITIVE_KEYS = {
    "password",
    "password_hash",
    "hashed_password",
    "new_password",
}
_MASK = "已设置（加密存储）"


def redact(value: Any) -> Any:
    """递归脱敏：密码类字段不返回明文或哈希。"""
    if isinstance(value, dict):
        return {
            key: (_MASK if key in _SENSITIVE_KEYS else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


class ChangeRequestRead(BaseModel):
    id: str
    op_type: str
    op_label: str
    target_type: str
    target_id: str | None
    target_label: str | None
    summary: str
    payload: dict[str, Any]
    before: dict[str, Any] | None
    status: str
    status_label: str
    requested_by_id: str
    requested_username: str
    requested_at: datetime
    reviewed_by_username: str | None
    reviewed_at: datetime | None
    review_comment: str | None
    applied_at: datetime | None
    apply_error: str | None
    result: dict[str, Any]
    revertible: bool
    can_cancel: bool
    can_revoke: bool
    revoke_of: str | None
    revoke_reason: str | None
    revoked_at: datetime | None
    revoked_by_username: str | None

    @classmethod
    def from_doc(cls, doc: ChangeRequest) -> "ChangeRequestRead":
        return cls(
            id=str(doc.id),
            op_type=doc.op_type,
            op_label=operation_label(doc.op_type),
            target_type=doc.target_type,
            target_id=doc.target_id,
            target_label=doc.target_label,
            summary=doc.summary,
            payload=redact(doc.payload or {}),
            before=redact(doc.before) if doc.before is not None else None,
            status=doc.status,
            status_label=STATUS_LABELS.get(doc.status, doc.status),
            requested_by_id=doc.requested_by_id,
            requested_username=doc.requested_username,
            requested_at=doc.requested_at,
            reviewed_by_username=doc.reviewed_username,
            reviewed_at=doc.reviewed_at,
            review_comment=doc.review_comment,
            applied_at=doc.applied_at,
            apply_error=doc.apply_error,
            result=redact(doc.result or {}),
            revertible=doc.revertible,
            can_cancel=doc.status == "pending",
            can_revoke=(
                doc.status == "applied"
                and doc.revertible
                and doc.op_type != "revoke"
            ),
            revoke_of=doc.revoke_of,
            revoke_reason=doc.revoke_reason,
            revoked_at=doc.revoked_at,
            revoked_by_username=doc.revoked_by_username,
        )


class ChangeRequestListResponse(BaseModel):
    items: list[ChangeRequestRead]
    total: int
    page: int
    page_size: int


class SubmitChangeRequest(BaseModel):
    """通用提交入口；具体字段由操作注册表校验。"""

    op_type: str
    target_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ReviewRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


class RejectRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=500)


class RevokeRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=200)

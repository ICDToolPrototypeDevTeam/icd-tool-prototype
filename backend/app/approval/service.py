# -*- coding: utf-8 -*-
"""变更工单状态机与审批执行。

所有管理员写操作统一从这里创建工单；授权管理员审批时再调用注册表里的执行
函数。审批、执行、撤销全链路写审计日志。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from beanie import PydanticObjectId
from bson.errors import InvalidId
from fastapi import HTTPException

from app.approval.models import (
    STATUS_APPLIED,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_LABELS,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_REVOKED,
    ChangeRequest,
)
from app.approval.registry import (
    OperationError,
    StaleTargetError,
    get_operation,
)
from app.approval.schemas import ChangeRequestListResponse, ChangeRequestRead
from app.audit import catalog
from app.audit.service import record_event

# 导入即注册操作；模块之间只依赖 approval.registry，不反向依赖本模块。
import app.auth.change_ops  # noqa: F401,E402
import app.orgs.change_ops  # noqa: F401,E402


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_id(value: str) -> PydanticObjectId:
    try:
        return PydanticObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail='申请不存在') from None


def _error_text(exc: Exception) -> str:
    if isinstance(exc, OperationError):
        return exc.detail
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    return f'{type(exc).__name__}: {exc}'


def _audit(
    *,
    actor,
    action: str,
    summary: str,
    request,
    target_type: str | None = None,
    target_id: str | None = None,
    target_label: str | None = None,
    detail: dict[str, Any] | None = None,
    result: str = catalog.RESULT_SUCCESS,
    error: str | None = None,
) -> None:
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='approval',
        action=action,
        summary=summary,
        user=actor,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        detail=detail or {},
        result=result,
        error=error,
    )


def _target_payload(record: ChangeRequest) -> dict[str, Any]:
    return {
        '申请单号': str(record.id),
        '操作类型': record.op_type,
        '目标': record.target_label or record.target_id or '',
    }


# ---------------------------------------------------------------- 提交


async def submit_change_request(
    *,
    op_type: str,
    target_id: str | None,
    payload: dict[str, Any],
    actor,
    request=None,
) -> ChangeRequestRead:
    """校验并创建一个待审批工单；不执行任何变更。"""
    try:
        spec = get_operation(op_type)
        validated = await spec.validate(target_id, payload or {}, actor)
    except OperationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None

    dedupe_key = validated.dedupe_key or f'{op_type}:{validated.target_id or ""}'
    if await ChangeRequest.find(
        ChangeRequest.status == STATUS_PENDING,
        ChangeRequest.dedupe_key == dedupe_key,
    ).count() > 0:
        raise HTTPException(
            status_code=409,
            detail='该操作已有待审批申请，请等待审批或先撤回',
        )

    record = ChangeRequest(
        op_type=op_type,
        target_type=validated.target_type,
        target_id=validated.target_id,
        target_label=validated.target_label,
        summary=validated.summary,
        payload=validated.payload,
        before=validated.before,
        requested_by_id=str(actor.id),
        requested_username=actor.email,
        status=STATUS_PENDING,
        revertible=validated.revertible,
        base_version=validated.base_version,
        dedupe_key=dedupe_key,
    )
    await record.insert()
    _audit(
        actor=actor,
        action='change_request_create',
        summary=f'提交变更申请：{validated.summary}',
        request=request,
        target_type=validated.target_type,
        target_id=validated.target_id,
        target_label=validated.target_label,
        detail={**_target_payload(record), '摘要': validated.summary},
    )
    return ChangeRequestRead.from_doc(record)


# ---------------------------------------------------------------- 审批


async def _reload(record: ChangeRequest) -> ChangeRequest:
    refreshed = await ChangeRequest.get(record.id)
    return refreshed or record


async def _fetch_pending(request_id: str) -> ChangeRequest:
    record = await ChangeRequest.get(_parse_id(request_id))
    if record is None:
        raise HTTPException(status_code=404, detail='申请不存在')
    if record.status != STATUS_PENDING:
        raise HTTPException(
            status_code=409,
            detail=f'该申请当前状态为「{STATUS_LABELS.get(record.status, record.status)}」，不能审批',
        )
    return record


def _ensure_not_self(record: ChangeRequest, actor) -> None:
    if record.requested_by_id == str(actor.id):
        raise HTTPException(status_code=403, detail='申请人不能审批自己的申请')


async def approve_request(
    request_id: str, actor, comment: str | None, request=None
) -> ChangeRequestRead:
    """授权管理员通过申请并立即执行；执行失败时工单标记为 failed。"""
    record = await _fetch_pending(request_id)
    _ensure_not_self(record, actor)

    record.reviewed_by_id = str(actor.id)
    record.reviewed_username = actor.email
    record.reviewed_at = _utcnow()
    record.review_comment = (comment or '').strip() or None
    record.updated_at = _utcnow()

    try:
        if record.op_type == 'revoke':
            result = await _apply_revoke(record, actor, request)
        else:
            result = await _apply_operation(record, actor)
    except Exception as exc:  # noqa: BLE001 — 执行失败必须落库并可见
        record.status = STATUS_FAILED
        record.apply_error = _error_text(exc)
        await record.save()
        _audit(
            actor=actor,
            action='change_request_apply_failed',
            summary=f'审批通过但执行失败：{record.summary}',
            request=request,
            target_type=record.target_type,
            target_id=record.target_id,
            target_label=record.target_label,
            detail={**_target_payload(record), '失败原因': record.apply_error},
            result=catalog.RESULT_FAILURE,
            error=record.apply_error,
        )
        return ChangeRequestRead.from_doc(record)

    record.status = STATUS_APPLIED
    record.applied_at = _utcnow()
    record.result = result or {}
    applied_version = (result or {}).get('version')
    record.applied_version = applied_version if isinstance(applied_version, int) else None
    await record.save()
    _audit(
        actor=actor,
        action='change_request_approve',
        summary=f'审批通过并生效：{record.summary}',
        request=request,
        target_type=record.target_type,
        target_id=record.target_id,
        target_label=record.target_label,
        detail={
            **_target_payload(record),
            '审批意见': record.review_comment or '',
            '执行结果': result or {},
        },
    )
    return ChangeRequestRead.from_doc(await _reload(record))


async def _check_version(record: ChangeRequest, spec, expected: int | None) -> None:
    if expected is None or spec.get_version is None:
        return
    current = await spec.get_version(record.target_id or '')
    if current != expected:
        raise StaleTargetError()


async def _apply_operation(record: ChangeRequest, actor) -> dict[str, Any]:
    spec = get_operation(record.op_type)
    await _check_version(record, spec, record.base_version)
    return await spec.apply(record, actor)


async def _apply_revoke(
    record: ChangeRequest, actor, request=None
) -> dict[str, Any]:
    original_id = (record.payload or {}).get('original_id')
    original = await ChangeRequest.get(_parse_id(original_id or ''))
    if original is None:
        raise OperationError('原申请不存在', 404)
    if original.status != STATUS_APPLIED:
        raise OperationError('原申请当前不是已生效状态，不能撤销', 409)
    if not original.revertible:
        raise OperationError('该操作不支持撤销', 409)
    spec = get_operation(original.op_type)
    if spec.revert is None:
        raise OperationError('该操作不支持撤销', 409)
    await _check_version(original, spec, original.applied_version)
    reverted = await spec.revert(original, actor)

    original.status = STATUS_REVOKED
    original.revoked_at = _utcnow()
    original.revoked_by_id = str(actor.id)
    original.revoked_by_username = actor.email
    original.updated_at = _utcnow()
    await original.save()
    return {
        'revoked_id': str(original.id),
        'reverted': reverted,
        'version': (reverted or {}).get('version'),
    }


async def reject_request(
    request_id: str, actor, comment: str, request=None
) -> ChangeRequestRead:
    record = await _fetch_pending(request_id)
    _ensure_not_self(record, actor)
    record.status = STATUS_REJECTED
    record.reviewed_by_id = str(actor.id)
    record.reviewed_username = actor.email
    record.reviewed_at = _utcnow()
    record.review_comment = comment
    record.updated_at = _utcnow()
    await record.save()
    _audit(
        actor=actor,
        action='change_request_reject',
        summary=f'驳回变更申请：{record.summary}',
        request=request,
        target_type=record.target_type,
        target_id=record.target_id,
        target_label=record.target_label,
        detail={**_target_payload(record), '审批意见': comment},
    )
    return ChangeRequestRead.from_doc(record)


# ---------------------------------------------------------------- 撤回 / 撤销申请


async def cancel_request(
    request_id: str, actor, request=None
) -> ChangeRequestRead:
    record = await _fetch_pending(request_id)
    if record.requested_by_id != str(actor.id):
        raise HTTPException(status_code=403, detail='只能撤回自己提交的申请')
    record.status = STATUS_CANCELLED
    record.updated_at = _utcnow()
    await record.save()
    _audit(
        actor=actor,
        action='change_request_cancel',
        summary=f'撤回变更申请：{record.summary}',
        request=request,
        target_type=record.target_type,
        target_id=record.target_id,
        target_label=record.target_label,
        detail=_target_payload(record),
    )
    return ChangeRequestRead.from_doc(record)


async def submit_revoke(
    request_id: str, actor, reason: str, request=None
) -> ChangeRequestRead:
    original = await ChangeRequest.get(_parse_id(request_id))
    if original is None:
        raise HTTPException(status_code=404, detail='申请不存在')
    if original.status != STATUS_APPLIED:
        raise HTTPException(status_code=409, detail='只有已生效的操作可以撤销')
    if not original.revertible or original.op_type == 'revoke':
        raise HTTPException(status_code=409, detail='该操作不支持撤销')
    try:
        spec = get_operation(original.op_type)
    except OperationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    if spec.revert is None:
        raise HTTPException(status_code=409, detail='该操作不支持撤销')

    dedupe_key = f'revoke:{original.id}'
    if await ChangeRequest.find(
        ChangeRequest.status == STATUS_PENDING,
        ChangeRequest.dedupe_key == dedupe_key,
    ).count() > 0:
        raise HTTPException(status_code=409, detail='该操作已有待审批的撤销申请')

    record = ChangeRequest(
        op_type='revoke',
        target_type=original.target_type,
        target_id=original.target_id,
        target_label=original.target_label,
        summary=f'撤销已生效操作：{original.summary}（原因：{reason}）',
        payload={'original_id': str(original.id), 'reason': reason},
        before=None,
        requested_by_id=str(actor.id),
        requested_username=actor.email,
        status=STATUS_PENDING,
        revertible=False,
        dedupe_key=dedupe_key,
        revoke_of=str(original.id),
        revoke_reason=reason,
    )
    await record.insert()
    _audit(
        actor=actor,
        action='change_request_revoke',
        summary=f'发起撤销申请：{original.summary}',
        request=request,
        target_type=original.target_type,
        target_id=original.target_id,
        target_label=original.target_label,
        detail={
            **_target_payload(record),
            '原申请单号': str(original.id),
            '撤销原因': reason,
        },
    )
    return ChangeRequestRead.from_doc(record)


# ---------------------------------------------------------------- 查询


def _parse_status(status: str | None) -> str | None:
    if not status:
        return None
    if status not in STATUS_LABELS:
        raise HTTPException(status_code=400, detail='状态筛选不合法')
    return status


async def list_requests(
    *,
    actor,
    authorizer_view: bool,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> ChangeRequestListResponse:
    status = _parse_status(status)
    page = max(1, int(page))
    page_size = min(100, max(1, int(page_size)))
    conditions = []
    if not authorizer_view:
        conditions.append(ChangeRequest.requested_by_id == str(actor.id))
    if status:
        conditions.append(ChangeRequest.status == status)

    total = await ChangeRequest.find(*conditions).count()
    docs = (
        await ChangeRequest.find(*conditions)
        .sort(-ChangeRequest.requested_at)
        .skip((page - 1) * page_size)
        .limit(page_size)
        .to_list()
    )
    return ChangeRequestListResponse(
        items=[ChangeRequestRead.from_doc(doc) for doc in docs],
        total=int(total),
        page=page,
        page_size=page_size,
    )


async def get_request(
    request_id: str, *, actor, authorizer_view: bool
) -> ChangeRequestRead:
    record = await ChangeRequest.get(_parse_id(request_id))
    if record is None:
        raise HTTPException(status_code=404, detail='申请不存在')
    if not authorizer_view and record.requested_by_id != str(actor.id):
        raise HTTPException(status_code=404, detail='申请不存在')
    return ChangeRequestRead.from_doc(record)

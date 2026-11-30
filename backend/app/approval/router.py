# -*- coding: utf-8 -*-
"""授权审批接口。

- ``/admin/change-requests*``：系统管理员提交、查看、撤回自己的申请；
- ``/approvals*``：授权管理员查看待办与历史、通过 / 驳回。

所有业务动作在 ``app.approval.service``，本文件只做依赖与参数转发。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from app.approval import service
from app.approval.schemas import (
    ChangeRequestListResponse,
    ChangeRequestRead,
    RejectRequest,
    ReviewRequest,
    RevokeRequest,
    SubmitChangeRequest,
)
from app.auth.deps import current_admin, current_authorizer
from app.auth.models import User


router = APIRouter(tags=['授权审批'])


# ---------------------------------------------------------------- 管理员


@router.post(
    '/admin/change-requests',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_change_request(
    payload: SubmitChangeRequest,
    admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """统一提交入口：操作类型 + 目标 + 参数。"""
    return await service.submit_change_request(
        op_type=payload.op_type,
        target_id=payload.target_id,
        payload=payload.payload,
        actor=admin,
        request=request,
    )


@router.get('/admin/change-requests', response_model=ChangeRequestListResponse)
async def list_my_requests(
    status_filter: str | None = Query(None, alias='status'),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    admin: User = Depends(current_admin),
) -> ChangeRequestListResponse:
    """我的申请（仅本人提交的工单）。"""
    return await service.list_requests(
        actor=admin,
        authorizer_view=False,
        status=status_filter,
        page=page,
        page_size=page_size,
    )


@router.get(
    '/admin/change-requests/{request_id}', response_model=ChangeRequestRead
)
async def get_my_request(
    request_id: str,
    admin: User = Depends(current_admin),
) -> ChangeRequestRead:
    return await service.get_request(
        request_id, actor=admin, authorizer_view=False
    )


@router.post(
    '/admin/change-requests/{request_id}/cancel',
    response_model=ChangeRequestRead,
)
async def cancel_my_request(
    request_id: str,
    admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """撤回仍待审批的申请。"""
    return await service.cancel_request(request_id, actor=admin, request=request)


@router.post(
    '/admin/change-requests/{request_id}/revoke',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_revoke(
    request_id: str,
    payload: RevokeRequest,
    admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """对已生效且可撤销的操作发起撤销申请（仍需授权管理员审批）。"""
    return await service.submit_revoke(
        request_id, actor=admin, reason=payload.reason, request=request
    )


# ---------------------------------------------------------------- 授权管理员


@router.get('/approvals', response_model=ChangeRequestListResponse)
async def list_approvals(
    status_filter: str | None = Query(None, alias='status'),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    authorizer: User = Depends(current_authorizer),
) -> ChangeRequestListResponse:
    """待审批 / 审批历史（可按状态筛选）。"""
    return await service.list_requests(
        actor=authorizer,
        authorizer_view=True,
        status=status_filter,
        page=page,
        page_size=page_size,
    )


@router.get('/approvals/{request_id}', response_model=ChangeRequestRead)
async def get_approval(
    request_id: str,
    authorizer: User = Depends(current_authorizer),
) -> ChangeRequestRead:
    return await service.get_request(
        request_id, actor=authorizer, authorizer_view=True
    )


@router.post(
    '/approvals/{request_id}/approve', response_model=ChangeRequestRead
)
async def approve(
    request_id: str,
    payload: ReviewRequest | None = None,
    authorizer: User = Depends(current_authorizer),
    request: Request = None,
) -> ChangeRequestRead:
    """通过并执行；审批意见可选，允许不带请求体直接通过。"""
    return await service.approve_request(
        request_id,
        actor=authorizer,
        comment=payload.comment if payload is not None else None,
        request=request,
    )


@router.post(
    '/approvals/{request_id}/reject', response_model=ChangeRequestRead
)
async def reject(
    request_id: str,
    payload: RejectRequest,
    authorizer: User = Depends(current_authorizer),
    request: Request = None,
) -> ChangeRequestRead:
    return await service.reject_request(
        request_id, actor=authorizer, comment=payload.comment, request=request
    )

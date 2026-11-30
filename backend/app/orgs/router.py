# -*- coding: utf-8 -*-
"""组织机构接口。

查询接口直接返回组织树；新增 / 修改 / 删除一律提交授权审批工单，不直接落库。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.approval.schemas import ChangeRequestRead
from app.approval.service import submit_change_request
from app.auth.deps import current_admin
from app.auth.models import User
from app.orgs.schemas import (
    OrgCreateRequest,
    OrgDeleteRequest,
    OrgListResponse,
    OrgRead,
    OrgUpdateRequest,
)
from app.orgs.service import get_organization, org_read, tree_response


router = APIRouter(tags=['组织机构'])


@router.get('/admin/orgs', response_model=OrgListResponse)
async def list_orgs(
    include_deleted: bool = Query(False, description='是否包含已删除组织'),
    _admin: User = Depends(current_admin),
) -> OrgListResponse:
    return await tree_response(include_deleted=include_deleted)


@router.get('/admin/orgs/{org_id}', response_model=OrgRead)
async def get_org(
    org_id: str,
    include_deleted: bool = Query(True, description='是否包含已删除组织'),
    _admin: User = Depends(current_admin),
) -> OrgRead:
    org = await get_organization(org_id, include_deleted=include_deleted)
    if org is None:
        raise HTTPException(status_code=404, detail='组织机构不存在')
    return await org_read(org)


@router.post(
    '/admin/orgs',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_org(
    payload: OrgCreateRequest,
    admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """提交"新建组织机构"申请。"""
    return await submit_change_request(
        op_type='org_create',
        target_id=None,
        payload=payload.model_dump(),
        actor=admin,
        request=request,
    )


@router.patch(
    '/admin/orgs/{org_id}',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def update_org(
    org_id: str,
    payload: OrgUpdateRequest,
    admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """提交"修改组织机构"申请；只提交显式传入的字段。"""
    data = {
        field: getattr(payload, field)
        for field in payload.model_fields_set
    }
    return await submit_change_request(
        op_type='org_update',
        target_id=org_id,
        payload=data,
        actor=admin,
        request=request,
    )


@router.delete(
    '/admin/orgs/{org_id}',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_org(
    org_id: str,
    payload: OrgDeleteRequest,
    admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """提交"删除组织机构"申请（软删除，信息保留）。"""
    return await submit_change_request(
        op_type='org_delete',
        target_id=org_id,
        payload=payload.model_dump(),
        actor=admin,
        request=request,
    )

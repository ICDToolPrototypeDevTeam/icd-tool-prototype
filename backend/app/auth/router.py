# -*- coding: utf-8 -*-
"""认证路由：Cookie 登录 / 登出 / 当前用户 / 管理员账号管理。

登录与登出使用自定义路由（而不是 fastapi-users 自带路由），以便记录审计日志。
账号不存在 / 密码错误统一返回 `LOGIN_BAD_CREDENTIALS`；密码正确但账号被禁用返回
`LOGIN_USER_NOT_ACTIVE`（只向已掌握密码者暴露禁用状态）。具体失败原因只写服务端审计日志。
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from beanie import PydanticObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from fastapi_users.exceptions import UserNotExists
from fastapi_users.router.common import ErrorCode

from app.approval.schemas import ChangeRequestRead
from app.approval.service import submit_change_request
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.backend import auth_backend, current_active_user
from app.auth.change_ops import resolve_user_update
from app.auth.config import get_auth_settings
from app.auth.deps import current_admin, current_user
from app.auth.manager import user_manager
from app.auth.models import User
from app.auth.roles import (
    ROLE_ADMIN,
    ROLE_ANONYMOUS,
    ROLE_AUDITOR,
    ROLE_AUTHORIZER,
    ROLE_DESCRIPTIONS,
    ROLE_LABELS,
    ROLE_PERMISSION_SUMMARY,
    ROLE_USER,
    VALID_ROLES,
    effective_role,
    is_admin,
    is_auditor,
    is_authorizer,
    role_label,
)
from app.auth.schemas import (
    MeResponse,
    RoleInfo,
    RoleListResponse,
    UserCreateRequest,
    UserDeleteRequest,
    UserRead,
    UserUpdateRequest,
)
from app.auth.security_levels import (
    VALID_SECURITY_LEVELS,
    security_level_label,
)
from app.orgs.service import list_organizations


router = APIRouter()

_settings = get_auth_settings()


@router.post('/auth/login', name='auth:cookie.login')
async def login(
    credentials: OAuth2PasswordRequestForm = Depends(),
    request: Request = None,
):
    """Cookie 登录，并记录审计日志（成功与失败都记）。

    账号不存在 / 密码错误统一返回 ``LOGIN_BAD_CREDENTIALS``，具体原因只写
    服务端审计；密码正确但账号被禁用返回 ``LOGIN_USER_NOT_ACTIVE``，供前端
    提示“账号已被禁用”。禁用状态只在密码验证通过后暴露，避免向不知道密码
    的人泄露账号是否存在。
    """
    started = time.perf_counter()
    username = (credentials.username or '').strip().lower()
    user: User | None = None
    reason: str | None = None

    try:
        user = await user_manager.get_by_email(username)
    except UserNotExists:
        user = None
    except Exception:  # noqa: BLE001 — 查询异常按登录失败处理，错误写日志
        user = None
        reason = '账号查询异常'

    if user is None:
        # 账号不存在时也做一次哈希，避免「响应时间差」暴露账号是否存在。
        try:
            user_manager.password_helper.hash(credentials.password)
        except Exception:  # noqa: BLE001 — 仅用于抵消耗时
            pass
        reason = reason or '账号不存在'
    else:
        verified, updated_hash = user_manager.password_helper.verify_and_update(
            credentials.password, user.hashed_password
        )
        if not verified:
            reason = '密码错误'
        elif user.deleted_at is not None:
            reason = '账号已被删除'
        elif not user.is_active:
            reason = '账号已被禁用'
        elif updated_hash is not None:
            # 密码哈希算法升级：与 fastapi-users 的 authenticate 行为一致
            user.hashed_password = updated_hash
            user.updated_at = datetime.now(timezone.utc)
            await user.save()

    if reason is not None:
        record_event(
            request=request,
            category=catalog.CATEGORY_LOGIN,
            module='auth',
            action='login_failed',
            summary=f'账号「{username or "(空)"}」登录失败：{reason}',
            actor_username=username or None,
            actor_role=ROLE_ANONYMOUS,
            detail={'登录账号': username or '(空)', '失败原因': reason},
            result=catalog.RESULT_FAILURE,
            error=reason,
            duration_ms=elapsed_ms(started),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                'LOGIN_USER_NOT_ACTIVE'
                if reason in ('账号已被禁用', '账号已被删除')
                else ErrorCode.LOGIN_BAD_CREDENTIALS
            ),
        )

    assert user is not None
    strategy = auth_backend.get_strategy()
    response = await auth_backend.login(strategy, user)
    await user_manager.on_after_login(user, request, response)
    role = effective_role(user)
    record_event(
        request=request,
        category=catalog.CATEGORY_LOGIN,
        module='auth',
        action='login_success',
        summary=f'{user.email}（{role_label(role)}）登录成功',
        user=user,
        target_type='user',
        target_id=str(user.id),
        target_label=user.email,
        detail={
            '登录账号': user.email,
            '角色': role_label(role),
            '会话有效期': f'{max(1, _settings.token_ttl_seconds // 3600)} 小时',
        },
        duration_ms=elapsed_ms(started),
    )
    return response


@router.post('/auth/logout')
async def logout(
    user: User = Depends(current_active_user),
    request: Request = None,
):
    """退出登录并清除 Cookie。"""
    started = time.perf_counter()
    strategy = auth_backend.get_strategy()
    token = (
        request.cookies.get(auth_backend.transport.cookie_name)
        if request is not None
        else None
    )
    response = await auth_backend.logout(strategy, user, token)
    role = effective_role(user)
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='auth',
        action='logout',
        summary=f'{user.email}（{role_label(role)}）退出登录',
        user=user,
        target_type='user',
        target_id=str(user.id),
        target_label=user.email,
        detail={'账号': user.email, '角色': role_label(role)},
        duration_ms=elapsed_ms(started),
    )
    return response


@router.get('/auth/me', response_model=MeResponse)
async def read_current_user(user: User = Depends(current_user)) -> MeResponse:
    """返回当前登录用户；`username` 对应 `User.email`（写入时已小写）。"""
    role = effective_role(user)
    level = user.security_level if user.security_level in VALID_SECURITY_LEVELS else 'public'
    return MeResponse(
        id=str(user.id),
        username=user.email,
        is_admin=is_admin(user),
        is_authorizer=is_authorizer(user),
        is_auditor=is_auditor(user),
        role=role,
        role_label=role_label(role),
        security_level=level,
        security_level_label=security_level_label(level),
    )


def _to_user_read(user: User, org_names: dict[str, str] | None = None) -> UserRead:
    """文档模型转接口模型；不暴露密码哈希与内部字段。"""
    role = effective_role(user)
    level = user.security_level if user.security_level in VALID_SECURITY_LEVELS else 'public'
    return UserRead(
        id=str(user.id),
        username=user.email,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        role=role,
        role_label=role_label(role),
        is_authorizer=is_authorizer(user),
        is_auditor=is_auditor(user),
        display_name=user.display_name,
        security_level=level,
        security_level_label=security_level_label(level),
        org_id=user.org_id,
        org_name=(org_names or {}).get(user.org_id or ''),
        is_deleted=user.deleted_at is not None,
        deleted_at=user.deleted_at,
        deleted_reason=user.deleted_reason,
        created_at=user.created_at,
    )


@router.get('/admin/users', response_model=list[UserRead])
async def list_users(
    include_deleted: bool = False,
    role: str | None = None,
    org_id: str | None = None,
    _admin: User = Depends(current_admin),
) -> list[UserRead]:
    """按创建时间升序返回账号。

    默认排除已删除账号；``include_deleted=true`` 查看保留的删除信息。
    支持按角色 / 组织机构筛选。
    """
    conditions = []
    if not include_deleted:
        conditions.append(User.deleted_at == None)  # noqa: E711
    if role:
        if role not in VALID_ROLES:
            raise HTTPException(status_code=422, detail='角色筛选不合法')
        conditions.append(User.role == role)
    if org_id:
        conditions.append(User.org_id == org_id)

    users = await User.find(*conditions).sort(+User.created_at).to_list()
    organizations = await list_organizations(include_deleted=True)
    org_names = {str(org.id): org.name for org in organizations}
    return [_to_user_read(user, org_names) for user in users]


@router.get('/admin/roles', response_model=RoleListResponse)
async def list_roles(_admin: User = Depends(current_admin)) -> RoleListResponse:
    """内置角色只读说明（角色不可在运行期增删改）。"""
    return RoleListResponse(
        roles=[
            RoleInfo(
                value=role,
                label=ROLE_LABELS[role],
                description=ROLE_DESCRIPTIONS[role],
                permissions=ROLE_PERMISSION_SUMMARY[role],
            )
            for role in (ROLE_USER, ROLE_ADMIN, ROLE_AUTHORIZER, ROLE_AUDITOR)
        ]
    )


@router.post(
    '/admin/users',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_user(
    payload: UserCreateRequest,
    _admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """提交"新建账号"申请；授权管理员审批后才真正创建。"""
    return await submit_change_request(
        op_type='user_create',
        target_id=None,
        payload=payload.model_dump(),
        actor=_admin,
        request=request,
    )


@router.patch(
    '/admin/users/{user_id}',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def update_user(
    user_id: str,
    payload: UserUpdateRequest,
    _admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """提交单类账号变更申请。

    每次只接受一类变更（密码 / 启用状态 / 角色 / 密级 / 资料），
    避免同一工单混合可撤销与不可撤销操作。
    """
    try:
        object_id = PydanticObjectId(user_id)
    except InvalidId:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='用户不存在',
        ) from None

    user = await User.get(object_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='用户不存在',
        )

    op_type, op_payload = resolve_user_update(user, payload)
    return await submit_change_request(
        op_type=op_type,
        target_id=user_id,
        payload=op_payload,
        actor=_admin,
        request=request,
    )


@router.delete(
    '/admin/users/{user_id}',
    response_model=ChangeRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_user(
    user_id: str,
    payload: UserDeleteRequest,
    _admin: User = Depends(current_admin),
    request: Request = None,
) -> ChangeRequestRead:
    """提交"删除账号"申请；删除为软删除，信息保留。"""
    return await submit_change_request(
        op_type='user_delete',
        target_id=user_id,
        payload=payload.model_dump(),
        actor=_admin,
        request=request,
    )

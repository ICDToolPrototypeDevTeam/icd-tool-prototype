# -*- coding: utf-8 -*-
"""认证与角色依赖封装。

业务路由统一从本模块取当前用户，避免各处直接依赖 fastapi-users 的工厂产物；
这里只做类型收窄、角色判断与依赖转发，不含业务逻辑。

权限矩阵（四角色互斥）：

- 业务用户：业务功能，不能进入账号管理 / 审批 / 审计中心；
- 系统管理员：业务功能 + 账号与组织机构管理（写操作提交审批），不能审批，
  **不能进入审计中心**；
- 授权管理员：仅审批与查看审计管理员日志，不能使用业务功能或管理系统；
- 审计管理员：仅审计中心。
"""
from __future__ import annotations

from fastapi import Depends, HTTPException, status

from app.auth.backend import current_active_user
from app.auth.models import User
from app.auth.roles import is_admin, is_auditor, is_authorizer


async def current_user(user: User = Depends(current_active_user)) -> User:
    """当前已激活用户；已软删除的账号即使持有效 Cookie 也按未登录处理。"""
    if getattr(user, 'deleted_at', None) is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='账号已被删除',
        )
    return user


async def current_admin(user: User = Depends(current_active_user)) -> User:
    """当前系统管理员；未登录 401，非系统管理员 403（授权 / 审计管理员也拒绝）。"""
    if getattr(user, 'deleted_at', None) is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='账号已被删除',
        )
    if not is_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='需要系统管理员权限',
        )
    return user


async def current_authorizer(user: User = Depends(current_active_user)) -> User:
    """当前授权管理员；未登录 401，非授权管理员 403。"""
    if getattr(user, 'deleted_at', None) is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='账号已被删除',
        )
    if not is_authorizer(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='需要授权管理员权限',
        )
    return user


async def current_auditor(user: User = Depends(current_active_user)) -> User:
    """当前审计管理员；未登录 401，非审计管理员 403（系统管理员也在此被拒绝）。"""
    if getattr(user, 'deleted_at', None) is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='账号已被删除',
        )
    if not is_auditor(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='需要审计管理员权限',
        )
    return user


async def require_business_access(
    user: User = Depends(current_active_user),
) -> User:
    """业务接口守卫：审计管理员与授权管理员均不得使用业务功能。"""
    if getattr(user, 'deleted_at', None) is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='账号已被删除',
        )
    if is_auditor(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='审计管理员仅可使用审计中心',
        )
    if is_authorizer(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='授权管理员仅可使用授权审批',
        )
    return user

# -*- coding: utf-8 -*-
"""用户账号变更操作：注册到授权审批表。

包含 8 类操作：新建、资料修改、重置密码、锁定、解锁、改角色、改密级、删除。
所有校验在提交时执行一次，执行时再校验一次，避免审批期间目标被改动。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from beanie import PydanticObjectId
from bson.errors import InvalidId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.approval.registry import (
    OperationError,
    OperationSpec,
    ValidatedOperation,
    register,
)
from app.auth.manager import user_manager
from app.auth.models import User
from app.auth.roles import (
    ROLE_ADMIN,
    ROLE_AUTHORIZER,
    ROLE_AUDITOR,
    ROLE_USER,
    VALID_ROLES,
    effective_role,
    role_label,
    role_to_superuser,
)
from app.auth.security_levels import (
    VALID_SECURITY_LEVELS,
    security_level_label,
)
from app.orgs.service import get_organization


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _get_user_raw(user_id: str) -> User | None:
    try:
        object_id = PydanticObjectId(user_id)
    except (InvalidId, TypeError):
        return None
    return await User.get(object_id)


async def _load_user(target_id: str | None, *, allow_deleted: bool = False) -> User:
    if not target_id:
        raise OperationError('缺少用户 ID', 400)
    user = await _get_user_raw(target_id)
    if user is None:
        raise OperationError('用户不存在', 404)
    if user.deleted_at is not None and not allow_deleted:
        raise OperationError('用户已被删除', 404)
    return user


def _user_name(user: User) -> str:
    return user.email


async def _active_role_count(role: str) -> int:
    return await User.find(
        User.role == role,
        User.is_active == True,  # noqa: E712
        User.deleted_at == None,  # noqa: E711
    ).count()


async def _ensure_role_removal_allowed(user: User, next_role: str) -> None:
    """最后一个活跃管理员 / 授权管理员不能被锁定、降级或删除。"""
    if not user.is_active or user.deleted_at is not None:
        return
    current = effective_role(user)
    if current == next_role:
        return
    if current == ROLE_ADMIN:
        if await _active_role_count(ROLE_ADMIN) <= 1:
            raise OperationError('系统必须至少保留一个活跃管理员', 409)
    if current == ROLE_AUTHORIZER:
        if await _active_role_count(ROLE_AUTHORIZER) <= 1:
            raise OperationError('系统必须至少保留一个活跃授权管理员', 409)


async def _ensure_lock_allowed(user: User) -> None:
    if not user.is_active or user.deleted_at is not None:
        return
    current = effective_role(user)
    if current == ROLE_ADMIN and await _active_role_count(ROLE_ADMIN) <= 1:
        raise OperationError('系统必须至少保留一个活跃管理员', 409)
    if current == ROLE_AUTHORIZER and await _active_role_count(ROLE_AUTHORIZER) <= 1:
        raise OperationError('系统必须至少保留一个活跃授权管理员', 409)


async def _org_name(org_id: str | None) -> str | None:
    if not org_id:
        return None
    org = await get_organization(org_id)
    if org is None:
        raise OperationError('所属组织不存在或已删除', 404)
    return org.name


def _validated_role(value: Any) -> str:
    role = str(value or "").strip()
    if role not in VALID_ROLES:
        raise OperationError('角色不合法', 400)
    return role


def _validated_level(value: Any) -> str:
    level = str(value or "").strip()
    if level not in VALID_SECURITY_LEVELS:
        raise OperationError('密级不合法', 400)
    return level


async def _user_version(user_id: str) -> int | None:
    user = await _get_user_raw(user_id)
    return None if user is None else user.version


# ---------------------------------------------------------------- 新建账号


async def _validate_user_create(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    username = str(payload.get("username") or "").strip().lower()
    if not username or any(ch.isspace() for ch in username) or len(username) > 64:
        raise OperationError('用户名不能为空、不能包含空白，且不超过 64 个字符', 400)
    password = str(payload.get("password") or "")
    if len(password) < 8:
        raise OperationError('密码至少 8 位', 400)
    role = _validated_role(payload.get("role") or ROLE_USER)
    level = _validated_level(payload.get("security_level") or "public")
    display_name = str(payload.get("display_name") or "").strip() or None
    if display_name and len(display_name) > 64:
        raise OperationError('姓名不超过 64 个字符', 400)
    org_id = payload.get("org_id") or None
    org_name = await _org_name(org_id)

    if await User.find_one(User.email == username) is not None:
        raise OperationError('用户名已存在（含已删除账号）', 409)

    password_hash = user_manager.password_helper.hash(password)
    detail = f'{role_label(role)}，密级：{security_level_label(level)}'
    if org_name:
        detail += f'，组织：{org_name}'
    return ValidatedOperation(
        target_type="user",
        target_id=None,
        target_label=username,
        payload={
            "username": username,
            "password_hash": password_hash,
            "role": role,
            "security_level": level,
            "display_name": display_name,
            "org_id": org_id,
            "org_name": org_name,
        },
        before=None,
        summary=f'新建账号「{username}」（{detail}）',
        revertible=True,
        dedupe_key=f'user_create:{username}',
    )


async def _apply_user_create(record, actor: User) -> dict[str, Any]:
    data = record.payload
    username = data["username"]
    if await User.find_one(User.email == username) is not None:
        raise OperationError('用户名已存在（含已删除账号）', 409)
    role = data["role"]
    user = User(
        email=username,
        hashed_password=data["password_hash"],
        is_verified=True,
        is_active=True,
        role=role,
        is_superuser=role_to_superuser(role),
        display_name=data.get("display_name"),
        security_level=data.get("security_level") or "public",
        org_id=data.get("org_id"),
        version=0,
    )
    try:
        await user.insert()
    except DuplicateKeyError:
        raise OperationError('用户名已存在（含已删除账号）', 409) from None
    return {"user_id": str(user.id), "version": 0}


async def _revert_user_create(record, actor: User) -> dict[str, Any]:
    user_id = (record.result or {}).get("user_id")
    if not user_id:
        return {}
    user = await _get_user_raw(user_id)
    if user is None or user.deleted_at is not None:
        return {}
    await _ensure_role_removal_allowed(user, ROLE_USER)
    now = _utcnow()
    user.deleted_at = now
    user.deleted_by = actor.email
    user.deleted_reason = '撤销新建账号申请'
    user.token_version += 1
    user.version += 1
    await user.save()
    return {"user_id": user_id, "version": user.version}


# ---------------------------------------------------------------- 资料修改


async def _validate_user_profile_update(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    data: dict[str, Any] = {}
    if "display_name" in payload:
        name = str(payload.get("display_name") or "").strip() or None
        if name and len(name) > 64:
            raise OperationError('姓名不超过 64 个字符', 400)
        data["display_name"] = name
    if "org_id" in payload:
        org_id = payload.get("org_id") or None
        data["org_id"] = org_id
        data["org_name"] = await _org_name(org_id)
    if not data:
        raise OperationError('没有需要变更的字段', 400)

    before = {
        "display_name": user.display_name,
        "org_id": user.org_id,
        "org_name": await _org_name(user.org_id),
    }
    changes: list[str] = []
    if "display_name" in data and data["display_name"] != user.display_name:
        changes.append(f'姓名 {user.display_name or "未设置"}→{data["display_name"] or "未设置"}')
    if "org_id" in data and data["org_id"] != user.org_id:
        changes.append(f'组织 {before["org_name"] or "未归属"}→{data["org_name"] or "未归属"}')
    if not changes:
        raise OperationError('没有实际变更', 409)

    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload=data,
        before=before,
        summary=f'修改账号「{_user_name(user)}」资料：' + '；'.join(changes),
        revertible=True,
        base_version=user.version,
        dedupe_key=f'user_profile_update:{user.id}',
    )


async def _apply_user_profile_update(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    data = record.payload
    if "display_name" in data:
        user.display_name = data["display_name"]
    if "org_id" in data:
        user.org_id = data["org_id"]
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _revert_user_profile_update(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id, allow_deleted=True)
    before = record.before or {}
    if "display_name" in before:
        user.display_name = before["display_name"]
    if "org_id" in before:
        user.org_id = before["org_id"]
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


# ---------------------------------------------------------------- 重置密码


async def _validate_user_password_reset(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    password = str(payload.get("password") or "")
    if len(password) < 8:
        raise OperationError('密码至少 8 位', 400)
    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload={"password_hash": user_manager.password_helper.hash(password)},
        before={},
        summary=f'重置账号「{_user_name(user)}」的密码（不可撤销）',
        revertible=False,
        base_version=user.version,
        dedupe_key=f'user_password_reset:{user.id}',
    )


async def _apply_user_password_reset(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    user.hashed_password = record.payload["password_hash"]
    user.token_version += 1
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


# ---------------------------------------------------------------- 锁定 / 解锁


async def _validate_user_lock(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    if not user.is_active:
        raise OperationError('账号已是锁定状态', 409)
    await _ensure_lock_allowed(user)
    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload={},
        before={"is_active": user.is_active},
        summary=f'锁定账号「{_user_name(user)}」',
        revertible=True,
        base_version=user.version,
        dedupe_key=f'user_lock:{user.id}',
    )


async def _apply_user_lock(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    if not user.is_active:
        raise OperationError('账号已是锁定状态', 409)
    user.is_active = False
    user.token_version += 1
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _revert_user_lock(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id, allow_deleted=True)
    user.is_active = bool((record.before or {}).get("is_active", True))
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _validate_user_unlock(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    if user.is_active:
        raise OperationError('账号已是启用状态', 409)
    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload={},
        before={"is_active": user.is_active},
        summary=f'解锁账号「{_user_name(user)}」',
        revertible=True,
        base_version=user.version,
        dedupe_key=f'user_unlock:{user.id}',
    )


async def _apply_user_unlock(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    if user.is_active:
        raise OperationError('账号已是启用状态', 409)
    user.is_active = True
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _revert_user_unlock(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id, allow_deleted=True)
    if not (record.before or {}).get("is_active", False):
        # 恢复到「锁定」：避免把最后一个活跃管理员 / 授权管理员锁掉。
        await _ensure_lock_allowed(user)
    user.is_active = bool((record.before or {}).get("is_active", False))
    if not user.is_active:
        user.token_version += 1
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


# ---------------------------------------------------------------- 修改角色


async def _validate_user_role_change(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    next_role = _validated_role(payload.get("role"))
    current_role = effective_role(user)
    if next_role == current_role:
        raise OperationError('目标角色与当前角色相同', 409)
    await _ensure_role_removal_allowed(user, next_role)
    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload={"role": next_role},
        before={"role": current_role},
        summary=(
            f'修改账号「{_user_name(user)}」角色：'
            f'{role_label(current_role)}→{role_label(next_role)}'
        ),
        revertible=True,
        base_version=user.version,
        dedupe_key=f'user_role_change:{user.id}',
    )


async def _apply_user_role_change(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    next_role = record.payload["role"]
    current_role = effective_role(user)
    if next_role == current_role:
        raise OperationError('目标角色与当前角色相同', 409)
    await _ensure_role_removal_allowed(user, next_role)
    user.role = next_role
    user.is_superuser = role_to_superuser(next_role)
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _revert_user_role_change(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id, allow_deleted=True)
    before_role = (record.before or {}).get("role") or ROLE_USER
    # 恢复到旧角色时同样要避免移除最后一个活跃管理员 / 授权管理员。
    await _ensure_role_removal_allowed(user, before_role)
    user.role = before_role
    user.is_superuser = role_to_superuser(before_role)
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


# ---------------------------------------------------------------- 修改密级


async def _validate_user_security_level_change(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    next_level = _validated_level(payload.get("security_level"))
    current_level = user.security_level or "public"
    if next_level == current_level:
        raise OperationError('目标密级与当前密级相同', 409)
    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload={"security_level": next_level},
        before={"security_level": current_level},
        summary=(
            f'修改账号「{_user_name(user)}」密级：'
            f'{security_level_label(current_level)}→{security_level_label(next_level)}'
        ),
        revertible=True,
        base_version=user.version,
        dedupe_key=f'user_security_level_change:{user.id}',
    )


async def _apply_user_security_level_change(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    user.security_level = record.payload["security_level"]
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _revert_user_security_level_change(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id, allow_deleted=True)
    user.security_level = (record.before or {}).get("security_level") or "public"
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


# ---------------------------------------------------------------- 删除账号


async def _validate_user_delete(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    user = await _load_user(target_id)
    if str(user.id) == str(actor.id):
        raise OperationError('不能删除当前登录账号', 409)
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise OperationError('删除原因不能为空', 400)
    await _ensure_lock_allowed(user)
    return ValidatedOperation(
        target_type="user",
        target_id=str(user.id),
        target_label=_user_name(user),
        payload={"reason": reason},
        before={"role": effective_role(user), "is_active": user.is_active},
        summary=f'删除账号「{_user_name(user)}」（原因：{reason}）',
        revertible=True,
        base_version=user.version,
        dedupe_key=f'user_delete:{user.id}',
    )


async def _apply_user_delete(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id)
    if str(user.id) == str(actor.id):
        raise OperationError('不能删除当前登录账号', 409)
    await _ensure_lock_allowed(user)
    now = _utcnow()
    user.deleted_at = now
    user.deleted_by = actor.email
    user.deleted_reason = record.payload.get("reason") or "删除账号"
    user.token_version += 1
    user.updated_at = now
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


async def _revert_user_delete(record, actor: User) -> dict[str, Any]:
    user = await _load_user(record.target_id, allow_deleted=True)
    user.deleted_at = None
    user.deleted_by = None
    user.deleted_reason = None
    user.updated_at = _utcnow()
    user.version += 1
    await user.save()
    return {"user_id": str(user.id), "version": user.version}


# ---------------------------------------------------------------- 兼容旧 PATCH


def resolve_user_update(user: User, payload) -> tuple[str, dict[str, Any]]:
    """把旧 PATCH 请求体映射为"一次只提交一类变更"的工单。

    ``UserUpdateRequest`` 的字段可能混合提交；这里要求每次只包含一类，
    避免一个工单里既有不可撤销的密码重置又有可撤销的角色变更。
    """
    fields = set(payload.model_fields_set)
    categories: list[str] = []

    has_password = "password" in fields and payload.password is not None
    has_active = "is_active" in fields and payload.is_active is not None
    has_role = (
        ("role" in fields and payload.role is not None)
        or ("is_superuser" in fields and payload.is_superuser is not None)
    )
    has_level = "security_level" in fields and payload.security_level is not None
    has_profile = bool(fields & {"display_name", "org_id"})

    if has_password:
        categories.append("password")
    if has_active:
        categories.append("active")
    if has_role:
        categories.append("role")
    if has_level:
        categories.append("level")
    if has_profile:
        categories.append("profile")

    if len(categories) != 1:
        raise HTTPException(
            status_code=422,
            detail='每次只能提交一类变更（密码 / 启用状态 / 角色 / 密级 / 资料）',
        )

    category = categories[0]
    if category == "password":
        return "user_password_reset", {"password": payload.password}
    if category == "active":
        if payload.is_active:
            return "user_unlock", {}
        return "user_lock", {}
    if category == "role":
        if payload.role is not None:
            next_role = payload.role
        elif payload.is_superuser:
            next_role = ROLE_ADMIN
        else:
            current = effective_role(user)
            next_role = current if current in (ROLE_AUDITOR, ROLE_AUTHORIZER) else ROLE_USER
        return "user_role_change", {"role": next_role}
    if category == "level":
        return "user_security_level_change", {"security_level": payload.security_level}
    profile: dict[str, Any] = {}
    if "display_name" in fields:
        profile["display_name"] = payload.display_name
    if "org_id" in fields:
        profile["org_id"] = payload.org_id
    return "user_profile_update", profile


# ---------------------------------------------------------------- 注册


def _register_all() -> None:
    specs = {
        "user_create": ("新建账号", _validate_user_create, _apply_user_create, _revert_user_create),
        "user_profile_update": (
            "修改账号资料",
            _validate_user_profile_update,
            _apply_user_profile_update,
            _revert_user_profile_update,
        ),
        "user_password_reset": (
            "重置账号密码",
            _validate_user_password_reset,
            _apply_user_password_reset,
            None,
        ),
        "user_lock": ("锁定账号", _validate_user_lock, _apply_user_lock, _revert_user_lock),
        "user_unlock": ("解锁账号", _validate_user_unlock, _apply_user_unlock, _revert_user_unlock),
        "user_role_change": (
            "修改账号角色",
            _validate_user_role_change,
            _apply_user_role_change,
            _revert_user_role_change,
        ),
        "user_security_level_change": (
            "修改账号密级",
            _validate_user_security_level_change,
            _apply_user_security_level_change,
            _revert_user_security_level_change,
        ),
        "user_delete": ("删除账号", _validate_user_delete, _apply_user_delete, _revert_user_delete),
    }
    for op_type, (label, validate, apply, revert) in specs.items():
        register(
            OperationSpec(
                op_type=op_type,
                label=label,
                module="users",
                validate=validate,
                apply=apply,
                revert=revert,
                get_version=_user_version,
            )
        )


_register_all()

# -*- coding: utf-8 -*-
"""组织机构变更操作：注册到授权审批表。

三类操作（新建 / 修改 / 删除）全部走授权审批；删除为软删除，信息保留。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from beanie import PydanticObjectId
from bson.errors import InvalidId

from app.approval.registry import (
    OperationError,
    OperationSpec,
    ValidatedOperation,
    register,
)
from app.auth.models import User
from app.orgs.models import Organization
from app.orgs.service import get_organization, org_version


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _load_org(target_id: str | None, *, allow_deleted: bool = False) -> Organization:
    if not target_id:
        raise OperationError('缺少组织机构 ID', 400)
    org = await get_organization(target_id, include_deleted=allow_deleted)
    if org is None:
        raise OperationError('组织机构不存在', 404)
    return org


async def _active_children(org_id: str) -> int:
    return await Organization.find(
        Organization.parent_id == org_id,
        Organization.deleted_at == None,  # noqa: E711
    ).count()


async def _active_members(org_id: str) -> int:
    return await User.find(
        User.org_id == org_id,
        User.deleted_at == None,  # noqa: E711
    ).count()


async def _parent_label(parent_id: str | None) -> str | None:
    if not parent_id:
        return None
    parent = await get_organization(parent_id)
    return parent.name if parent is not None else None


def _object_id(value: str | None) -> PydanticObjectId | None:
    if not value:
        return None
    try:
        return PydanticObjectId(value)
    except (InvalidId, TypeError):
        return None


async def _check_unique_name(
    name: str, parent_id: str | None, exclude_id: str | None = None
) -> None:
    conditions = [
        Organization.name == name,
        Organization.parent_id == parent_id,
        Organization.deleted_at == None,  # noqa: E711
    ]
    exclude_oid = _object_id(exclude_id)
    if exclude_oid is not None:
        conditions.append(Organization.id != exclude_oid)
    if await Organization.find(*conditions).count() > 0:
        raise OperationError('同一上级组织下已存在同名组织', 409)


async def _check_unique_code(code: str | None, exclude_id: str | None = None) -> None:
    if not code:
        return
    conditions = [
        Organization.code == code,
        Organization.deleted_at == None,  # noqa: E711
    ]
    exclude_oid = _object_id(exclude_id)
    if exclude_oid is not None:
        conditions.append(Organization.id != exclude_oid)
    if await Organization.find(*conditions).count() > 0:
        raise OperationError('组织编码已存在', 409)


async def _check_parent(parent_id: str | None, self_id: str | None = None) -> None:
    """校验上级组织存在且不构成环。"""
    if not parent_id:
        return
    current = parent_id
    seen: set[str] = set()
    while current:
        if self_id and current == self_id:
            raise OperationError('不能把组织移动到自身或其子组织下', 409)
        if current in seen:
            raise OperationError('组织层级存在循环', 409)
        seen.add(current)
        org = await get_organization(current)
        if org is None:
            raise OperationError('上级组织不存在或已删除', 404)
        current = org.parent_id


def _normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if "name" in payload:
        name = (payload.get("name") or "").strip()
        if not name:
            raise OperationError('组织名称不能为空', 400)
        result["name"] = name
    if "code" in payload:
        code = (payload.get("code") or "").strip()
        result["code"] = code or None
    if "parent_id" in payload:
        result["parent_id"] = payload.get("parent_id") or None
    if "sort_order" in payload:
        try:
            result["sort_order"] = int(payload.get("sort_order") or 0)
        except (TypeError, ValueError):
            raise OperationError('排序必须为整数', 400) from None
    if "description" in payload:
        description = (payload.get("description") or "").strip()
        result["description"] = description or None
    return result


async def _validate_org_create(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    data = _normalize_payload(payload)
    if "name" not in data:
        raise OperationError('组织名称不能为空', 400)
    parent_id = data.get("parent_id")
    await _check_parent(parent_id)
    await _check_unique_name(data["name"], parent_id)
    await _check_unique_code(data.get("code"))
    parent = await _parent_label(parent_id)
    summary = f'新建组织机构「{data["name"]}」'
    if parent:
        summary += f'（上级：{parent}）'
    return ValidatedOperation(
        target_type="org",
        target_id=None,
        target_label=data["name"],
        payload=data,
        before=None,
        summary=summary,
        revertible=True,
        dedupe_key=f'org_create:{parent_id or "root"}:{data["name"]}',
    )


async def _apply_org_create(record, actor: User) -> dict[str, Any]:
    data = record.payload
    await _check_parent(data.get("parent_id"))
    await _check_unique_name(data["name"], data.get("parent_id"))
    await _check_unique_code(data.get("code"))
    org = Organization(
        name=data["name"],
        code=data.get("code"),
        parent_id=data.get("parent_id"),
        sort_order=data.get("sort_order", 0),
        description=data.get("description"),
        version=0,
    )
    await org.insert()
    return {"org_id": str(org.id), "version": 0}


async def _revert_org_create(record, actor: User) -> dict[str, Any]:
    org_id = (record.result or {}).get("org_id")
    if not org_id:
        return {}
    org = await get_organization(org_id, include_deleted=True)
    if org is None or org.deleted_at is not None:
        return {}
    if await _active_children(org_id) > 0:
        raise OperationError('该组织下已有子组织，不能撤销新建', 409)
    if await _active_members(org_id) > 0:
        raise OperationError('该组织下已有成员，不能撤销新建', 409)
    now = _utcnow()
    org.deleted_at = now
    org.deleted_by = actor.email
    org.deleted_reason = '撤销新建组织机构申请'
    org.updated_at = now
    org.version += 1
    await org.save()
    return {"org_id": org_id, "version": org.version}


async def _validate_org_update(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    org = await _load_org(target_id)
    data = _normalize_payload(payload)
    if not data:
        raise OperationError('没有需要变更的字段', 400)

    next_name = data.get("name", org.name)
    next_parent = data.get("parent_id", org.parent_id) if "parent_id" in data else org.parent_id
    if "parent_id" in data:
        await _check_parent(next_parent, self_id=str(org.id))
    await _check_unique_name(next_name, next_parent, exclude_id=str(org.id))
    if "code" in data:
        await _check_unique_code(data.get("code"), exclude_id=str(org.id))

    before = {
        "name": org.name,
        "code": org.code,
        "parent_id": org.parent_id,
        "parent_name": await _parent_label(org.parent_id),
        "sort_order": org.sort_order,
        "description": org.description,
    }
    changes: list[str] = []
    if "name" in data and data["name"] != org.name:
        changes.append(f'名称 {org.name}→{data["name"]}')
    if "code" in data and data["code"] != org.code:
        changes.append(f'编码 {org.code or "无"}→{data["code"] or "无"}')
    if "parent_id" in data and data["parent_id"] != org.parent_id:
        old_parent = await _parent_label(org.parent_id) or "根组织"
        new_parent = await _parent_label(data["parent_id"]) or "根组织"
        changes.append(f'上级 {old_parent}→{new_parent}')
    if "sort_order" in data and data["sort_order"] != org.sort_order:
        changes.append(f'排序 {org.sort_order}→{data["sort_order"]}')
    if "description" in data and data["description"] != org.description:
        changes.append('说明已更新')
    if not changes:
        raise OperationError('没有实际变更', 409)

    return ValidatedOperation(
        target_type="org",
        target_id=str(org.id),
        target_label=org.name,
        payload=data,
        before=before,
        summary=f'修改组织机构「{org.name}」：' + '；'.join(changes),
        revertible=True,
        base_version=org.version,
        dedupe_key=f'org_update:{org.id}',
    )


async def _apply_org_update(record, actor: User) -> dict[str, Any]:
    org = await _load_org(record.target_id)
    data = record.payload
    now = _utcnow()
    for field in ("name", "code", "parent_id", "sort_order", "description"):
        if field in data:
            setattr(org, field, data[field])
    org.updated_at = now
    org.version += 1
    await org.save()
    return {"org_id": str(org.id), "version": org.version}


async def _revert_org_update(record, actor: User) -> dict[str, Any]:
    org = await _load_org(record.target_id, allow_deleted=True)
    before = record.before or {}
    # 撤销期间其他组织可能已改动，恢复前重新校验层级与重名。
    await _check_parent(before.get("parent_id"), self_id=str(org.id))
    await _check_unique_name(
        before.get("name") or org.name,
        before.get("parent_id"),
        exclude_id=str(org.id),
    )
    await _check_unique_code(before.get("code"), exclude_id=str(org.id))
    now = _utcnow()
    for field in ("name", "code", "parent_id", "sort_order", "description"):
        if field in before:
            setattr(org, field, before[field])
    org.updated_at = now
    org.version += 1
    await org.save()
    return {"org_id": str(org.id), "version": org.version}


async def _validate_org_delete(
    target_id: str | None, payload: dict[str, Any], actor: User
) -> ValidatedOperation:
    org = await _load_org(target_id)
    if await _active_children(str(org.id)) > 0:
        raise OperationError('该组织下还有未删除的子组织，不能删除', 409)
    if await _active_members(str(org.id)) > 0:
        raise OperationError('该组织下还有未删除的成员，不能删除', 409)
    reason = (payload.get("reason") or "").strip()
    if not reason:
        raise OperationError('删除原因不能为空', 400)
    return ValidatedOperation(
        target_type="org",
        target_id=str(org.id),
        target_label=org.name,
        payload={"reason": reason},
        before={
            "name": org.name,
            "code": org.code,
            "parent_id": org.parent_id,
            "parent_name": await _parent_label(org.parent_id),
        },
        summary=f'删除组织机构「{org.name}」（原因：{reason}）',
        revertible=True,
        base_version=org.version,
        dedupe_key=f'org_delete:{org.id}',
    )


async def _apply_org_delete(record, actor: User) -> dict[str, Any]:
    org = await _load_org(record.target_id)
    if await _active_children(str(org.id)) > 0:
        raise OperationError('该组织下还有未删除的子组织，不能删除', 409)
    if await _active_members(str(org.id)) > 0:
        raise OperationError('该组织下还有未删除的成员，不能删除', 409)
    now = _utcnow()
    org.deleted_at = now
    org.deleted_by = actor.email
    org.deleted_reason = record.payload.get("reason") or "删除组织机构"
    org.updated_at = now
    org.version += 1
    await org.save()
    return {"org_id": str(org.id), "version": org.version}


async def _revert_org_delete(record, actor: User) -> dict[str, Any]:
    org = await _load_org(record.target_id, allow_deleted=True)
    await _check_parent(org.parent_id, self_id=str(org.id))
    await _check_unique_name(org.name, org.parent_id, exclude_id=str(org.id))
    await _check_unique_code(org.code, exclude_id=str(org.id))
    now = _utcnow()
    org.deleted_at = None
    org.deleted_by = None
    org.deleted_reason = None
    org.updated_at = now
    org.version += 1
    await org.save()
    return {"org_id": str(org.id), "version": org.version}


register(
    OperationSpec(
        op_type="org_create",
        label="新建组织机构",
        module="orgs",
        validate=_validate_org_create,
        apply=_apply_org_create,
        revert=_revert_org_create,
        get_version=org_version,
    )
)
register(
    OperationSpec(
        op_type="org_update",
        label="修改组织机构",
        module="orgs",
        validate=_validate_org_update,
        apply=_apply_org_update,
        revert=_revert_org_update,
        get_version=org_version,
    )
)
register(
    OperationSpec(
        op_type="org_delete",
        label="删除组织机构",
        module="orgs",
        validate=_validate_org_delete,
        apply=_apply_org_delete,
        revert=_revert_org_delete,
        get_version=org_version,
    )
)

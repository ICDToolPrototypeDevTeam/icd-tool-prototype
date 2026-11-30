# -*- coding: utf-8 -*-
"""组织机构查询与树构建。"""
from __future__ import annotations

from beanie import PydanticObjectId
from bson.errors import InvalidId

from app.auth.models import User
from app.orgs.models import Organization
from app.orgs.schemas import OrgListResponse, OrgNode, OrgRead


def parse_org_id(org_id: str) -> PydanticObjectId | None:
    try:
        return PydanticObjectId(org_id)
    except (InvalidId, TypeError):
        return None


async def list_organizations(include_deleted: bool = False) -> list[Organization]:
    conditions = []
    if not include_deleted:
        conditions.append(Organization.deleted_at == None)  # noqa: E711
    return await Organization.find(*conditions).sort(
        +Organization.sort_order, +Organization.name
    ).to_list()


async def get_organization(
    org_id: str, include_deleted: bool = False
) -> Organization | None:
    object_id = parse_org_id(org_id)
    if object_id is None:
        return None
    org = await Organization.get(object_id)
    if org is None:
        return None
    if org.deleted_at is not None and not include_deleted:
        return None
    return org


async def org_version(org_id: str) -> int | None:
    org = await get_organization(org_id, include_deleted=True)
    return None if org is None else org.version


async def member_counts() -> dict[str, int]:
    """按组织统计未删除账号数（直接成员，不含子组织）。"""
    collection = User.get_motor_collection()
    pipeline = [
        {"$match": {"org_id": {"$ne": None}, "deleted_at": None}},
        {"$group": {"_id": "$org_id", "count": {"$sum": 1}}},
    ]
    cursor = collection.aggregate(pipeline)
    rows = await cursor.to_list(length=None)
    return {str(row["_id"]): int(row["count"]) for row in rows}


def _to_node(org: Organization, member_count: int) -> OrgNode:
    return OrgNode(
        id=str(org.id),
        name=org.name,
        code=org.code,
        parent_id=org.parent_id,
        sort_order=org.sort_order,
        description=org.description,
        member_count=member_count,
        is_deleted=org.deleted_at is not None,
        deleted_at=org.deleted_at,
        deleted_reason=org.deleted_reason,
    )


def build_tree(
    orgs: list[Organization], counts: dict[str, int]
) -> list[OrgNode]:
    nodes: dict[str, OrgNode] = {
        str(org.id): _to_node(org, counts.get(str(org.id), 0)) for org in orgs
    }
    roots: list[OrgNode] = []
    for org in orgs:
        node = nodes[str(org.id)]
        parent = nodes.get(org.parent_id) if org.parent_id else None
        if parent is not None:
            parent.children.append(node)
        else:
            roots.append(node)
    return roots


async def tree_response(include_deleted: bool = False) -> OrgListResponse:
    orgs = await list_organizations(include_deleted=include_deleted)
    counts = await member_counts()
    return OrgListResponse(items=build_tree(orgs, counts), total=len(orgs))


async def org_read(org: Organization) -> OrgRead:
    counts = await member_counts()
    return OrgRead(
        id=str(org.id),
        name=org.name,
        code=org.code,
        parent_id=org.parent_id,
        sort_order=org.sort_order,
        description=org.description,
        member_count=counts.get(str(org.id), 0),
        is_deleted=org.deleted_at is not None,
        deleted_at=org.deleted_at,
        deleted_reason=org.deleted_reason,
    )

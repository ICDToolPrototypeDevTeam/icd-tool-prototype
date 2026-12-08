# -*- coding: utf-8 -*-
"""账号角色定义与兼容读取。

角色四值（三员分立：系统管理员、授权管理员、审计管理员 + 业务用户）：

- ``user``       业务用户：使用分析工具；
- ``admin``      系统管理员：账号与组织机构管理，写操作需授权管理员审批，
                  **不能**进入审计中心，也不能审批；
- ``authorizer`` 授权管理员：**只能**审批系统管理员的变更申请，并查看审计
                  管理员的登录 / 操作日志，不能使用业务功能或管理系统；
- ``auditor``    审计管理员：**只能**使用审计中心。

四类角色互斥，一个账号最多持有一个角色。历史账号（本次改动前创建）没有
``role`` 字段，仅有 ``is_superuser``。读取时 ``effective_role`` 会按
``is_superuser`` 回退，启动时 ``ensure_user_roles`` 再把缺失字段补齐并同步
``is_superuser``，两者共同保证老账号行为不变。
"""
from __future__ import annotations

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLE_AUTHORIZER = "authorizer"
ROLE_AUDITOR = "auditor"
ROLE_ANONYMOUS = "anonymous"
ROLE_SYSTEM = "system"

VALID_ROLES = frozenset({ROLE_USER, ROLE_ADMIN, ROLE_AUTHORIZER, ROLE_AUDITOR})

ROLE_LABELS = {
    ROLE_USER: "业务用户",
    ROLE_ADMIN: "系统管理员",
    ROLE_AUTHORIZER: "授权管理员",
    ROLE_AUDITOR: "审计管理员",
    ROLE_ANONYMOUS: "未登录",
    ROLE_SYSTEM: "系统",
}

# 只读角色说明（用户管理页展示；角色为系统内置，不提供运行期配置）。
ROLE_DESCRIPTIONS = {
    ROLE_USER: "使用正确性 / 完整性分析，查看与下载本人任务与历史结果。",
    ROLE_ADMIN: "使用业务功能并管理账号与组织机构；所有写操作需授权管理员审批后生效。",
    ROLE_AUTHORIZER: "审批系统管理员提交的变更申请（通过 / 驳回），查看审计管理员的登录与操作日志。",
    ROLE_AUDITOR: "仅进入审计中心，查看全部登录日志、操作日志与系统运行状态。",
}

ROLE_PERMISSION_SUMMARY = {
    ROLE_USER: "正确性分析、完整性分析、历史结果（本人）",
    ROLE_ADMIN: "业务功能、账号管理、组织机构、模型设置（写操作需审批）",
    ROLE_AUTHORIZER: "授权审批、审计管理员日志（只读）",
    ROLE_AUDITOR: "审计中心（登录日志、操作日志、系统运行）",
}


def effective_role(user) -> str:
    """读取账号的有效角色；字段缺失/非法时按 ``is_superuser`` 兼容回退。"""
    raw = getattr(user, "role", None)
    if raw in VALID_ROLES:
        return raw
    return ROLE_ADMIN if bool(getattr(user, "is_superuser", False)) else ROLE_USER


def role_label(role: str | None) -> str:
    return ROLE_LABELS.get(role or "", role or "未知")


def is_admin(user) -> bool:
    return effective_role(user) == ROLE_ADMIN


def is_authorizer(user) -> bool:
    return effective_role(user) == ROLE_AUTHORIZER


def is_auditor(user) -> bool:
    return effective_role(user) == ROLE_AUDITOR


def role_to_superuser(role: str) -> bool:
    """``is_superuser`` 是历史权限字段，必须与角色保持同步。"""
    return role == ROLE_ADMIN

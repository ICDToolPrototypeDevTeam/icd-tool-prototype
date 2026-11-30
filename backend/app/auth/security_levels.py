# -*- coding: utf-8 -*-
"""用户密级定义。

密级是账号的安全属性，与角色（能做什么）正交。本阶段只记录、展示与审计，
不参与任务 / 结果的访问控制。
"""
from __future__ import annotations

SECURITY_PUBLIC = "public"
SECURITY_COMMERCIAL_SECRET = "commercial_secret"

VALID_SECURITY_LEVELS = frozenset({SECURITY_PUBLIC, SECURITY_COMMERCIAL_SECRET})

SECURITY_LEVEL_LABELS = {
    SECURITY_PUBLIC: "公开",
    SECURITY_COMMERCIAL_SECRET: "普通商密",
}


def security_level_label(level: str | None) -> str:
    return SECURITY_LEVEL_LABELS.get(level or "", level or "未设置")

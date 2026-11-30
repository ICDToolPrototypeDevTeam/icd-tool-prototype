# -*- coding: utf-8 -*-
"""用户密级定义。

密级是账号的安全属性，与角色（能做什么）正交。本阶段只记录、展示与审计，
不参与任务 / 结果的访问控制。
"""
from __future__ import annotations

from collections.abc import Iterable

SECURITY_PUBLIC = "public"
SECURITY_COMMERCIAL_SECRET = "commercial_secret"

VALID_SECURITY_LEVELS = frozenset({SECURITY_PUBLIC, SECURITY_COMMERCIAL_SECRET})

SECURITY_LEVEL_LABELS = {
    SECURITY_PUBLIC: "公开",
    SECURITY_COMMERCIAL_SECRET: "普通商密",
}


def security_level_label(level: str | None) -> str:
    return SECURITY_LEVEL_LABELS.get(level or "", level or "未设置")


def security_levels_label(levels: Iterable[str | None]) -> str:
    """多文件密级的汇总文案：按出现顺序去重，用「、」连接；空 → 未设置。"""
    labels: list[str] = []
    for level in levels:
        label = SECURITY_LEVEL_LABELS.get(level or "")
        if label and label not in labels:
            labels.append(label)
    return "、".join(labels) or "未设置"


def normalize_file_security_levels(raw: object) -> list[dict]:
    """把 manifest 中的文件密级清单规范化为 ``[{slot, name, security_level}]``。

    非法条目（旧数据 / 损坏 manifest）直接丢弃，保留上传顺序。
    """
    if not isinstance(raw, list):
        return []
    normalized: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        level = item.get("security_level")
        if level not in VALID_SECURITY_LEVELS:
            continue
        slot = item.get("slot")
        name = item.get("name")
        normalized.append({
            "slot": slot if isinstance(slot, str) else "",
            "name": name if isinstance(name, str) else "",
            "security_level": level,
        })
    return normalized

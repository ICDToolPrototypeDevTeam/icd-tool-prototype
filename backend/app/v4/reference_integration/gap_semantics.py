"""Shared distinction between blocking verification gaps and source provenance.

A referenced external document that was not supplied is a factual absence.  It
is not, by itself, an unverified technical assertion: whether the assertion is
material and can be verified from the supplied authoritative evidence is a
substantive judgment made by the judge.  Downstream projections keep that
provenance in a separate, informational channel so it stays visible without
being counted as a mandatory gap.
"""
from __future__ import annotations

from typing import Any

PROVENANCE_ONLY_KEY = "provenance_only_missing"
PROVENANCE_KEY = "provenance"
PROVENANCE_CODES_KEY = "provenance_codes"
MISSING_EXTERNAL_TARGET_CODE = "MISSING_TARGET_FILE"
PROVENANCE_SUMMARY_TITLE = "【非阻断来源说明】"

PROVENANCE_TEXT = {
    MISSING_EXTERNAL_TARGET_CODE: (
        "所引用的外部文件未随本次材料提供，目标内容未直接匹配。"
        "此为来源说明，不单独阻断。"
    ),
}


def is_provenance_only_missing(context: Any) -> bool:
    """Whether an aggregate context carries only the non-blocking provenance marker."""
    return isinstance(context, dict) and context.get(PROVENANCE_ONLY_KEY) is True


def provenance_text(code: str) -> str:
    return PROVENANCE_TEXT.get(code, "该项仅作来源说明，不单独阻断。")


def provenance_entries(context: Any) -> list[dict]:
    """Return safe informational entries from a context or merged note."""
    if not isinstance(context, dict):
        return []
    raw = context.get(PROVENANCE_KEY)
    if not isinstance(raw, list):
        return []
    result: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        code = item.get("code")
        role = item.get("role", "normative")
        if not isinstance(code, str) or not code or not isinstance(role, str):
            continue
        key = (code, role)
        if key in seen:
            continue
        seen.add(key)
        result.append({"code": code, "role": role})
    return result


def provenance_summary_lines(context: Any) -> list[str]:
    entries = provenance_entries(context)
    if not entries:
        return []
    lines: list[str] = []
    seen: set[str] = set()
    for item in entries:
        code = item["code"]
        if code in seen:
            continue
        seen.add(code)
        lines.append(f"- {code}：{provenance_text(code)}")
    return lines

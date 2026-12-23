# -*- coding: utf-8 -*-
"""Read-only judge channel for inherited sidecar evidence (ADR-014 step 1).

The chapter-inherited sidecar is non-normative.  This module projects the new
full inherited evidence (all trusted rows / technical columns, unmatched items
and diagnostics) into a dedicated ``context["judge"]["inherited"]`` channel
that is consumed only by the model-judge prompt.  It never touches
``context["model"]``, ``reference_match_clues`` or ``match_content``; report
projection stays separately controlled in ``units.py``.

Every value is re-validated through resolution.py's sidecar whitelist helpers,
so malformed, overlong, control-character, foreign-document or unauthorised
content is dropped silently.  Legitimate multi-line raw table cell values are
kept with their newlines intact in the judge entries; rendering indents their
continuation lines under the enclosing assertion bullet.  Rendering is purely
structural: raw headers, identities, values, units and locators are shown
verbatim after validation and no business vocabulary is hard-coded here.
"""
from __future__ import annotations

import copy
import json
from typing import Any

from app.v4.reference_integration.resolution import (
    _INHERITED_REASONS,
    _INHERITED_ROLES,
    _is_inherited_ref,
    _safe_inherited_diagnostics,
    _safe_inherited_from,
    _safe_inherited_ref,
    _safe_inherited_rows,
    _safe_inherited_unmatched,
    _safe_sidecar_locator,
)

JUDGE_SECTION_TITLE = "### 章节继承证据对照（只读、非规范）"

JUDGE_FIXED_NOTICE = (
    "以下继承证据为非规范、只读的辅助对照材料，仅用于与匹配 EoICD 块逐字段对照，"
    "发现不一致或缺口如实报告；不改变强制约束、规范覆盖和阻断判断，"
    "不得改变强制约束、规范覆盖和阻断判断；"
    "继承证据不得单独作为“已覆盖”的依据。"
)

_SOURCE_FIELDS = (
    "source_req_key",
    "source_hlr_id",
    "source_ref_id",
    "subject",
    "direction",
)

_REASON_TEXT = {
    "INHERITED_ROWS": "已从目标表提取可信匹配行（非规范辅助，不代表规范覆盖）",
    "INHERITED_PARTIAL": "已提取部分可信匹配行，同时存在未命中项、缺失属性或诊断等缺口",
    "INHERITED_POINTER_ONLY": "当前目标表未找到或未确认可信匹配行，不生成猜测断言",
}

_ROLE_TEXT = {
    "explanatory": "辅助说明",
    "referential": "参考性说明",
}

_UNMATCHED_KIND_TEXT = {
    "technical_token": "技术标识符",
    "quoted_literal": "引号字面量",
    "enumerated_item": "枚举项",
}

_DIAGNOSTIC_TEXT = {
    "INHERITED_IDENTITY_CONFLICT": "同一身份对应多行且字段取值不同，存在冲突，需逐行核对",
    "INHERITED_AMBIGUOUS_MATCH": "同一待查项匹配到多个不同身份行，存在歧义，需逐行核对",
    "INHERITED_TRUNCATED_ROWS": "匹配行数超过上限，已截断，后续行未提供",
    "INHERITED_TRUNCATED_FIELDS": "字段数超过上限，已截断，后续字段未提供",
    "INHERITED_DUPLICATE_ROWS_COLLAPSED": "相邻且完全重复的物理行已折叠为一行",
}

_IDENTITY_ORDER = (
    "signal",
    "channel",
    "direction",
    "device",
    "parameter",
    "label",
)

_LOCATOR_ORDER = (
    "doc_id",
    "block_id",
    "table_index",
    "sheet",
    "range",
    "header_row",
    "row",
    "col",
    "header_col",
    "cell",
    "section",
    "paragraph",
    "header",
)


def _safe_judge_source(raw: Any) -> dict[str, str] | None:
    source = _safe_inherited_from(raw)
    if source is None:
        return None
    return {key: source.get(key, "") for key in _SOURCE_FIELDS}


def _sanitize_judge_entry(raw: Any) -> dict[str, Any] | None:
    """Rebuild one judge entry from whitelisted fields only.

    Returns ``None`` for non-dict, illegal role / reason code, invalid source
    or target locator, and for entries that carry no evidence at all (no rows,
    no unmatched items and no diagnostics).  Accepted multi-line raw table
    values keep their original newlines in ``rows``.
    """
    if not isinstance(raw, dict):
        return None
    role = raw.get("role")
    reason = raw.get("reason_code")
    if not isinstance(role, str) or role not in _INHERITED_ROLES:
        return None
    if not isinstance(reason, str) or reason not in _INHERITED_REASONS:
        return None
    source = _safe_judge_source(raw.get("source"))
    if source is None:
        return None
    target_locator = _safe_sidecar_locator(raw.get("target_locator"))
    if target_locator is None:
        return None
    rows, _dropped = _safe_inherited_rows(raw.get("rows"), target_locator["doc_id"])
    if reason == "INHERITED_POINTER_ONLY":
        # Pointer-only never carries trusted rows / guessed assertions.
        rows = []
    unmatched = _safe_inherited_unmatched(raw.get("unmatched_items"))
    diagnostics = _safe_inherited_diagnostics(raw.get("diagnostics"))
    if not (rows or unmatched or diagnostics):
        return None
    return {
        "role": role,
        "reason_code": reason,
        "source": source,
        "target_locator": target_locator,
        "rows": rows,
        "unmatched_items": unmatched,
        "diagnostics": diagnostics,
    }


def build_judge_entries(
    refs: list[dict[str, Any]],
    perm_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build read-only judge entries for model-authorised inherited refs.

    Only inherited sidecar refs with a legal non-normative role, a legal
    reason code, valid source metadata and a valid target locator whose target
    document is model-readable are projected.  Report permission is ignored
    here (report projection is owned by ``units.py``).  Refs without any
    evidence (no rows and no unmatched items / diagnostics) produce no entry.
    """
    if not isinstance(refs, (list, tuple)):
        return []
    permissions = perm_map if isinstance(perm_map, dict) else {}
    entries: list[dict[str, Any]] = []
    for ref in refs:
        if not isinstance(ref, dict) or not _is_inherited_ref(ref):
            continue
        # Gate on the raw role / reason first: an unknown raw reason must be
        # rejected instead of being silently downgraded by the sanitizer.
        raw_role = ref.get("role")
        raw_reason = ref.get("reason_code")
        if not isinstance(raw_role, str) or raw_role not in _INHERITED_ROLES:
            continue
        if not isinstance(raw_reason, str) or raw_reason not in _INHERITED_REASONS:
            continue
        safe = _safe_inherited_ref(ref)
        if not isinstance(safe, dict):
            continue
        role = safe.get("role")
        reason = safe.get("reason_code")
        if not isinstance(role, str) or role not in _INHERITED_ROLES:
            continue
        if not isinstance(reason, str) or reason not in _INHERITED_REASONS:
            continue
        candidates = safe.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            continue
        target_locator = candidates[0]
        if not isinstance(target_locator, dict):
            continue
        doc_id = target_locator.get("doc_id")
        perm = permissions.get(doc_id) if isinstance(doc_id, str) and doc_id else None
        if not isinstance(perm, dict) or perm.get("model_allowed") is not True:
            continue
        source = _safe_judge_source(safe.get("inherited_from"))
        if source is None:
            continue
        rows = safe.get("inherited_rows")
        rows = rows if isinstance(rows, list) else []
        unmatched = safe.get("inherited_unmatched")
        unmatched = unmatched if isinstance(unmatched, list) else []
        diagnostics = safe.get("inherited_diagnostics")
        diagnostics = diagnostics if isinstance(diagnostics, list) else []
        if not (rows or unmatched or diagnostics):
            continue
        entries.append(
            copy.deepcopy(
                {
                    "role": role,
                    "reason_code": reason,
                    "source": source,
                    "target_locator": copy.deepcopy(target_locator),
                    "rows": rows,
                    "unmatched_items": unmatched,
                    "diagnostics": diagnostics,
                }
            )
        )
    return entries


def _format_locator(locator: Any) -> str:
    if not isinstance(locator, dict):
        return "未提供"
    parts: list[str] = []
    for key in _LOCATOR_ORDER:
        value = locator.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, str) and value:
            parts.append(f"{key}={value}")
        elif isinstance(value, int) and value >= 0:
            parts.append(f"{key}={value}")
    return "，".join(parts) if parts else "未提供"


def _format_identity(identity: Any) -> str:
    if not isinstance(identity, dict):
        return "未提供"
    parts = [
        f"{key}={identity[key]}"
        for key in _IDENTITY_ORDER
        if isinstance(identity.get(key), str) and identity[key]
    ]
    return "，".join(parts) if parts else "未提供"


# Multi-line raw table values keep their line breaks in the judge entries for
# fidelity, but in the flat prompt each continuation line is indented to align
# with the assertion text after the "    - " bullet.  This keeps every line
# under the assertion bullet and prevents an embedded newline from starting a
# new top-level bullet or heading.
_ASSERTION_CONTINUATION_INDENT = "      "


def _format_value(
    raw_value: str,
    unit: str,
    *,
    continuation_indent: str = _ASSERTION_CONTINUATION_INDENT,
) -> str:
    """Format ``raw_value`` and ``unit`` for one assertion line.

    Single-line values render byte-for-byte as before.  Multi-line values keep
    every line in order: line breaks are normalised to ``\\n`` and each
    continuation line is prefixed with ``continuation_indent``.  Tabs and inner
    spacing stay verbatim after validation; empty and whitespace-only values
    behave exactly as before (validated evidence never contains blank values).
    """
    value = f"{raw_value} {unit}" if unit else raw_value
    if not raw_value.strip():
        return value
    if "\n" not in value and "\r" not in value:
        return value
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return ("\n" + continuation_indent).join(normalized.split("\n"))


def _render_assertion(assertion: dict[str, Any]) -> str:
    attribute = assertion["attribute"]
    header = assertion.get("header") or ""
    column_key = assertion.get("column_key") or ""
    title = header or attribute
    meta: list[str] = []
    if header and header != attribute:
        meta.append(f"属性={attribute}")
    if column_key:
        meta.append(f"列键={column_key}")
    locator = assertion.get("locator")
    if isinstance(locator, dict) and locator:
        meta.append(f"位置={_format_locator(locator)}")
    meta_text = f"（{'；'.join(meta)}）" if meta else ""
    value_text = _format_value(assertion["raw_value"], assertion.get("unit") or "")
    return f"    - 字段「{title}」{meta_text} = {value_text}"


def _render_row_lines(index: int, row: dict[str, Any]) -> list[str]:
    lines = [
        f"  - 第 {index} 行（row_key={row['row_key']}）："
        f"身份 {_format_identity(row.get('identity'))}"
    ]
    matched_items = row.get("matched_items") or []
    if matched_items:
        lines.append("    - 命中项：" + "、".join(matched_items))
    source_row_keys = row.get("source_row_keys") or []
    if source_row_keys:
        lines.append("    - 来源物理行：" + "、".join(source_row_keys))
    for assertion in row.get("assertions") or []:
        lines.append(_render_assertion(assertion))
    return lines


def _render_entry_lines(index: int, entry: dict[str, Any]) -> list[str]:
    role = entry["role"]
    reason = entry["reason_code"]
    source = entry["source"]
    direction = source.get("direction") or "未注明"
    reason_text = _REASON_TEXT.get(reason, "继承证据存在未说明的情况，请结合原始表核对")
    role_text = _ROLE_TEXT.get(role, "非规范引用")
    lines = [
        f"- 继承引用 {index}：{role_text}（role={role}）；原因码 {reason}（{reason_text}）",
        f"  - 来源：{source.get('subject', '')}（方向：{direction}）；"
        f"来源需求 {source.get('source_hlr_id', '')}；"
        f"来源引用 {source.get('source_ref_id', '')}；"
        f"来源键 {source.get('source_req_key', '')}",
        f"  - 目标位置：{_format_locator(entry.get('target_locator'))}",
    ]
    rows = entry.get("rows") or []
    if rows:
        lines.append(f"  - 证据行（共 {len(rows)} 行）：")
        for row_index, row in enumerate(rows, start=1):
            lines.extend(_render_row_lines(row_index, row))
    else:
        lines.append(
            "  - 证据行：无（当前目标表未找到或未确认可信匹配行，不生成猜测断言）"
        )
    for item in entry.get("unmatched_items") or []:
        kind = item.get("kind")
        kind_text = _UNMATCHED_KIND_TEXT.get(kind, "候选条目")
        lines.append(
            f"  - 未命中项：「{item.get('surface', '')}」（类别：{kind_text}；"
            "当前目标表未找到对应身份行，未生成断言）"
        )
    for diagnostic in entry.get("diagnostics") or []:
        code = diagnostic.get("code", "")
        text = _DIAGNOSTIC_TEXT.get(code, "存在继承证据抽取诊断，需结合原始表核对")
        row_keys = diagnostic.get("row_keys") or []
        suffix = f"；相关行：{'、'.join(row_keys)}" if row_keys else ""
        lines.append(f"  - 诊断 {code}：{text}{suffix}")
    return lines


def render_inherited_judge_lines(entries: list[dict[str, Any]]) -> list[str]:
    """Render inherited judge entries as deterministic plain-text prompt lines.

    Entries are re-sanitised before rendering; invalid entries are skipped and
    never raise.  An empty list is returned when nothing renderable remains.
    """
    if not isinstance(entries, (list, tuple)):
        return []
    # Render with a stable 1-based index over the surviving entries only.
    rendered: list[str] = []
    index = 0
    for raw in entries:
        entry = _sanitize_judge_entry(raw)
        if entry is None:
            continue
        index += 1
        rendered.extend(_render_entry_lines(index, entry))
    return rendered


def merge_judge_entries(contexts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Merge ``judge.inherited`` across contexts, de-duplicating by stable JSON.

    Only dict entries are kept, in first-seen order.  Returns ``None`` when no
    entry survives so callers can omit the ``judge`` key entirely.  Inputs are
    never mutated and returned entries are deep copies.
    """
    if not isinstance(contexts, (list, tuple)):
        return None
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for context in contexts:
        if not isinstance(context, dict):
            continue
        judge = context.get("judge")
        if not isinstance(judge, dict):
            continue
        inherited = judge.get("inherited")
        if not isinstance(inherited, list):
            continue
        for entry in inherited:
            if not isinstance(entry, dict):
                continue
            key = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            merged.append(copy.deepcopy(entry))
    if not merged:
        return None
    return {"inherited": merged}

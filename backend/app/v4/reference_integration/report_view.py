# -*- coding: utf-8 -*-
"""Safe report projection for reference enrichment (B-P0-6).

This module converts unit reference contexts into deterministic, redacted notes
that may be appended to human-facing reports.  It reads only the ``report``
view (already permission-filtered by ``units.py``), public structured evidence
and safe reason codes.  It never reads free ``reason`` / ``match_text`` text,
never exposes document ids, and never copies restricted values or locators.
"""
from __future__ import annotations

import re
from typing import Any

from app.v4.reference_integration.gap_semantics import (
    PROVENANCE_SUMMARY_TITLE,
    is_provenance_only_missing,
    provenance_entries,
    provenance_text,
)

NOTE_TITLE = "【引用核对提示】"

_GAP_TEXT = {
    "MODEL_DISALLOWED": (
        "引用依据来自未授权模型使用的附件，未能核实（MODEL_DISALLOWED），需人工确认"
    ),
    "REPORT_DISALLOWED": (
        "引用依据来自未授权展示的附件，未在报告展示（REPORT_DISALLOWED），需人工确认"
    ),
    "MISSING_ROWS": "引用存在缺失或未覆盖的表格行（MISSING_ROWS），需人工确认",
    "DUPLICATE_ROWS": "引用存在逻辑重复行（DUPLICATE_ROWS），需人工确认",
    "DUPLICATE_ROW_KEY": "引用存在重复物理行标识（DUPLICATE_ROW_KEY），需人工确认",
    "OUT_OF_SCOPE_ROWS": "引用覆盖了范围外的表格行（OUT_OF_SCOPE_ROWS），需人工确认",
    "AMBIGUOUS": "引用存在多个候选，无法唯一确定（AMBIGUOUS），需人工确认",
    "MISSING": "引用目标缺失（MISSING），需人工确认",
    "CONFLICT": "引用候选值存在冲突（CONFLICT），需人工确认",
    "UNSUPPORTED": "引用来源格式不受支持（UNSUPPORTED），需人工确认",
    "PARTIAL": "引用核实不完整（PARTIAL），需人工确认",
    "UNCONFIRMED": "规范性引用尚未确认（UNCONFIRMED），需人工确认",
    "UNRESOLVED": "存在未决引用项（UNRESOLVED），需人工确认",
    "UNMATCHED_UNIT": "存在未匹配的分析单元（UNMATCHED_UNIT），需人工确认",
    "MODEL_ERROR": "存在模型调用失败（MODEL_ERROR），需人工确认",
    "UNIT_ERROR": "存在未成功的裁判结果（UNIT_ERROR），需人工确认",
    "UNIT_NEEDS_REVIEW": "存在需复核的分析单元（UNIT_NEEDS_REVIEW），需人工确认",
    "CONSERVATIVE_REVIEW": "依据保守规则需人工复核（CONSERVATIVE_REVIEW），需人工确认",
    "DEGRADED": "模型调用降级，需人工确认（DEGRADED）",
}

_ROLE_TEXT = {
    "normative": "已确认规范性约束",
    "auxiliary": "引用文件技术内容",
    "referential": "参考性引用",
    "coverage": "来源核对",
    "explanatory": "引用文件技术内容",
}

_ROLE_ORDER = ("normative", "coverage", "explanatory", "referential")
_COVERAGE_COUNTER_KEYS = (
    "expected_rows",
    "processed_rows",
    "unmatched_rows",
    "pending_rows",
    "duplicate_rows",
    "duplicate_row_keys",
    "out_of_scope_rows",
)
_GAP_RANK = {
    "REPORT_DISALLOWED": 10,
    "MODEL_DISALLOWED": 20,
    "MISSING": 30,
    "CONFLICT": 40,
    "AMBIGUOUS": 50,
    "UNSUPPORTED": 60,
    "PARTIAL": 70,
    "UNCONFIRMED": 80,
    "MISSING_ROWS": 90,
    "DUPLICATE_ROWS": 91,
    "DUPLICATE_ROW_KEY": 92,
    "OUT_OF_SCOPE_ROWS": 93,
    "UNRESOLVED": 94,
    "UNMATCHED_UNIT": 95,
    "MODEL_ERROR": 96,
    "UNIT_ERROR": 97,
    "UNIT_NEEDS_REVIEW": 98,
    "CONSERVATIVE_REVIEW": 99,
    "DEGRADED": 100,
}


def _clean(value: Any) -> str:
    text = str(value if value is not None else "")
    return " ".join(text.replace("\r", " ").replace("\n", " ").split())


def _safe_code(code: Any) -> str:
    text = _clean(code).upper()
    if text and all(ch.isalnum() or ch == "_" for ch in text):
        return text[:48]
    return "UNKNOWN"


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _role(value: Any, default: str = "normative") -> str:
    role = _clean(value).lower()
    if role in {"normative", "auxiliary", "explanatory", "referential", "coverage"}:
        return role
    return default


def _gap_text(code: str) -> str:
    return _GAP_TEXT.get(code, f"引用存在未决项（{code}），需人工确认")


def _safe_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, str) and value.strip().isdigit():
        return max(0, int(value.strip()))
    return 0


# ---------------------------------------------------------------------------
# Permission map (defense in depth; units.py already filtered report view)
# ---------------------------------------------------------------------------


def _attachment_records(attachments: Any) -> list[dict]:
    records: list[dict] = []
    if isinstance(attachments, list):
        for item in attachments:
            if isinstance(item, dict):
                records.append(item)
    elif isinstance(attachments, dict):
        if "doc_id" in attachments:
            records.append(attachments)
        else:
            for key, item in attachments.items():
                if isinstance(item, dict):
                    record = dict(item)
                    record.setdefault("doc_id", key)
                    records.append(record)
                elif isinstance(item, bool):
                    records.append({
                        "doc_id": key,
                        "model_allowed": item,
                        "report_allowed": item,
                    })
    return records


def _permission_maps(attachments: Any) -> tuple[dict[str, dict], dict[str, bool], bool]:
    by_id: dict[str, dict] = {}
    by_name: dict[str, bool] = {}
    records = _attachment_records(attachments)
    for record in records:
        doc_id = record.get("doc_id")
        if not isinstance(doc_id, str) or not doc_id:
            continue
        selected = record.get("selected")
        allowed = record.get("report_allowed") is True and selected is not False
        name = _clean(record.get("name"))
        by_id[doc_id] = {"name": name, "report_allowed": allowed}
        if name:
            by_name[name] = allowed
    return by_id, by_name, bool(records)


def _snapshot_main_name(main_snapshot: Any) -> str:
    if not isinstance(main_snapshot, dict):
        return ""
    name = main_snapshot.get("name")
    if isinstance(name, str) and name.strip():
        return name
    return ""


def _source_allowed(
    source: Any,
    by_id: dict[str, dict],
    by_name: dict[str, bool],
    has_attachments: bool,
    main_display_name: str = "",
) -> tuple[bool, str]:
    """Return (allowed, public display name)."""
    if not isinstance(source, dict):
        return False, ""
    doc_id = _clean(source.get("doc_id"))
    source_name = _clean(source.get("name"))
    if doc_id == "main":
        return True, main_display_name or source_name or "软件高层需求"
    if not has_attachments:
        # Without attachment metadata there is no basis to prove report
        # permission for a non-main source; deny by default.
        return False, ""
    if doc_id:
        entry = by_id.get(doc_id)
        if entry is None:
            if source_name and by_name.get(source_name) is True:
                return True, source_name
            return False, ""
        if entry.get("report_allowed") is not True:
            return False, ""
        return True, entry.get("name") or source_name
    if source_name:
        allowed = by_name.get(source_name) is True
        return allowed, source_name if allowed else ""
    return False, ""


def _locator_int(value: Any, minimum: int) -> int | None:
    if type(value) is int and value >= minimum:
        return value
    return None


def _word_locator_pieces(source: dict) -> list[str]:
    table_index = _locator_int(source.get("table_index"), 0)
    row = _locator_int(source.get("row"), 1)
    col = _locator_int(source.get("col"), 1)
    header_row = _locator_int(source.get("header_row"), 1)
    header_col = _locator_int(source.get("header_col"), 1)
    pieces: list[str] = []
    if table_index is not None:
        pieces.append(f"表{table_index}")
    if row is not None and col is not None:
        pieces.append(f"第{row}行第{col}列")
    elif row is not None:
        pieces.append(f"第{row}行")
    elif col is not None:
        pieces.append(f"第{col}列")
    if header_row is not None and header_col is not None:
        pieces.append(f"表头第{header_row}行第{header_col}列")
    elif header_row is not None:
        pieces.append(f"表头第{header_row}行")
    elif header_col is not None:
        pieces.append(f"表头第{header_col}列")
    return pieces


def _render_location(source: dict, display_name: str) -> str:
    sheet = _clean(source.get("sheet"))
    range_ = _clean(source.get("range"))
    cell = _clean(source.get("cell"))
    header = _clean(source.get("header"))
    section = _clean(source.get("section"))
    paragraph = _clean(source.get("paragraph"))
    block_id = _clean(source.get("block_id"))
    word_pieces = _word_locator_pieces(source)

    base = display_name
    target = ""
    cell_target = range_ or cell
    if sheet:
        if cell_target:
            target = f"/{sheet}!{cell_target}"
        elif header:
            target = f"/{sheet}!{header}"
        else:
            target = f"/{sheet}"
    elif cell_target:
        target = f"!{cell_target}"
    elif section or paragraph or word_pieces or block_id:
        pieces: list[str] = []
        if section:
            pieces.append(f"第{section}节")
        if paragraph:
            pieces.append(f"第{paragraph}段")
        pieces.extend(word_pieces)
        if block_id:
            pieces.append(f"块 {block_id}")
        target = "/" + "/".join(pieces)

    result = f"{base}{target}" if base else target.lstrip("/")
    if header and not (sheet and not cell_target):
        result = f"{result}（表头 {header}）" if result else f"表头 {header}"
    return result


def _reference_row_key(source: Any, locator_text: str) -> tuple:
    """Stable key for grouping selected cells that belong to one referenced row."""
    if not isinstance(source, dict):
        return ("locator", locator_text)
    doc_id = _clean(source.get("doc_id"))
    sheet = _clean(source.get("sheet"))
    cell_range = _clean(source.get("range") or source.get("cell"))
    if sheet and cell_range:
        match = re.match(r"([A-Za-z]{1,3})(\d+)", cell_range)
        if match:
            return ("excel", doc_id, sheet, int(match.group(2)))
    block_id = _clean(source.get("block_id"))
    row = _locator_int(source.get("row"), 1)
    if block_id and row is not None:
        return ("word", doc_id, block_id, row)
    return ("locator", doc_id, locator_text)


def _bundle_index(bundle: Any) -> dict:
    """Index document blocks for resolving referenced table rows to full content."""
    index: dict = {"by_block_id": {}, "sheets": {}, "blocks": []}
    if not isinstance(bundle, dict):
        return index
    blocks = bundle.get("blocks")
    if not isinstance(blocks, list):
        return index
    index["blocks"] = blocks
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_id = _clean(block.get("block_id"))
        if block_id:
            index["by_block_id"][block_id] = block
        if block.get("kind") == "sheet_region":
            key = (_clean(block.get("doc_id")), _clean(block.get("sheet")))
            index["sheets"].setdefault(key, []).append(block)
    return index


def _column_letter(col_index: int) -> str:
    value = col_index
    out = ""
    while value > 0:
        value, rem = divmod(value - 1, 26)
        out = chr(65 + rem) + out
    return out


def _bundle_row_pairs(index: dict | None, source: Any) -> list[tuple[str, str, tuple]]:
    """Return [(header_text, cell_value, column_key)] for the referenced row."""
    if not index or not isinstance(source, dict):
        return []
    doc_id = _clean(source.get("doc_id"))
    sheet = _clean(source.get("sheet"))
    cell_range = _clean(source.get("range") or source.get("cell"))
    if sheet and cell_range:
        match = re.match(r"([A-Za-z]{1,3})(\d+)", cell_range)
        if match:
            row_num = int(match.group(2))
            for block in index["sheets"].get((doc_id, sheet), []):
                rows = block.get("rows")
                if not isinstance(rows, list) or not rows:
                    continue
                row_start = int(block.get("row_start", 1) or 1)
                rel = row_num - row_start
                if rel < 0 or rel >= len(rows):
                    continue
                header_map: dict[int, str] = {}
                letter_map: dict[int, str] = {}
                for header in block.get("headers") or []:
                    if not isinstance(header, dict) or header.get("col") is None:
                        continue
                    try:
                        col_num = int(header["col"])
                    except (TypeError, ValueError):
                        continue
                    header_map[col_num] = _clean(header.get("header_text"))
                    letter = _clean(header.get("col_letter")) or _column_letter(col_num)
                    letter_map[col_num] = letter.upper()
                col_start = int(block.get("col_start", 1) or 1)
                if not header_map:
                    header_rows = block.get("header_rows") or []
                    header_abs = row_start
                    if header_rows and isinstance(header_rows[0], int):
                        header_abs = header_rows[0]
                    h_rel = header_abs - row_start
                    if 0 <= h_rel < len(rows):
                        for offset, text in enumerate(rows[h_rel] or []):
                            header_map[col_start + offset] = _clean(text)
                pairs: list[tuple[str, str, tuple]] = []
                values = rows[rel] if isinstance(rows[rel], list) else []
                for offset, raw in enumerate(values):
                    value = _clean(raw)
                    if not value:
                        continue
                    col_num = col_start + offset
                    header = header_map.get(col_num, "")
                    if not header:
                        continue
                    col_key = ("excel", letter_map.get(col_num) or _column_letter(col_num))
                    pairs.append((header, value, col_key))
                if pairs:
                    return pairs
            return []

    block_id = _clean(source.get("block_id"))
    row_num = _locator_int(source.get("row"), 1)
    if block_id and row_num is not None:
        block = index["by_block_id"].get(block_id)
        if not isinstance(block, dict):
            return []
        rows = block.get("rows")
        if not isinstance(rows, list) or row_num - 1 < 0 or row_num - 1 >= len(rows):
            return []
        header_row = _locator_int(source.get("header_row"), 1)
        if header_row is None:
            header_rows = block.get("header_rows") or []
            if header_rows and isinstance(header_rows[-1], int):
                header_row = header_rows[-1]
        headers: list = []
        if header_row and header_row != row_num and header_row - 1 < len(rows):
            headers = rows[header_row - 1] if isinstance(rows[header_row - 1], list) else []
        if not headers and rows:
            headers = rows[0] if isinstance(rows[0], list) else []
        values = rows[row_num - 1] if isinstance(rows[row_num - 1], list) else []
        pairs = []
        for offset, raw in enumerate(values):
            value = _clean(raw)
            header = _clean(headers[offset]) if offset < len(headers) else ""
            if not value or not header:
                continue
            pairs.append((header, value, ("word", offset + 1)))
        return pairs
    return []


def _record_reference_row(
    groups: dict[tuple, dict],
    source: Any,
    locator_text: str,
    *,
    attribute: str = "",
    raw_value: str = "",
    unit: str = "",
) -> None:
    key = _reference_row_key(source, locator_text)
    group = groups.get(key)
    if group is None:
        group = {
            "order": len(groups),
            "source": dict(source) if isinstance(source, dict) else {},
            "locators": [],
            "fields": [],
        }
        groups[key] = group
    if locator_text and locator_text not in group["locators"]:
        group["locators"].append(locator_text)
    if attribute or raw_value or unit:
        field = (
            attribute,
            raw_value,
            unit,
            dict(source) if isinstance(source, dict) else {},
        )
        if field not in group["fields"]:
            group["fields"].append(field)


def _unit_for_column(fields: list[tuple], col_key: tuple, value: str, header: str) -> str:
    for attribute, raw_value, unit, locator in fields:
        if not unit or raw_value != value:
            continue
        if col_key[0] == "word":
            if locator.get("col") != col_key[1]:
                continue
        elif col_key[0] == "excel":
            cell = _clean(locator.get("range") or locator.get("cell"))
            match = re.match(r"([A-Za-z]{1,3})", cell)
            if not match or match.group(1).upper() != col_key[1]:
                continue
        else:
            continue
        if unit.casefold() in header.casefold():
            return ""
        return unit
    return ""


def _build_reference_rows(
    bundle: Any, row_groups: dict[tuple, dict]
) -> list[dict[str, str]]:
    index = _bundle_index(bundle) if isinstance(bundle, dict) else None
    references: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for group in sorted(row_groups.values(), key=lambda item: item["order"]):
        pairs = _bundle_row_pairs(index, group.get("source"))
        content_lines: list[str] = []
        if pairs:
            for header, value, col_key in pairs:
                suffix = _unit_for_column(group["fields"], col_key, value, header)
                content_lines.append(
                    f"{header}：{value}{(' ' + suffix) if suffix else ''}"
                )
        else:
            for attribute, raw_value, unit, _locator in group["fields"]:
                if not attribute and not raw_value:
                    continue
                piece = f"{attribute}={raw_value}" if attribute else raw_value
                if unit:
                    piece = f"{piece} {unit}"
                content_lines.append(piece)
        location = "\n".join(group["locators"])
        content = "\n".join(content_lines)
        if not location and not content:
            continue
        marker = (location, content)
        if marker in seen:
            continue
        seen.add(marker)
        references.append({"location": location, "content": content})
    return references


_BLOCKING_SUMMARY_TITLE = "【未核实项 / 引用核对缺口】"


def _split_reference_summary(raw_summary: str) -> tuple[str, str]:
    """Separate legacy blocking gap text from non-blocking provenance text."""
    lines = raw_summary.strip().splitlines()
    sections: dict[str, list[str]] = {}
    active = ""
    for line in lines:
        heading = line.strip()
        if heading in {_BLOCKING_SUMMARY_TITLE, PROVENANCE_SUMMARY_TITLE}:
            active = heading
            sections.setdefault(active, [])
        elif active:
            sections[active].append(line.rstrip())
    if not sections:
        return "\n".join(line.rstrip() for line in lines).strip(), ""
    blocking = "\n".join(sections.get(_BLOCKING_SUMMARY_TITLE, [])).strip()
    provenance = "\n".join(sections.get(PROVENANCE_SUMMARY_TITLE, [])).strip()
    return blocking, provenance


def _provenance_detail_from_parts(merged: dict) -> str:
    raw_summary = merged.get("summary")
    if not isinstance(raw_summary, str) or not raw_summary.strip():
        return ""
    _blocking, provenance = _split_reference_summary(raw_summary)
    return f"{PROVENANCE_SUMMARY_TITLE}\n{provenance}" if provenance else ""


def _gap_detail_from_parts(
    merged: dict, ordered_gaps: list[dict], safe_coverage: dict
) -> str:
    raw_summary = merged.get("summary")
    if isinstance(raw_summary, str) and raw_summary.strip():
        blocking, _provenance = _split_reference_summary(raw_summary)
        return blocking
    parts: list[str] = []
    for gap in ordered_gaps:
        if not isinstance(gap, dict):
            continue
        code = _safe_code(gap.get("code"))
        if not code or code in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
            continue
        text = _clean(gap.get("text")) or _gap_text(code)
        parts.append(f"- {text}")
    if isinstance(safe_coverage, dict) and safe_coverage.get("complete") is False:
        expected = safe_coverage.get("expected_rows")
        processed = safe_coverage.get("processed_rows")
        parts.append(
            "- 来源行核对不完整"
            f"（预期 {expected if isinstance(expected, int) else '未知'} 行，"
            f"已处理 {processed if isinstance(processed, int) else '未知'} 行）"
        )
    return "\n".join(parts)


_REFERENCE_SECTION_RE = re.compile(
    r"(?:^|\n{2,})【(?:未核实项\s*/\s*引用核对缺口|引用核对提示|非阻断来源说明)】.*?"
    r"(?=(?:\n{2,}【)|\Z)",
    re.S,
)


def strip_reference_sections(text: Any) -> str:
    """Remove B-generated reference sections from human-facing analysis text.

    The structured equivalent is written to the dedicated ``引用核对`` sheet.
    Other analysis text is preserved verbatim.
    """
    value = str(text if text is not None else "")
    if not value:
        return ""
    cleaned = _REFERENCE_SECTION_RE.sub("", value)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Notes construction
# ---------------------------------------------------------------------------


def _format_constraint_value(entry: dict) -> str:
    attribute = _clean(entry.get("attribute"))
    raw_value = entry.get("raw_value")
    if raw_value is None:
        raw_value = entry.get("value")
    value = _clean(raw_value)
    unit = _clean(entry.get("unit"))
    if not attribute and not value:
        return ""
    piece = f"{attribute}={value}" if attribute else value
    if unit:
        piece = f"{piece} {unit}"
    return piece


_INHERITED_ROLE_LABELS = {
    "explanatory": "说明性引用（章节继承）",
    "referential": "参考性引用（章节继承）",
}
# Labels written by older releases; accepted for rendering already-saved notes.
_INHERITED_LEGACY_LABELS = frozenset({
    "辅助说明（章节继承）",
    "参考性引用（章节继承）",
})
_INHERITED_LABELS = (
    frozenset(_INHERITED_ROLE_LABELS.values()) | _INHERITED_LEGACY_LABELS
)
_INHERITED_STATUS = {
    "INHERITED_ROWS": "行级核实",
    "INHERITED_PARTIAL": "部分核实",
    "INHERITED_POINTER_ONLY": "仅表指针",
}
_INHERITED_STATUS_LABELS = frozenset(_INHERITED_STATUS.values())
_INHERITED_STATUS_TO_REASON = {
    label: reason for reason, label in _INHERITED_STATUS.items()
}
_INHERITED_NOTICE = {
    "INHERITED_ROWS": "已核实断言",
    "INHERITED_PARTIAL": "未完全核实：仅展示已核实的继承属性",
    "INHERITED_POINTER_ONLY": "仅表指针：未核实到可信行值",
}
_INHERITED_TEXT_LIMITS = {
    "source_req_key": 128,
    "source_hlr_id": 128,
    "source_ref_id": 64,
    "subject": 200,
    "attribute": 128,
    "raw_value": 512,
    "unit": 32,
}
_INHERITED_LOCATOR_STRING_LIMITS = {
    "doc_id": 128,
    "sheet": 128,
    "range": 128,
    "header": 128,
    "cell": 64,
    "section": 128,
    "paragraph": 64,
    "block_id": 128,
}
_INHERITED_LOCATOR_STRING_FIELDS = (
    "sheet",
    "range",
    "header",
    "cell",
    "section",
    "paragraph",
    "block_id",
)
_INHERITED_LOCATOR_INT_MINIMUMS = (
    ("table_index", 0),
    ("row", 1),
    ("col", 1),
    ("header_row", 1),
    ("header_col", 1),
)
_INHERITED_MAX_ROWS = 100
_INHERITED_MAX_ASSERTIONS_PER_ROW = 64
_INHERITED_MAX_ASSERTIONS = 200
_INHERITANCE_COUNT_KEYS = (
    "inherited_requirements",
    "rows_verified_requirements",
    "partial_requirements",
    "pointer_only_requirements",
)


def _inherited_has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _inherited_text(value: Any, limit: int) -> str | None:
    """Strict single-line inherited text: reject every C0 control and DEL."""
    if not isinstance(value, str) or len(value) > limit:
        return None
    if _inherited_has_control(value):
        return None
    cleaned = value.strip()
    return cleaned or None


def _inherited_raw_value(value: Any, limit: int) -> str | None:
    """Validate a raw table cell value (mirrors resolution sidecar policy).

    Multi-line cells are legitimate: CRLF and lone CR are normalised to
    ``\\n`` and interior ``\\n`` / ``\\t`` are preserved byte-for-byte after
    stripping outer whitespace.  NUL, other C0 controls and DEL are rejected,
    as are non-str, overlong and blank values.  Stored note/projection values
    keep the original newlines; display helpers flatten them via ``_clean``.
    """
    if not isinstance(value, str) or len(value) > limit:
        return None
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    for ch in normalized:
        code = ord(ch)
        if code == 127 or (code < 32 and code not in (9, 10)):
            return None
    cleaned = normalized.strip()
    return cleaned or None


def _inherited_unit(value: Any) -> str | None:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > _INHERITED_TEXT_LIMITS["unit"]:
        return None
    if _inherited_has_control(value):
        return None
    return value.strip()


def _inherited_locator(raw: Any) -> dict | None:
    """Rebuild a safe locator from fixed fields; never copy unknown keys."""
    if not isinstance(raw, dict):
        return None
    doc_id = _inherited_text(
        raw.get("doc_id"), _INHERITED_LOCATOR_STRING_LIMITS["doc_id"]
    )
    if doc_id is None:
        return None
    safe: dict = {"doc_id": doc_id}
    for key in _INHERITED_LOCATOR_STRING_FIELDS:
        value = _inherited_text(
            raw.get(key), _INHERITED_LOCATOR_STRING_LIMITS.get(key, 128)
        )
        if value is not None:
            safe[key] = value
    for key, minimum in _INHERITED_LOCATOR_INT_MINIMUMS:
        value = raw.get(key)
        if type(value) is int and value >= minimum:
            safe[key] = value
    return safe


def _inherited_location(locator: dict, display_name: str) -> str:
    rendered = _clean(_render_location(locator, display_name))
    if rendered:
        return rendered
    pieces: list[str] = []
    for key, prefix in (
        ("sheet", "工作表 "),
        ("range", "区域 "),
        ("cell", "单元格 "),
        ("header", "表头 "),
        ("section", "第"),
        ("paragraph", "第"),
        ("block_id", "块 "),
    ):
        value = _clean(locator.get(key))
        if not value:
            continue
        if key == "section":
            pieces.append(f"第{value}节")
        elif key == "paragraph":
            pieces.append(f"第{value}段")
        else:
            pieces.append(f"{prefix}{value}")
    table_index = _locator_int(locator.get("table_index"), 0)
    if table_index is not None:
        pieces.insert(0, f"表{table_index}")
    row = _locator_int(locator.get("row"), 1)
    col = _locator_int(locator.get("col"), 1)
    if row is not None and col is not None:
        pieces.append(f"第{row}行第{col}列")
    elif row is not None:
        pieces.append(f"第{row}行")
    elif col is not None:
        pieces.append(f"第{col}列")
    return "/".join(piece for piece in pieces if piece) or "未注明位置"


# Auxiliary (non-normative) inherited report fields.  These bounds mirror the
# sidecar whitelist; every value is re-validated here so report_view never
# trusts an upstream projection blindly.  Only structural vocabulary lives
# here: no header names, signals, messages or system names are hard-coded.
_INHERITED_REPORT_EXTRA_LIMITS = {
    "header": 128,
    "column_key": 128,
    "unmatched_surface": 128,
    "diagnostic_code": 64,
}
_INHERITED_UNMATCHED_KINDS = frozenset(
    {"technical_token", "quoted_literal", "enumerated_item"}
)
_INHERITED_MAX_UNMATCHED = 50
_INHERITED_MAX_DIAGNOSTICS = 50
_INHERITED_DIAGNOSTIC_TEXT = {
    "INHERITED_IDENTITY_CONFLICT": "同一身份对应多行且字段取值不同，存在冲突，需逐行核对",
    "INHERITED_AMBIGUOUS_MATCH": "同一待查项匹配到多个不同身份行，存在歧义，需逐行核对",
    "INHERITED_TRUNCATED_ROWS": "匹配行数超过上限，已截断，后续行未提供",
    "INHERITED_TRUNCATED_FIELDS": "字段数超过上限，已截断，后续字段未提供",
    "INHERITED_DUPLICATE_ROWS_COLLAPSED": "相邻且完全重复的物理行已折叠为一行",
}
_INHERITED_DIAGNOSTIC_FALLBACK = "存在继承证据抽取诊断，需结合原始表核对"


def _inherited_report_assertion(
    raw: Any,
    *,
    target_doc_id: str,
    by_id: dict[str, dict],
    by_name: dict[str, bool],
    has_attachments: bool,
    main_display_name: str,
) -> dict | None:
    if not isinstance(raw, dict):
        return None
    attribute = _inherited_text(
        raw.get("attribute"), _INHERITED_TEXT_LIMITS["attribute"]
    )
    raw_value = _inherited_raw_value(
        raw.get("raw_value"), _INHERITED_TEXT_LIMITS["raw_value"]
    )
    unit = _inherited_unit(raw.get("unit"))
    if attribute is None or raw_value is None or unit is None:
        return None
    locator = _inherited_locator(raw.get("locator"))
    if locator is None or locator.get("doc_id") != target_doc_id:
        return None
    allowed, display_name = _source_allowed(
        locator, by_id, by_name, has_attachments, main_display_name
    )
    if not allowed:
        return None
    location = _inherited_location(locator, display_name)
    # Optional technical header / column key.  When a valid raw header is
    # present the displayed field name is the raw header (never an inferred or
    # business-mapped label); otherwise the legacy attribute text path is kept.
    header = _inherited_text(
        raw.get("header"), _INHERITED_REPORT_EXTRA_LIMITS["header"]
    )
    column_key = _inherited_text(
        raw.get("column_key"), _INHERITED_REPORT_EXTRA_LIMITS["column_key"]
    )
    field_name = header if header is not None else attribute
    text = _format_constraint_value(
        {"attribute": field_name, "raw_value": raw_value, "unit": unit}
    )
    if not text:
        return None
    built: dict = {
        "attribute": attribute,
        "raw_value": raw_value,
        "unit": unit,
        "text": text,
        "location": location,
    }
    if header is not None:
        built["header"] = header
    if column_key is not None:
        built["column_key"] = column_key
    return built


def _build_inherited_note_item(
    raw: Any,
    *,
    by_id: dict[str, dict],
    by_name: dict[str, bool],
    has_attachments: bool,
    main_display_name: str,
) -> dict | None:
    """Build one report inherited item from the cleaned unit context only.

    Inherited rows/assertions are used as-is; this function never consults the
    source bundle or re-expands a physical row.  Missing report permission drops
    the item silently (no REPORT_DISALLOWED gap is ever created here).
    """
    if not isinstance(raw, dict):
        return None
    role = raw.get("role")
    if not isinstance(role, str) or role not in _INHERITED_ROLE_LABELS:
        return None
    raw_reason = raw.get("reason_code")
    if not isinstance(raw_reason, str) or raw_reason not in _INHERITED_STATUS:
        return None
    raw_source = raw.get("source")
    if not isinstance(raw_source, dict):
        return None
    source_req_key = _inherited_text(
        raw_source.get("source_req_key"), _INHERITED_TEXT_LIMITS["source_req_key"]
    )
    source_hlr_id = _inherited_text(
        raw_source.get("source_hlr_id"), _INHERITED_TEXT_LIMITS["source_hlr_id"]
    )
    source_ref_id = _inherited_text(
        raw_source.get("source_ref_id"), _INHERITED_TEXT_LIMITS["source_ref_id"]
    )
    subject = _inherited_text(
        raw_source.get("subject"), _INHERITED_TEXT_LIMITS["subject"]
    )
    if (
        source_req_key is None
        or source_hlr_id is None
        or source_ref_id is None
        or subject is None
    ):
        return None
    raw_direction = raw_source.get("direction")
    if not isinstance(raw_direction, str) or _inherited_has_control(raw_direction):
        return None
    direction = raw_direction.strip()
    if direction not in ("", "外入", "外出"):
        return None
    target_locator = _inherited_locator(raw.get("target_locator"))
    if target_locator is None:
        return None
    allowed, target_display_name = _source_allowed(
        target_locator, by_id, by_name, has_attachments, main_display_name
    )
    if not allowed:
        return None
    target_location = _inherited_location(target_locator, target_display_name)

    assertions: list[dict] = []
    dropped = False
    if raw_reason != "INHERITED_POINTER_ONLY":
        raw_rows = raw.get("rows")
        if raw_rows is None:
            raw_rows = []
        if not isinstance(raw_rows, list):
            raw_rows = []
            dropped = True
        total_assertions = 0
        accepted_rows = 0
        for raw_row in raw_rows:
            if accepted_rows >= _INHERITED_MAX_ROWS:
                dropped = True
                break
            if not isinstance(raw_row, dict):
                dropped = True
                continue
            raw_assertions = raw_row.get("assertions")
            if not isinstance(raw_assertions, list):
                dropped = True
                continue
            row_assertions: list[dict] = []
            for raw_assertion in raw_assertions:
                if (
                    len(row_assertions) >= _INHERITED_MAX_ASSERTIONS_PER_ROW
                    or total_assertions >= _INHERITED_MAX_ASSERTIONS
                ):
                    dropped = True
                    break
                built = _inherited_report_assertion(
                    raw_assertion,
                    target_doc_id=target_locator["doc_id"],
                    by_id=by_id,
                    by_name=by_name,
                    has_attachments=has_attachments,
                    main_display_name=main_display_name,
                )
                if built is None:
                    dropped = True
                    continue
                row_assertions.append(built)
                total_assertions += 1
            if not row_assertions:
                dropped = True
                continue
            assertions.extend(row_assertions)
            accepted_rows += 1
    if raw_reason == "INHERITED_ROWS" and assertions:
        effective_reason = "INHERITED_PARTIAL" if dropped else "INHERITED_ROWS"
    elif raw_reason == "INHERITED_PARTIAL" and assertions:
        effective_reason = "INHERITED_PARTIAL"
    else:
        effective_reason = "INHERITED_POINTER_ONLY"
    if effective_reason == "INHERITED_POINTER_ONLY":
        assertions = []

    # Optional non-normative auxiliary notes.  They never affect assertions,
    # rows, reason code, status or statistics; invalid entries are dropped.
    unmatched_items: list[dict] = []
    raw_unmatched = raw.get("unmatched_items")
    if isinstance(raw_unmatched, list):
        for raw_unmatched_item in raw_unmatched:
            if len(unmatched_items) >= _INHERITED_MAX_UNMATCHED:
                break
            if not isinstance(raw_unmatched_item, dict):
                continue
            surface = _inherited_text(
                raw_unmatched_item.get("surface"),
                _INHERITED_REPORT_EXTRA_LIMITS["unmatched_surface"],
            )
            kind = raw_unmatched_item.get("kind")
            if (
                surface is None
                or not isinstance(kind, str)
                or kind not in _INHERITED_UNMATCHED_KINDS
            ):
                continue
            unmatched_items.append({"surface": surface, "kind": kind})

    diagnostics: list[dict] = []
    raw_diagnostics = raw.get("diagnostics")
    if isinstance(raw_diagnostics, list):
        for raw_diagnostic in raw_diagnostics:
            if len(diagnostics) >= _INHERITED_MAX_DIAGNOSTICS:
                break
            if not isinstance(raw_diagnostic, dict):
                continue
            code = _inherited_text(
                raw_diagnostic.get("code"),
                _INHERITED_REPORT_EXTRA_LIMITS["diagnostic_code"],
            )
            if code is None or code not in _INHERITED_DIAGNOSTIC_TEXT:
                continue
            # Only the whitelisted code is kept in the note item; internal row
            # keys stay out of the report-facing structure.
            diagnostics.append({"code": code})

    item: dict = {
        "label": _INHERITED_ROLE_LABELS[role],
        "status_label": _INHERITED_STATUS[effective_reason],
        "reason_code": effective_reason,
        "source_req_key": source_req_key,
        "source_hlr_id": source_hlr_id,
        "source_ref_id": source_ref_id,
        "subject": subject,
        "direction": direction,
        "target_location": target_location,
        "assertions": assertions,
        "notice": _INHERITED_NOTICE[effective_reason],
    }
    if unmatched_items:
        item["unmatched_items"] = unmatched_items
    if diagnostics:
        item["diagnostics"] = diagnostics
    return item


def _safe_inherited_display(value: Any) -> str:
    """Flatten inherited text to one readable display line.

    ``_clean`` first turns line breaks and tabs (including those inside
    validated multi-line raw table values) into spaces and collapses
    whitespace runs, so every visible line segment is preserved.  The final
    filter only drops non-printing control characters that could never come
    from a validated field.
    """
    text = _clean(value)
    return "".join(ch for ch in text if ord(ch) >= 32 and ord(ch) != 127)


def _inherited_assertion_display_text(assertion: dict) -> str:
    """Display one assertion: raw header + value + unit when a header exists."""
    header = _inherited_text(
        assertion.get("header"), _INHERITED_REPORT_EXTRA_LIMITS["header"]
    )
    if header is not None:
        raw_value = _inherited_raw_value(
            assertion.get("raw_value"), _INHERITED_TEXT_LIMITS["raw_value"]
        )
        unit = _inherited_unit(assertion.get("unit"))
        if raw_value is not None and unit is not None:
            header_text = _format_constraint_value(
                {"attribute": header, "raw_value": raw_value, "unit": unit}
            )
            if header_text:
                return _safe_inherited_display(header_text)
    # Legacy items without a valid header keep the exact old text path.
    text = _safe_inherited_display(assertion.get("text"))
    if not text:
        text = _safe_inherited_display(_format_constraint_value(assertion))
    return text


def _inherited_unmatched_display_lines(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    rendered: list[str] = []
    for entry in raw:
        if len(rendered) >= _INHERITED_MAX_UNMATCHED:
            break
        if not isinstance(entry, dict):
            continue
        surface = _inherited_text(
            entry.get("surface"),
            _INHERITED_REPORT_EXTRA_LIMITS["unmatched_surface"],
        )
        kind = entry.get("kind")
        if (
            surface is None
            or not isinstance(kind, str)
            or kind not in _INHERITED_UNMATCHED_KINDS
        ):
            continue
        rendered.append(
            "未命中项："
            f"{_safe_inherited_display(surface)}（当前目标表未找到，未生成断言）"
        )
    return rendered


def _inherited_diagnostic_display_lines(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    rendered: list[str] = []
    for entry in raw:
        if len(rendered) >= _INHERITED_MAX_DIAGNOSTICS:
            break
        if not isinstance(entry, dict):
            continue
        code = _inherited_text(
            entry.get("code"), _INHERITED_REPORT_EXTRA_LIMITS["diagnostic_code"]
        )
        if code is None:
            continue
        description = _INHERITED_DIAGNOSTIC_TEXT.get(code)
        if description is None:
            # Unknown diagnostic codes never raise and never echo raw input.
            rendered.append(f"核对诊断：{_INHERITED_DIAGNOSTIC_FALLBACK}")
        else:
            rendered.append(
                f"核对诊断：{_safe_inherited_display(description)}"
                f"（{_safe_inherited_display(code)}）"
            )
    return rendered


def _inherited_display_lines(item: Any) -> list[str]:
    """Deterministic lines for note["references"] / formatted notes / sheet."""
    if not isinstance(item, dict):
        return []
    lines: list[str] = []
    label = _safe_inherited_display(item.get("label"))
    if label in _INHERITED_LABELS:
        lines.append(label)
    reason = _safe_inherited_display(item.get("reason_code")).strip()
    status_label = _safe_inherited_display(item.get("status_label"))
    if reason in _INHERITED_STATUS:
        status_label = _INHERITED_STATUS[reason]
    elif status_label not in _INHERITED_STATUS_LABELS:
        status_label = ""
    notice = _safe_inherited_display(item.get("notice"))
    inferred_reason = (
        reason
        if reason in _INHERITED_NOTICE
        else _INHERITED_STATUS_TO_REASON.get(status_label, "")
    )
    if inferred_reason in _INHERITED_NOTICE:
        # Always project the current structural status wording, including when
        # reading already-saved notes that still carry older notice text.
        notice = _INHERITED_NOTICE[inferred_reason]

    source_req_key = _safe_inherited_display(item.get("source_req_key"))
    source_hlr_id = _safe_inherited_display(item.get("source_hlr_id"))
    source_ref_id = _safe_inherited_display(item.get("source_ref_id"))
    if source_req_key or source_hlr_id or source_ref_id:
        lines.append(
            "来源父需求/父引用："
            f"{source_req_key or '未注明'} / "
            f"{source_hlr_id or '未注明'} / {source_ref_id or '未注明'}"
        )
    subject = _safe_inherited_display(item.get("subject"))
    direction = _safe_inherited_display(item.get("direction"))
    if subject or direction:
        lines.append(
            f"对象/方向：{subject or '未注明'} / {direction or '未注明'}"
        )
    target_location = _safe_inherited_display(item.get("target_location"))
    if target_location:
        lines.append(f"目标位置：{target_location}")
    raw_assertions = item.get("assertions")
    if isinstance(raw_assertions, list):
        for assertion in raw_assertions:
            if not isinstance(assertion, dict):
                continue
            text = _inherited_assertion_display_text(assertion)
            if not text:
                continue
            location = _safe_inherited_display(assertion.get("location"))
            if location:
                lines.append(f"已核实断言：{text}（位置：{location}）")
            else:
                lines.append(f"已核实断言：{text}")
    lines.extend(_inherited_unmatched_display_lines(item.get("unmatched_items")))
    lines.extend(_inherited_diagnostic_display_lines(item.get("diagnostics")))
    if status_label:
        status_line = f"核实状态：{status_label}"
        if notice:
            status_line = f"{status_line}；{notice}"
        lines.append(status_line)
    elif notice:
        lines.append(notice)
    return lines


def _inherited_reference_entry(item: Any) -> dict | None:
    lines = _inherited_display_lines(item)
    if not lines:
        return None
    location = _safe_inherited_display(
        item.get("target_location") if isinstance(item, dict) else ""
    )
    return {"location": location, "content": "\n".join(lines)}


def _inherited_reference_entries(raw_inherited: Any) -> list[dict]:
    entries: list[dict] = []
    if not isinstance(raw_inherited, list):
        return entries
    for item in raw_inherited:
        entry = _inherited_reference_entry(item)
        if entry is not None:
            entries.append(entry)
    return entries


def _inherited_pointer_notice(raw_inherited: Any) -> str:
    notices: list[str] = []
    if not isinstance(raw_inherited, list):
        return ""
    for item in raw_inherited:
        if not isinstance(item, dict):
            continue
        reason = _safe_inherited_display(item.get("reason_code")).strip()
        status_label = _safe_inherited_display(item.get("status_label"))
        if reason in _INHERITED_STATUS:
            status_label = _INHERITED_STATUS[reason]
        pointer = reason == "INHERITED_POINTER_ONLY" or status_label == "仅表指针"
        if not pointer:
            continue
        inferred = (
            reason
            if reason in _INHERITED_STATUS
            else _INHERITED_STATUS_TO_REASON.get(status_label, "")
        )
        notice = _INHERITED_NOTICE.get(inferred, "")
        if notice and notice not in notices:
            notices.append(notice)
    return "\n".join(notices)


def _derive_inheritance_counts_from_notes(note_items: list[tuple[str, dict]]) -> dict[str, int]:
    inherited: set[str] = set()
    rows_verified: set[str] = set()
    partial: set[str] = set()
    pointer_only: set[str] = set()
    for note_key, note in note_items:
        raw_inherited = note.get("inherited")
        if not isinstance(raw_inherited, list):
            continue
        reasons: set[str] = set()
        for item in raw_inherited:
            if not isinstance(item, dict):
                continue
            if "role" in item:
                role = item.get("role")
                if not isinstance(role, str) or role not in _INHERITED_ROLE_LABELS:
                    continue
            reason = item.get("reason_code")
            if not isinstance(reason, str) or reason not in _INHERITED_STATUS:
                continue
            inherited.add(note_key)
            reasons.add(reason)
        if "INHERITED_ROWS" in reasons:
            rows_verified.add(note_key)
        if "INHERITED_PARTIAL" in reasons:
            partial.add(note_key)
        if reasons and reasons == {"INHERITED_POINTER_ONLY"}:
            pointer_only.add(note_key)
    return {
        "inherited_requirements": len(inherited),
        "rows_verified_requirements": len(rows_verified),
        "partial_requirements": len(partial),
        "pointer_only_requirements": len(pointer_only),
    }


def _safe_coverage(raw: Any) -> dict:
    if not isinstance(raw, dict):
        return {}
    result = {key: _safe_int(raw.get(key, 0)) for key in _COVERAGE_COUNTER_KEYS}
    complete = raw.get("complete")
    result["complete"] = complete if isinstance(complete, bool) else True
    raw_codes = raw.get("gap_codes")
    codes: list[str] = []
    if isinstance(raw_codes, list):
        for code in raw_codes:
            safe = _safe_code(code)
            if safe not in codes:
                codes.append(safe)
    result["gap_codes"] = sorted(codes)
    return result


def _merge_coverage_safe(ledgers: list[dict]) -> dict:
    valid = [ledger for ledger in ledgers if isinstance(ledger, dict) and ledger]
    if not valid:
        return {}
    if len(valid) == 1:
        return _safe_coverage(valid[0])
    result = {key: 0 for key in _COVERAGE_COUNTER_KEYS}
    gap_codes: set[str] = set()
    all_complete = True
    for ledger in valid:
        safe = _safe_coverage(ledger)
        for key in _COVERAGE_COUNTER_KEYS:
            result[key] += safe.get(key, 0)
        if safe.get("complete") is not True:
            all_complete = False
        gap_codes.update(safe.get("gap_codes") or [])
    result["complete"] = all_complete
    result["gap_codes"] = sorted(gap_codes)
    return result


def _add_gap(
    gaps: list[dict],
    seen: set[tuple[str, str]],
    code: Any,
    role: Any = "normative",
) -> None:
    safe = _safe_code(code)
    if not safe or safe in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
        return
    role_value = _role(role)
    key = (safe, role_value)
    if key in seen:
        return
    seen.add(key)
    gaps.append({
        "code": safe,
        "role": role_value,
        "text": _gap_text(safe),
    })


def _add_provenance(
    provenance: list[dict],
    seen: set[str],
    code: Any,
    role: Any = "normative",
) -> None:
    safe = _safe_code(code)
    if safe == "UNKNOWN" or safe in seen:
        return
    seen.add(safe)
    provenance.append({
        "code": safe,
        "role": _role(role),
        "text": provenance_text(safe),
    })


def _provenance_detail_from_entries(provenance: list[dict]) -> str:
    lines = [
        f"- {item['code']}：{item['text']}"
        for item in provenance
        if isinstance(item, dict) and item.get("code")
    ]
    if not lines:
        return ""
    return PROVENANCE_SUMMARY_TITLE + "\n" + "\n".join(lines)


def _sorted_gaps(gaps: list[dict]) -> list[dict]:
    role_rank = {role: idx for idx, role in enumerate(_ROLE_ORDER)}
    return sorted(
        gaps,
        key=lambda gap: (
            _GAP_RANK.get(gap.get("code", ""), 95),
            role_rank.get(gap.get("role", ""), 99),
            gap.get("code", ""),
        ),
    )


def _coverage_codes(coverage: Any, req_key: str) -> set[str]:
    codes: set[str] = set()
    if not isinstance(coverage, dict):
        return codes
    candidate = None
    for container_key in ("by_req", "per_req", "results", "coverage"):
        container = coverage.get(container_key)
        if isinstance(container, dict) and req_key in container:
            candidate = container[req_key]
            break
    if candidate is None and isinstance(coverage.get(req_key), dict):
        candidate = coverage[req_key]
    if isinstance(candidate, dict):
        for code in candidate.get("gap_codes") or []:
            codes.add(_safe_code(code))
    return codes


def build_reference_notes(
    *,
    units: Any,
    resolution: Any = None,
    attachments: Any = None,
    coverage: Any = None,
    merged_notes: dict[str, dict] | None = None,
    main_snapshot: Any = None,
    bundle: Any = None,
) -> dict[str, dict]:
    """Build safe report notes keyed by original requirement ``req_key``.

    Only requirements with at least one reference-affected unit receive a note.
    ``resolution`` is accepted for interface compatibility; all report content
    comes from the already-filtered unit contexts.  ``main_snapshot`` optionally
    supplies the original upload name used for the main document's display
    name; ``bundle`` optionally supplies the parsed blocks used to expand each
    referenced row into concrete header/value content for the report sheet.
    """
    del resolution  # never read free resolution text here
    by_id, by_name, has_attachments = _permission_maps(attachments)
    merged_notes = merged_notes if isinstance(merged_notes, dict) else {}
    main_display_name = _snapshot_main_name(main_snapshot)

    grouped: dict[str, list[Any]] = {}
    for unit in units or []:
        req_key = _get(unit, "req_key", "")
        if not isinstance(req_key, str) or not req_key:
            continue
        grouped.setdefault(req_key, []).append(unit)

    notes: dict[str, dict] = {}
    for req_key, group in grouped.items():
        contexts: list[dict] = []
        effect = False
        hlr_id = ""
        hlr_content = ""
        for unit in group:
            has_effect = _get(unit, "has_effect", None)
            context = _get(unit, "reference_context", None)
            if not isinstance(context, dict):
                context = {}
            if has_effect is True or (has_effect is None and context):
                effect = True
            if not hlr_id:
                hlr_id = str(_get(unit, "hlr_id", "") or "")
            if not hlr_content:
                requirement = _get(unit, "requirement", None)
                content_value = _get(requirement, "content", "") if requirement is not None else ""
                if isinstance(content_value, str):
                    hlr_content = content_value
            if context:
                contexts.append(context)
        if not effect:
            continue

        constraints: list[dict] = []
        constraint_seen: set[tuple] = set()
        locators: list[str] = []
        locator_seen: set[str] = set()
        row_groups: dict[tuple, dict] = {}
        gaps: list[dict] = []
        gap_seen: set[tuple[str, str]] = set()
        provenance: list[dict] = []
        provenance_seen: set[str] = set()
        ledger_for_req = _coverage_codes(coverage, req_key)
        context_ledgers: list[dict] = []
        inherited_items: list[dict] = []
        inherited_declared = False

        for context in contexts:
            report = context.get("report") if isinstance(context.get("report"), dict) else {}
            if "inherited" in report:
                inherited_declared = True
                raw_inherited = report.get("inherited")
                if isinstance(raw_inherited, list):
                    for raw_item in raw_inherited:
                        inherited_item = _build_inherited_note_item(
                            raw_item,
                            by_id=by_id,
                            by_name=by_name,
                            has_attachments=has_attachments,
                            main_display_name=main_display_name,
                        )
                        if inherited_item is not None:
                            inherited_items.append(inherited_item)
            for role_name in ("normative", "auxiliary", "referential"):
                entries = report.get(role_name)
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    piece = _format_constraint_value(entry)
                    if not piece:
                        continue
                    source = entry.get("source")
                    allowed, display_name = _source_allowed(
                        source, by_id, by_name, has_attachments, main_display_name
                    )
                    if not allowed:
                        _add_gap(gaps, gap_seen, "REPORT_DISALLOWED", role_name)
                        continue
                    locator = _render_location(source or {}, display_name)
                    if locator and locator not in locator_seen:
                        locator_seen.add(locator)
                        locators.append(locator)
                    key = (role_name, piece, locator)
                    if key in constraint_seen:
                        continue
                    constraint_seen.add(key)
                    attribute = _clean(entry.get("attribute"))
                    raw_value = _clean(
                        entry.get("raw_value")
                        if entry.get("raw_value") is not None
                        else entry.get("value")
                    )
                    unit = _clean(entry.get("unit"))
                    constraints.append({
                        "role": role_name,
                        "attribute": attribute,
                        "raw_value": raw_value,
                        "unit": unit,
                        "text": piece,
                        "locator": locator,
                    })
                    _record_reference_row(
                        row_groups,
                        source,
                        locator,
                        attribute=attribute,
                        raw_value=raw_value,
                        unit=unit,
                    )

            # Extra explicit source locators (still permission-checked).
            sources = report.get("sources")
            if isinstance(sources, list):
                for source in sources:
                    if not isinstance(source, dict):
                        continue
                    allowed, display_name = _source_allowed(
                        source, by_id, by_name, has_attachments, main_display_name
                    )
                    if not allowed:
                        _add_gap(gaps, gap_seen, "REPORT_DISALLOWED", "normative")
                        continue
                    locator = _render_location(source, display_name)
                    if locator and locator not in locator_seen:
                        locator_seen.add(locator)
                        locators.append(locator)
                    _record_reference_row(row_groups, source, locator)

            # Explicit report gaps (already permission-filtered by units.py).
            raw_report_gaps = report.get("gaps")
            if isinstance(raw_report_gaps, list):
                for gap in raw_report_gaps:
                    if isinstance(gap, dict):
                        _add_gap(gaps, gap_seen, gap.get("code"), gap.get("role"))

            # Model gaps are safe reason codes; include permission / missing /
            # conflict reasons that affect verification.
            model = context.get("model") if isinstance(context.get("model"), dict) else {}
            raw_model_gaps = model.get("gaps")
            if isinstance(raw_model_gaps, list):
                for gap in raw_model_gaps:
                    if isinstance(gap, dict):
                        _add_gap(gaps, gap_seen, gap.get("code"), gap.get("role"))

            for code in context.get("gap_codes") or []:
                safe = _safe_code(code)
                role = "coverage" if safe in ledger_for_req else "normative"
                _add_gap(gaps, gap_seen, safe, role)

            for item in provenance_entries(context):
                _add_provenance(
                    provenance, provenance_seen, item.get("code"), item.get("role")
                )

            status = _clean(context.get("status")).lower()
            if status in {"missing", "partial"} and is_provenance_only_missing(context):
                pass
            elif status in {"ambiguous", "missing", "conflict", "unsupported"}:
                _add_gap(gaps, gap_seen, status.upper(), "normative")
            elif status == "partial":
                _add_gap(gaps, gap_seen, "PARTIAL", "normative")

            ctx_coverage = context.get("coverage")
            if isinstance(ctx_coverage, dict) and ctx_coverage:
                context_ledgers.append(ctx_coverage)
                for code in ctx_coverage.get("gap_codes") or []:
                    _add_gap(gaps, gap_seen, code, "coverage")

            if context.get("critical_unresolved") is True:
                if not any(
                    gap.get("code") == "UNRESOLVED" and gap.get("role") == "normative"
                    for gap in gaps
                ):
                    _add_gap(gaps, gap_seen, "UNRESOLVED", "normative")

        merged = merged_notes.get(req_key)
        merged = merged if isinstance(merged, dict) else {}
        for item in provenance_entries(merged):
            _add_provenance(
                provenance, provenance_seen, item.get("code"), item.get("role")
            )
        for raw_code in merged.get("provenance_codes") or []:
            _add_provenance(provenance, provenance_seen, raw_code, "normative")
        for raw_code in list(merged.get("reasons") or []) + list(merged.get("gap_codes") or []):
            safe = _safe_code(raw_code)
            role = "coverage" if safe in ledger_for_req else "normative"
            _add_gap(gaps, gap_seen, safe, role)
        if merged.get("critical_unresolved") is True and not any(
            gap.get("code") == "UNRESOLVED" for gap in gaps
        ):
            _add_gap(gaps, gap_seen, "UNRESOLVED", "normative")

        merged_ledger = None
        if isinstance(coverage, dict):
            candidate = coverage.get(req_key)
            if not isinstance(candidate, dict):
                for container_key in ("coverage", "by_req", "per_req", "results"):
                    container = coverage.get(container_key)
                    if isinstance(container, dict) and isinstance(container.get(req_key), dict):
                        candidate = container[req_key]
                        break
            if isinstance(candidate, dict):
                merged_ledger = candidate
        safe_coverage = _safe_coverage(merged_ledger) if merged_ledger else _merge_coverage_safe(context_ledgers)

        ordered_gaps = _sorted_gaps(gaps)
        gap_codes = sorted({gap["code"] for gap in ordered_gaps})
        reasons = [gap["code"] for gap in ordered_gaps]
        critical = any(
            isinstance(context, dict) and context.get("critical_unresolved") is True
            for context in contexts
        ) or merged.get("critical_unresolved") is True
        has_gap = bool(ordered_gaps) or safe_coverage.get("complete") is False
        redacted = any(gap["code"] == "REPORT_DISALLOWED" for gap in ordered_gaps)
        case_id = merged.get("case_id")
        case_id = case_id if isinstance(case_id, str) else ""
        status = merged.get("status")
        status = status if isinstance(status, str) and status else ""
        references = _build_reference_rows(bundle, row_groups)
        for inherited_item in inherited_items:
            entry = _inherited_reference_entry(inherited_item)
            if entry is not None:
                references.append(entry)
        gap_detail = _gap_detail_from_parts(merged, ordered_gaps, safe_coverage)
        provenance_detail = (
            _provenance_detail_from_parts(merged)
            or _provenance_detail_from_entries(provenance)
        )

        note = {
            "req_key": req_key,
            "case_id": case_id,
            "hlr_id": hlr_id,
            "hlr_content": hlr_content,
            "status": status,
            "critical_unresolved": bool(critical),
            "has_effect": True,
            "constraints": constraints,
            "source_locators": locators,
            "references": references,
            "gap_detail": gap_detail,
            "gaps": ordered_gaps,
            "gap_codes": gap_codes,
            "reasons": reasons,
            "coverage": safe_coverage,
            "has_gap": has_gap,
            "resolved": not has_gap,
            "redacted": redacted,
        }
        if provenance:
            note["provenance"] = provenance
            note["provenance_codes"] = [item["code"] for item in provenance]
            note["provenance_detail"] = provenance_detail
        if inherited_items:
            note["inherited"] = inherited_items
        elif inherited_declared:
            note["inherited"] = []
        notes[req_key] = note
    return notes


# ---------------------------------------------------------------------------
# Formatting / lookup / append helpers
# ---------------------------------------------------------------------------


def format_report_note(note: Any) -> str:
    """Render one safe report note deterministically; empty when nothing to say."""
    if not isinstance(note, dict) or not note:
        return ""
    parts: list[str] = [NOTE_TITLE]

    locators = note.get("source_locators")
    if isinstance(locators, list):
        for locator in locators:
            text = _clean(locator)
            if text:
                parts.append(f"- 引用来源：{text}")

    constraints = note.get("constraints")
    if isinstance(constraints, list):
        for item in constraints:
            if not isinstance(item, dict):
                continue
            role = _role(item.get("role"), "normative")
            label = _ROLE_TEXT.get(role, "引用信息")
            text = _clean(item.get("text"))
            if not text:
                text = _format_constraint_value(item)
            if not text:
                continue
            locator = _clean(item.get("locator"))
            if locator:
                parts.append(f"- {label}：{text}（来源：{locator}）")
            else:
                parts.append(f"- {label}：{text}")

    inherited = note.get("inherited")
    if isinstance(inherited, list):
        for inherited_item in inherited:
            for line in _inherited_display_lines(inherited_item):
                if line:
                    parts.append(f"- {line}")

    gaps = note.get("gaps")
    if isinstance(gaps, list):
        for gap in gaps:
            if not isinstance(gap, dict):
                continue
            code = _safe_code(gap.get("code"))
            if not code or code in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
                continue
            parts.append(f"- {_gap_text(code)}")

    provenance = note.get("provenance")
    if isinstance(provenance, list):
        for item in provenance:
            if not isinstance(item, dict):
                continue
            code = _safe_code(item.get("code"))
            if code == "UNKNOWN":
                continue
            parts.append(f"- 来源说明（{code}）：{provenance_text(code)}")

    coverage = note.get("coverage")
    if isinstance(coverage, dict) and coverage.get("complete") is False:
        expected = coverage.get("expected_rows")
        processed = coverage.get("processed_rows")
        parts.append(
            "- 来源行核对不完整"
            f"（预期 {expected if isinstance(expected, int) else '未知'} 行，"
            f"已处理 {processed if isinstance(processed, int) else '未知'} 行）"
        )

    if len(parts) == 1:
        # A note with only gap_codes (e.g. externally constructed) still needs
        # a concise safe reason list.
        codes = note.get("gap_codes")
        if isinstance(codes, list):
            for code in codes:
                safe = _safe_code(code)
                if safe and safe not in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
                    parts.append(f"- {_gap_text(safe)}")
    if len(parts) == 1:
        return ""
    return "\n".join(parts)


def _note_items(notes: Any) -> list[tuple[str, dict]]:
    if isinstance(notes, dict):
        return [
            (str(key), value)
            for key, value in notes.items()
            if isinstance(value, dict) and value
        ]
    if isinstance(notes, (list, tuple)):
        items: list[tuple[str, dict]] = []
        for index, value in enumerate(notes):
            if isinstance(value, dict) and value:
                key = str(
                    value.get("req_key")
                    or value.get("case_id")
                    or index
                )
                items.append((key, value))
        return items
    return []


def iter_reference_notes(notes: Any) -> list[tuple[str, dict]]:
    return _note_items(notes)


def lookup_reference_note(
    notes: Any,
    *,
    case_id: str = "",
    req_key: str = "",
    index: int | None = None,
    hlr_id: str = "",
) -> dict | None:
    """Find the note for a report row by explicit identifiers, then ordinal."""
    items = _note_items(notes)
    if not items:
        return None
    by_key = {key: value for key, value in items}
    if case_id:
        if isinstance(by_key.get(case_id), dict):
            return by_key[case_id]
        for _, note in items:
            if str(note.get("case_id") or "") == case_id:
                return note
    if req_key:
        if isinstance(by_key.get(req_key), dict):
            return by_key[req_key]
        for _, note in items:
            if str(note.get("req_key") or "") == req_key:
                return note
    if index is not None:
        ordinal_key = f"main:{index}"
        if isinstance(by_key.get(ordinal_key), dict):
            return by_key[ordinal_key]
        for _, note in items:
            if str(note.get("req_key") or "") == ordinal_key:
                return note
    if hlr_id:
        matches = [
            note for _, note in items
            if str(note.get("hlr_id") or "") == hlr_id
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def append_report_note(text: Any, note_or_text: Any) -> str:
    """Deterministically append a formatted note without rewriting narrative."""
    original = str(text if text is not None else "")
    if isinstance(note_or_text, dict):
        formatted = format_report_note(note_or_text)
    else:
        formatted = str(note_or_text or "")
    if not formatted:
        return original
    if formatted in original:
        return original
    base = original.rstrip()
    if not base:
        return formatted
    return base + "\n\n" + formatted


# ---------------------------------------------------------------------------
# Safe page/job summary
# ---------------------------------------------------------------------------


def _sanitize_reason_counts(raw: Any) -> dict[str, int]:
    result: dict[str, int] = {}
    if not isinstance(raw, dict):
        return result
    for key, value in raw.items():
        code = _safe_code(key)
        count = _safe_int(value)
        if code and count:
            result[code] = result.get(code, 0) + count
    return {key: result[key] for key in sorted(result)}


def build_safe_reference_summary(
    statistics: Any,
    notes: Any = None,
) -> dict:
    """Return the safe, content-free summary used by runner/page/API."""
    raw_summary = statistics.get("summary") if isinstance(statistics, dict) else None
    if isinstance(raw_summary, dict):
        summary = raw_summary
    elif isinstance(statistics, dict) and isinstance(statistics.get("enabled"), bool):
        summary = statistics
    else:
        summary = {}
    enabled = summary.get("enabled")
    note_items = _note_items(notes)
    if not isinstance(enabled, bool):
        enabled = bool(note_items)
    if not enabled:
        return {"enabled": False}

    affected = summary.get("affected_count")
    if not isinstance(affected, int) or isinstance(affected, bool):
        affected = len(note_items)
    resolved = summary.get("resolved_count")
    if not isinstance(resolved, int) or isinstance(resolved, bool):
        resolved = sum(1 for _, note in note_items if note.get("resolved") is True)
    gap_count = summary.get("gap_count")
    if not isinstance(gap_count, int) or isinstance(gap_count, bool):
        gap_count = sum(1 for _, note in note_items if note.get("has_gap") is True)
    critical = summary.get("critical_unresolved_count")
    if not isinstance(critical, int) or isinstance(critical, bool):
        critical = sum(
            1 for _, note in note_items
            if note.get("critical_unresolved") is True
        )

    raw_reason_counts = summary.get("gap_reason_counts")
    if isinstance(raw_reason_counts, dict):
        reason_counts = _sanitize_reason_counts(raw_reason_counts)
    else:
        derived: dict[str, int] = {}
        for _, note in note_items:
            for code in note.get("gap_codes") or []:
                safe = _safe_code(code)
                if safe and safe not in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
                    derived[safe] = derived.get(safe, 0) + 1
        reason_counts = _sanitize_reason_counts(derived)

    all_verified = summary.get("all_verified")
    if not isinstance(all_verified, bool):
        all_verified = gap_count == 0

    raw_inheritance = None
    if isinstance(statistics, dict):
        if isinstance(statistics.get("inheritance"), dict):
            raw_inheritance = statistics["inheritance"]
        elif isinstance(summary.get("inheritance"), dict):
            raw_inheritance = summary["inheritance"]
    inheritance_counts: dict[str, int] | None = None
    if isinstance(raw_inheritance, dict):
        candidate = {
            key: _safe_int(raw_inheritance.get(key, 0))
            for key in _INHERITANCE_COUNT_KEYS
        }
        if candidate["inherited_requirements"] > 0:
            inheritance_counts = candidate
    else:
        derived_counts = _derive_inheritance_counts_from_notes(note_items)
        if derived_counts["inherited_requirements"] > 0:
            inheritance_counts = derived_counts

    result = {
        "enabled": True,
        "affected_count": _safe_int(affected),
        "resolved_count": _safe_int(resolved),
        "gap_count": _safe_int(gap_count),
        "critical_unresolved_count": _safe_int(critical),
        "gap_reason_counts": reason_counts,
        "all_verified": all_verified,
    }
    if inheritance_counts is not None:
        result["inheritance"] = inheritance_counts
    provenance_count = sum(
        1 for _, note in note_items
        if provenance_entries(note) or note.get("provenance_codes")
    )
    if provenance_count:
        result["provenance_count"] = provenance_count
    return result

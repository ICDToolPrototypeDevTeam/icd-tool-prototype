# -*- coding: utf-8 -*-
"""Dedicated Excel worksheet for reference verification details.

Human-facing analysis cells keep the model/rule analysis only; reference
locations, the concrete referenced row content and unverified gaps are written
to a separate ``引用核对`` sheet when at least one requirement has a reference.
"""
from __future__ import annotations

from typing import Any

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.v4.reference_integration.gap_semantics import (
    PROVENANCE_SUMMARY_TITLE,
    provenance_text,
)
from app.v4.reference_integration.report_view import (
    _clean,
    _gap_text,
    _inherited_pointer_notice,
    _inherited_reference_entries,
    _safe_code,
    iter_reference_notes,
)

SHEET_TITLE = "引用核对"
SHEET_HEADERS = [
    "序号",
    "需求编号",
    "需求原文",
    "引用核对位置",
    "引用核对具体引用部分内容",
    "【未核实项 / 引用核对缺口】",
]
SHEET_WIDTHS = [7, 28, 46, 42, 64, 52]

_FONT_NAME = "微软雅黑"
_TITLE_FONT = Font(name=_FONT_NAME, size=10, bold=True, color="FFFFFFFF")
_TITLE_FILL = PatternFill("solid", fgColor="FF1F4E79")
_CELL_FONT = Font(name=_FONT_NAME, size=10, color="FF000000")
_ALT_FILL = PatternFill("solid", fgColor="FFF2F6FB")
_THIN = Side(style="thin", color="FFD9D9D9")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_LEFT_TOP = Alignment(horizontal="left", vertical="top", wrap_text=True)
_CENTER_TOP = Alignment(horizontal="center", vertical="top", wrap_text=True)


def _fallback_locations(note: dict) -> str:
    locators = note.get("source_locators")
    if not isinstance(locators, list):
        return ""
    return "\n".join(_clean(item) for item in locators if _clean(item))


def _fallback_content(note: dict) -> str:
    constraints = note.get("constraints")
    if not isinstance(constraints, list):
        return ""
    lines: list[str] = []
    for item in constraints:
        if not isinstance(item, dict):
            continue
        text = _clean(item.get("text"))
        if text and text not in lines:
            lines.append(text)
    return "\n".join(lines)


def _fallback_gap(note: dict) -> str:
    blocking = _fallback_blocking_gap(note)
    provenance = _fallback_provenance(note)
    return "\n\n".join(part for part in (blocking, provenance) if part)


def _fallback_provenance(note: dict) -> str:
    detail = note.get("provenance_detail")
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    lines: list[str] = []
    entries = note.get("provenance")
    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, dict):
                continue
            code = _safe_code(item.get("code"))
            if code == "UNKNOWN":
                continue
            line = f"- {code}：{provenance_text(code)}"
            if line not in lines:
                lines.append(line)
    if not lines:
        for raw_code in note.get("provenance_codes") or []:
            code = _safe_code(raw_code)
            if code == "UNKNOWN":
                continue
            line = f"- {code}：{provenance_text(code)}"
            if line not in lines:
                lines.append(line)
    if not lines:
        return ""
    return PROVENANCE_SUMMARY_TITLE + "\n" + "\n".join(lines)


def _fallback_blocking_gap(note: dict) -> str:
    detail = note.get("gap_detail")
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    lines: list[str] = []
    gaps = note.get("gaps")
    if isinstance(gaps, list):
        for gap in gaps:
            if not isinstance(gap, dict):
                continue
            code = _safe_code(gap.get("code"))
            if not code or code in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
                continue
            text = _clean(gap.get("text")) or _gap_text(code)
            if text and text not in lines:
                lines.append(text)
    coverage = note.get("coverage")
    if isinstance(coverage, dict) and coverage.get("complete") is False:
        expected = coverage.get("expected_rows")
        processed = coverage.get("processed_rows")
        lines.append(
            "来源行核对不完整"
            f"（预期 {expected if isinstance(expected, int) else '未知'} 行，"
            f"已处理 {processed if isinstance(processed, int) else '未知'} 行）"
        )
    raw_codes = note.get("gap_codes")
    if not lines and isinstance(raw_codes, list):
        for code in raw_codes:
            safe = _safe_code(code)
            if safe and safe not in {"RESOLVED", "CONFIRMED_DIFFERENCE"}:
                lines.append(_gap_text(safe))
    return "\n".join(f"- {line}" if line and not line.startswith("- ") else line for line in lines)


def _clean_multiline(value: Any) -> str:
    if not isinstance(value, str):
        return _clean(value)
    lines = [line.strip() for line in value.replace("\r\n", "\n").replace("\r", "\n").splitlines()]
    return "\n".join(line for line in lines if line)


def _combine_locations(references: list) -> str:
    locations: list[str] = []
    for item in references:
        loc = _clean_multiline(item.get("location")) if isinstance(item, dict) else ""
        if loc:
            locations.append(loc)
    if len(locations) <= 1:
        return locations[0] if locations else ""
    return locations[0]


def _combine_locations_numbered(references: list) -> str:
    chunks: list[str] = []
    for index, item in enumerate(references, start=1):
        loc = _clean_multiline(item.get("location")) if isinstance(item, dict) else ""
        if not loc:
            continue
        lines = loc.splitlines()
        first, rest = lines[0], lines[1:]
        if rest:
            chunks.append(
                "\n".join([f"{index}. {first}"] + [f"   {line}" for line in rest if line])
            )
        else:
            chunks.append(f"{index}. {first}")
    return "\n".join(chunks)


def _content_chunks(references: list) -> str:
    chunks: list[str] = []
    multi = len(references) > 1
    for index, item in enumerate(references, start=1):
        content = _clean_multiline(item.get("content")) if isinstance(item, dict) else ""
        if not content:
            continue
        lines = content.splitlines()
        if not lines:
            continue
        if multi:
            chunks.append(
                "\n".join([f"{index}. {lines[0]}"] + [f"   {line}" for line in lines[1:]])
            )
        else:
            chunks.append("\n".join(lines))
    return "\n".join(chunks)


def build_reference_sheet_rows(reference_notes: Any) -> list[list[str]]:
    rows: list[list[str]] = []
    for _, note in iter_reference_notes(reference_notes):
        raw_inherited = note.get("inherited")
        inherited_entries = _inherited_reference_entries(raw_inherited)
        references = note.get("references")
        if not isinstance(references, list) or not references:
            if inherited_entries:
                references = inherited_entries
            else:
                references = [{
                    "location": _fallback_locations(note),
                    "content": _fallback_content(note),
                }]
        location = (
            _combine_locations_numbered(references)
            if len(references) > 1
            else _combine_locations(references)
        )
        content = _content_chunks(references)
        if not location and not content and inherited_entries:
            location = (
                _combine_locations_numbered(inherited_entries)
                if len(inherited_entries) > 1
                else _combine_locations(inherited_entries)
            )
            content = _content_chunks(inherited_entries)
        if not location and not content:
            pointer_notice = _inherited_pointer_notice(raw_inherited)
            if pointer_notice:
                content = pointer_notice
        gap = _fallback_gap(note)
        if not location and not content and not gap:
            continue
        rows.append([
            str(len(rows) + 1),
            _clean(note.get("hlr_id")),
            _clean(note.get("hlr_content")),
            location,
            content,
            gap,
        ])
    return rows


def append_reference_sheet(wb: Any, reference_notes: Any) -> Any:
    """Add the ``引用核对`` sheet when there is at least one reference note."""
    rows = build_reference_sheet_rows(reference_notes)
    if not rows:
        return None
    ws = wb.create_sheet(SHEET_TITLE)
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(SHEET_HEADERS))}{len(rows) + 1}"
    for index, width in enumerate(SHEET_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    for column, header in enumerate(SHEET_HEADERS, start=1):
        cell = ws.cell(row=1, column=column, value=header)
        cell.font = _TITLE_FONT
        cell.fill = _TITLE_FILL
        cell.alignment = _CENTER_TOP
        cell.border = _BORDER
    ws.row_dimensions[1].height = 24
    for row_index, values in enumerate(rows, start=2):
        fill = _ALT_FILL if row_index % 2 == 0 else None
        for column, value in enumerate(values, start=1):
            cell = ws.cell(row=row_index, column=column, value=value)
            cell.font = _CELL_FONT
            cell.alignment = _CENTER_TOP if column == 1 else _LEFT_TOP
            cell.border = _BORDER
            if fill is not None:
                cell.fill = fill
        max_lines = max(
            (str(value).count("\n") + 1 for value in values if value), default=1
        )
        # Approximate row height with wrapped column widths.
        longest = max(
            (
                (len(line) / max(12, SHEET_WIDTHS[idx - 1]) + 1)
                for idx, value in enumerate(values, start=1)
                for line in str(value).splitlines()
            ),
            default=1,
        )
        lines = max(max_lines, int(longest) + 1)
        ws.row_dimensions[row_index].height = min(260.0, max(28.0, lines * 15.0 + 6))
    return ws

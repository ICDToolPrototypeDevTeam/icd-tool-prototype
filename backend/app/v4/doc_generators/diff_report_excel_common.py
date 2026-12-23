# -*- coding: utf-8 -*-
"""Shared helpers for the single-model / multi-model Excel diff reports.

The four diff reports (3 single-model + 1 consensus) all use the same six-sheet
layout and the same detail columns.  This module keeps the row model, the
red-bold analysis highlighter and the generic sheet writers in one place.

The detailed ICD cell is intentionally reused from
``analysis_report_excel_generator`` so all five Excel deliverables render EoICD
blocks and inconsistent attributes the same way.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.job_manager import raise_if_cancelled

from app.v4.doc_generators.analysis_report_excel_generator import (
    _RichBuilder,
    _estimated_lines,
    _hlr_terms,
    _icd_cell,
    _patterns_for_terms,
)
from app.v4.models import (
    AnalysisReportBlock,
    AnalysisReportData,
    AnalysisReportEntry,
    InconsistentAttribute,
)
from app.v4.reporting.analysis_report_builder import _block_from_profile

_FONT_NAME = "微软雅黑"
_BASE_SIZE = 10

_BLACK = "FF000000"
_WHITE = "FFFFFFFF"
_RED = "FFFF0000"
_GRAY = "FF666666"
_DARK_BLUE = "FF1F4E79"
_LIGHT_BLUE = "FFF2F6FB"
_HEADER_GRAY = "FFD9E2F3"
_BORDER_COLOR = "FFD9D9D9"

_TITLE_FONT = Font(name=_FONT_NAME, size=16, bold=True, color=_WHITE)
_META_FONT = Font(name=_FONT_NAME, size=9, color=_GRAY)
_HEADER_FONT = Font(name=_FONT_NAME, size=10, bold=True, color=_WHITE)
_CELL_FONT = Font(name=_FONT_NAME, size=_BASE_SIZE, color=_BLACK)
_SECTION_FONT = Font(name=_FONT_NAME, size=12, bold=True, color=_DARK_BLUE)
_LABEL_FONT = Font(name=_FONT_NAME, size=_BASE_SIZE, bold=True, color=_BLACK)
_NOTE_FONT = Font(name=_FONT_NAME, size=9, color=_GRAY, italic=True)
_POINT_FONT = Font(name=_FONT_NAME, size=_BASE_SIZE, bold=True, color=_RED)

_TITLE_FILL = PatternFill("solid", fgColor=_DARK_BLUE)
_HEADER_FILL = PatternFill("solid", fgColor=_DARK_BLUE)
_ALT_FILL = PatternFill("solid", fgColor=_LIGHT_BLUE)
_TABLE_HEADER_FILL = PatternFill("solid", fgColor=_HEADER_GRAY)

_THIN = Side(style="thin", color=_BORDER_COLOR)
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_LEFT_TOP = Alignment(horizontal="left", vertical="top", wrap_text=True)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_CENTER_TOP = Alignment(horizontal="center", vertical="top", wrap_text=True)

STATUS_LABELS = {
    "covered": "已覆盖",
    "inconsistent": "不一致",
    "needs_review": "待确认",
    "待确认": "待确认",
    "需确认": "待确认",
    "无匹配": "无匹配",
}
STATUS_COLORS = {
    "covered": "FF008000",
    "inconsistent": "FFCC3300",
    "needs_review": "FFCC5500",
    "待确认": "FFCC5500",
    "需确认": "FFCC5500",
    "无匹配": "FF9933CC",
}
STATUS_ORDER = ("inconsistent", "needs_review", "covered", "无匹配")

_PENDING_KEYWORDS = (
    "建议",
    "需确认",
    "待确认",
    "需要确认",
    "需人工",
    "需复核",
    "建议核对",
    "建议确认",
    "无法确定",
    "无法判断",
    "无法验证",
    "无法比对",
    "不能确定",
    "信息不足",
    "不明确",
    "存在歧义",
    "歧义",
    "needs review",
    "cannot determine",
    "unable to",
    "insufficient",
    "ambiguous",
    "recommend",
    "suggest",
)
_INCONSISTENT_KEYWORDS = (
    "不一致",
    "矛盾",
    "相反",
    "冲突",
    "不符",
    "违反",
    "未正确",
    "偏离",
    "错配",
    "张冠李戴",
    "inconsistent",
    "inconsistency",
    "contradiction",
    "contradicts",
    "conflict",
    "mismatch",
    "incorrect",
    "discrepancy",
    "differs",
    "does not match",
)
_NEGATION_MARKERS = (
    "不构成不一致",
    "不存在不一致",
    "并非不一致",
    "无不一致",
    "没有不一致",
    "不属于不一致",
    "未发现不一致",
    "不能说明不一致",
    "不视为不一致",
    "非不一致",
    "无实质性不一致",
    "no inconsistency",
    "not inconsistent",
    "without inconsistency",
    "not a contradiction",
    "no contradiction",
)
_CONCLUSION_PHRASES = (
    "均判 inconsistent",
    "均判定 inconsistent",
    "判定 inconsistent",
    "判 inconsistent",
    "最终取 needs_review",
    "均判 covered",
    "均判定 covered",
    "三方裁判语义完全一致",
    "三位裁判均判定",
    "三方结论语义完全一致",
    "三方裁判结论一致",
    "三位裁判结论一致",
    "三家结论一致",
)
_STRONG_POINT_MARKERS = (
    "矛盾",
    "冲突",
    "相反",
    "不符",
    "违反",
    "错配",
    "张冠李戴",
    "contradiction",
    "conflict",
    "contradicts",
    "mismatch",
    "differs",
    "does not match",
    "discrepancy",
)
_UPPERCASE_PHRASES = (
    "FULL CLOSE",
    "NOT FULL CLOSE",
    "FULL OPEN",
    "NOT FULL OPEN",
    "TRUE",
    "FALSE",
)

_QUOTED_RE = re.compile(r"[“\"「『]([^”\"」』\n]{2,60})[”\"」』]")
_IDENT_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)(?![A-Za-z0-9_])"
)
_BIT_RE = re.compile(
    r"(?i)(?:bit\s*\d+(?:\s*(?:~|～|-|到|至)\s*\d+)?"
    r"|第\s*\d+(?:\s*(?:~|～|-|到|至)\s*\d+)?\s*位"
    r"|offset\s*=\s*\d+)"
)
_NUM_UNIT_RE = re.compile(
    r"(?i)\d+(?:\.\d+)?\s*"
    r"(?:ms|毫秒|s|秒|bits?|位|kgs?|lbs?|磅|千克|公斤|rpm|%|℃|°\s*c|度|ma|v|a)"
)
_UNIT_RE = re.compile(
    r"(?i)(?<![A-Za-z])(?:kgs?|lbs?|磅|千克|公斤|rpm|degrees?\s*c|℃|°\s*c|%)"
)


def normalize_status(status: str) -> str:
    text = (status or "").strip()
    if text in ("needs_review", "待确认", "需确认"):
        return "needs_review"
    if text in ("covered", "inconsistent", "无匹配"):
        return text
    return text or "needs_review"


def status_label(status: str) -> str:
    return STATUS_LABELS.get(normalize_status(status), status or "—")


def status_color(status: str) -> str:
    return STATUS_COLORS.get(normalize_status(status), _BLACK)


def star_str(n: int) -> str:
    n = max(0, min(5, int(n or 0)))
    return "★" * n + "☆" * (5 - n)


def consensus_label(stars: int, agreement: str) -> str:
    if stars == 5:
        return "完全共识"
    if stars == 4:
        return "完全共识·字段异议"
    if stars == 3:
        return "多数共识"
    if stars == 2:
        return "多数共识·关键异议"
    if stars == 1:
        return {
            "split": "三方分歧",
            "single_source": "仅单源",
            "no_consensus": "全部失效",
        }.get(agreement, "降级")
    return "—"


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = (value or "").strip()
        if not text:
            continue
        marker = text.lower()
        if marker in seen:
            continue
        seen.add(marker)
        result.append(text)
    return result


def _split_sentences(text: str, *, split_long: bool = True) -> list[str]:
    """Split a Chinese/English analysis into sentences without changing text."""
    rough = re.split(r"(?<=[。；;！？!?])\s*|\n+", text or "")
    sentences: list[str] = []
    for part in rough:
        part = part.strip()
        if not part:
            continue
        if split_long and len(part) > 240:
            clauses = re.split(r"(?<=[，,；;])|——", part)
            sentences.extend(clause.strip() for clause in clauses if clause.strip())
        else:
            sentences.append(part)
    return sentences


def pending_reason_sentences(text: str) -> list[str]:
    sentences = _split_sentences(text)
    if not sentences:
        return []
    matched = [
        sentence
        for sentence in sentences
        if any(keyword.lower() in sentence.lower() for keyword in _PENDING_KEYWORDS)
    ]
    if matched:
        return matched[:2]
    return sentences[-2:]


def _literal_pattern(text: str) -> str:
    """Whitespace-tolerant literal regex; no 120-char truncation."""
    parts = [part for part in re.split(r"\s+", (text or "").strip()) if part]
    return r"\s*".join(re.escape(part) for part in parts)


def _has_negation(sentence: str) -> bool:
    lowered = sentence.lower()
    return any(marker.lower() in lowered for marker in _NEGATION_MARKERS)


def _is_conclusion_only(sentence: str) -> bool:
    """True for provider-conclusion clauses such as "均判 inconsistent"."""
    lowered = sentence.lower()
    if not any(phrase.lower() in lowered for phrase in _CONCLUSION_PHRASES):
        return False
    return not any(marker.lower() in lowered for marker in _STRONG_POINT_MARKERS)


def _trim_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Drop a leading "三方裁判一致..." preamble before the actual point.

    Only trims when the text before the strong marker actually contains a
    provider-conclusion phrase; otherwise the value-bearing part is kept.
    """
    segment = text[start:end]
    lowered = segment.lower()
    marker_pos: int | None = None
    for marker in _STRONG_POINT_MARKERS:
        pos = lowered.find(marker.lower())
        if pos >= 0 and (marker_pos is None or pos < marker_pos):
            marker_pos = pos
    if marker_pos is None:
        return start, end

    prefix = lowered[:marker_pos]
    conclusion_pos = -1
    for phrase in _CONCLUSION_PHRASES:
        pos = prefix.find(phrase.lower())
        if pos >= 0 and (conclusion_pos < 0 or pos < conclusion_pos):
            conclusion_pos = pos
    if conclusion_pos < 0:
        return start, end

    # "……实质矛盾——SWHLR ..." → keep the part after the em-dash.
    dash = segment.find("——", marker_pos)
    if 0 <= dash <= marker_pos + 16:
        new_start = start + dash + 2
        while new_start < end and text[new_start].isspace():
            new_start += 1
        if new_start < end:
            return new_start, end

    # "三位裁判均判 inconsistent，语义一致：SWHLR ..." → prefer the first colon
    # after the conclusion phrase; fall back to a comma/semicolon.  A colon is
    # less likely to cut inside a parenthetical such as "(offset=17, size=12)".
    for delimiter in ("：", ":"):
        cut = segment.find(delimiter, conclusion_pos, marker_pos)
        if cut >= 0:
            new_start = start + cut + 1
            while new_start < end and text[new_start].isspace():
                new_start += 1
            if new_start < start + marker_pos:
                return new_start, end
    for index in range(conclusion_pos, marker_pos):
        if segment[index] in "；;，,":
            new_start = start + index + 1
            while new_start < end and text[new_start].isspace():
                new_start += 1
            if new_start < start + marker_pos:
                return new_start, end
            break
    return start, end


def _merge_intervals(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((start, end) for start, end in spans if end > start)
    merged: list[tuple[int, int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _sentence_spans(text: str, sentences: Iterable[str]) -> list[tuple[int, int]]:
    """Locate whole sentences in the original analysis (whitespace-tolerant)."""
    spans: list[tuple[int, int]] = []
    for sentence in sentences:
        candidate = (sentence or "").strip()
        if not candidate:
            continue
        variants = [candidate, candidate.rstrip("。；;！？!?")]
        found = False
        for variant in variants:
            pattern = _literal_pattern(variant)
            if not pattern:
                continue
            for match in re.finditer(pattern, text, re.IGNORECASE):
                spans.append((match.start(), match.end()))
                found = True
            if found:
                break
    return _merge_intervals(spans)


def _detail_terms(text: str) -> list[str]:
    """Extract specific value-like terms from an inconsistent-point detail.

    Deliberately excludes generic attribute names (OneState/Label/Units/...):
    those occur throughout the analysis and caused false-positive highlighting.
    """
    terms: list[str] = []
    terms.extend(match.group(1) for match in _QUOTED_RE.finditer(text or ""))
    terms.extend(match.group(1) for match in _IDENT_RE.finditer(text or ""))
    terms.extend(match.group(0) for match in _BIT_RE.finditer(text or ""))
    terms.extend(match.group(0) for match in _NUM_UNIT_RE.finditer(text or ""))
    terms.extend(match.group(0) for match in _UNIT_RE.finditer(text or ""))
    upper = (text or "").upper()
    terms.extend(phrase for phrase in _UPPERCASE_PHRASES if phrase in upper)
    return _unique(terms)[:24]


def _rich_from_intervals(
    text: str,
    intervals: Iterable[tuple[int, int]],
):
    merged = _merge_intervals(intervals)
    if not merged:
        return text
    builder = _RichBuilder()
    last = 0
    for start, end in merged:
        if start > last:
            builder.add(text[last:start])
        builder.add(text[start:end], highlight=True)
        last = end
    if last < len(text):
        builder.add(text[last:])
    return builder.value()


def _point_intervals(text: str, phrases: Iterable[str]) -> list[tuple[int, int]]:
    """Select only the sentences/phrases that state an actual inconsistency."""
    # Clause-level sentences: long sentences are split at commas / semicolons /
    # em-dashes so the red span covers the contradiction clause, not the whole
    # preceding "三方裁判一致" preamble.
    sentences = _split_sentences(text, split_long=True)
    spans: list[tuple[int, int]] = []

    for phrase in phrases:
        phrase = (phrase or "").strip()
        if not phrase:
            continue

        # Exact long point: highlight that phrase only (not every term globally).
        if len(phrase) >= 8:
            pattern = _literal_pattern(phrase)
            matches = list(re.finditer(pattern, text, re.IGNORECASE)) if pattern else []
            if 0 < len(matches) <= 3:
                spans.extend((match.start(), match.end()) for match in matches)
                continue

        # Paraphrased point: pick the shortest window of 1-2 adjacent
        # sentences that contains both an inconsistency marker and the most
        # specific terms from the point.
        terms = _detail_terms(phrase)
        if not terms:
            continue
        best_window = ""
        best_key: tuple[int, int, int] | None = None
        for index, sentence in enumerate(sentences):
            lowered = sentence.lower()
            if not any(
                marker.lower() in lowered
                for marker in _INCONSISTENT_KEYWORDS
            ):
                continue
            if _has_negation(sentence):
                continue
            if _is_conclusion_only(sentence):
                continue
            for start in range(max(0, index - 1), index + 1):
                for end in range(index, min(len(sentences), index + 2)):
                    window = "".join(sentences[start:end + 1])
                    if _has_negation(window) or _is_conclusion_only(window):
                        continue
                    window_lower = window.lower()
                    score = sum(
                        1 for term in terms if term.lower() in window_lower
                    )
                    if score <= 0:
                        continue
                    # Shortest window first (less surrounding context), then
                    # the one covering more specific terms.
                    key = (end - start + 1, len(window), -score)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_window = window
        if best_window:
            spans.extend(_sentence_spans(text, [best_window]))

    if spans:
        return _merge_intervals(
            _trim_span(text, start, end) for start, end in spans
        )

    # Last resort: at most two sentences that contain a marker (prefer strong
    # point markers such as 矛盾/冲突/错配), excluding negated contexts such as
    # "不构成不一致".
    candidates: list[tuple[int, int, int, str]] = []
    for sentence in sentences:
        if _has_negation(sentence) or _is_conclusion_only(sentence):
            continue
        lowered = sentence.lower()
        marker_count = sum(
            1 for marker in _INCONSISTENT_KEYWORDS if marker.lower() in lowered
        )
        if marker_count == 0:
            continue
        strong_count = sum(
            1 for marker in _STRONG_POINT_MARKERS if marker.lower() in lowered
        )
        if not _detail_terms(sentence) and strong_count == 0:
            continue
        candidates.append(
            (strong_count, marker_count, len(sentence), sentence)
        )
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    fallback_spans = _sentence_spans(text, [item[3] for item in candidates[:2]])
    return _merge_intervals(
        _trim_span(text, start, end) for start, end in fallback_spans
    )


def render_analysis_cell(
    text: str,
    phrases: Iterable[str],
    status: str,
):
    """Return the unchanged analysis text with only actual points red-bold."""
    text = text or ""
    if not text:
        return ""
    normalized = normalize_status(status)
    if normalized == "needs_review":
        return _rich_from_intervals(
            text,
            _sentence_spans(text, pending_reason_sentences(text)),
        )
    if normalized == "inconsistent":
        return _rich_from_intervals(text, _point_intervals(text, phrases))
    return text


@dataclass
class ReportRow:
    case_id: str
    hlr_id: str
    hlr_content: str
    status: str
    analysis: str
    confidence: float = 0.0
    blocks: list[AnalysisReportBlock] = field(default_factory=list)
    inconsistent_attributes: list[InconsistentAttribute] = field(default_factory=list)
    highlight_phrases: list[str] = field(default_factory=list)
    matched_keys: list[str] = field(default_factory=list)
    consensus_label: str = "—"
    stars: int = 0
    agreement: str = ""

    # Filled by prepare_rows(); reused by the 汇总 and per-status sheets.
    hlr_display: object = None
    analysis_display: object = None
    icd_display: object = None


def blocks_from_profiles(raw_profiles: Iterable[dict]) -> list[AnalysisReportBlock]:
    return [
        _block_from_profile(raw)
        for raw in raw_profiles
        if isinstance(raw, dict)
    ]


def attributes_from_raw(raw_attributes: Iterable[dict]) -> list[InconsistentAttribute]:
    result: list[InconsistentAttribute] = []
    for raw in raw_attributes:
        if not isinstance(raw, dict):
            continue
        result.append(
            InconsistentAttribute(
                attribute=str(raw.get("attribute") or ""),
                detail=str(raw.get("detail") or ""),
                providers=[
                    str(provider)
                    for provider in (raw.get("providers") or [])
                    if provider is not None
                ],
                origin=str(raw.get("origin") or ""),
            )
        )
    return result


def build_analysis_data(
    *,
    system_name: str = "",
    hlr_file: str = "",
    publisher_file: str = "",
    subscriber_file: str = "",
) -> AnalysisReportData:
    return AnalysisReportData(
        system_name=system_name,
        hlr_file=hlr_file,
        publisher_file=publisher_file,
        subscriber_file=subscriber_file,
    )


def prepare_rows(rows: list[ReportRow], data: AnalysisReportData) -> None:
    """Build the rich ICD/analysis cell values once for all six sheets."""
    for index, row in enumerate(rows):
        if index % 200 == 0:
            raise_if_cancelled()
        row.analysis_display = render_analysis_cell(
            row.analysis,
            row.highlight_phrases,
            row.status,
        )
        entry = AnalysisReportEntry(
            case_id=row.case_id,
            hlr_id=row.hlr_id,
            hlr_content=row.hlr_content,
            blocks=row.blocks,
            inconsistent_attributes=row.inconsistent_attributes,
        )
        if normalize_status(row.status) == "inconsistent":
            # 与不一致问题清单一致：需求原文中也把不一致点标红加粗。
            row.hlr_display = _RichBuilder().add_highlighted(
                row.hlr_content,
                _patterns_for_terms(_hlr_terms(entry)),
            ).value()
        else:
            row.hlr_display = row.hlr_content

        if row.status == "无匹配" or normalize_status(row.status) == "无匹配":
            row.icd_display = "—"
            continue
        if row.blocks:
            row.icd_display = _icd_cell(
                entry,
                data,
                fallback_limit=2,
                compact_later_blocks=True,
            )
        elif row.matched_keys:
            row.icd_display = "匹配到的 EoICD 参数：\n" + "\n".join(row.matched_keys)
        else:
            row.icd_display = "现有匹配结果未包含可复述的 EoICD 定义。"


def _text_units(text: str) -> int:
    return sum(2 if ord(char) > 127 else 1 for char in text)


def _row_height(values: Iterable[tuple[object, int]]) -> float:
    lines = max(
        (
            max(
                1,
                sum(
                    max(1, math.ceil(_text_units(raw) / max(width, 8)))
                    for raw in str(value).split("\n")
                ),
            )
            for value, width in values
        ),
        default=1,
    )
    return min(409.0, max(26.0, lines * 12.0 + 6))


def write_cell(
    ws,
    row: int,
    column: int,
    value,
    *,
    font: Font = _CELL_FONT,
    fill: PatternFill | None = None,
    alignment: Alignment = _LEFT_TOP,
    border: Border = _BORDER,
) -> None:
    cell = ws.cell(row=row, column=column)
    cell.value = value
    cell.font = font
    cell.alignment = alignment
    cell.border = border
    if fill is not None:
        cell.fill = fill


def _write_header(ws, headers: list[str]) -> None:
    for column, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=column, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
    ws.row_dimensions[1].height = 30


DETAIL_HEADERS_SINGLE = [
    "序号",
    "需求编号",
    "需求原文",
    "判定",
    "ICD信息",
    "分析摘要",
    "置信度",
]
DETAIL_HEADERS_CONSENSUS = [
    "序号",
    "需求编号",
    "需求原文",
    "判定",
    "ICD信息",
    "不一致属性",
    "具体分析",
    "共识",
    "星级",
]
DETAIL_WIDTHS_SINGLE = (8, 26, 55, 12, 75, 85, 10)
DETAIL_WIDTHS_CONSENSUS = (8, 26, 55, 12, 75, 22, 85, 20, 12)


def write_detail_sheet(
    ws,
    rows: list[ReportRow],
    *,
    include_consensus: bool,
) -> None:
    headers = DETAIL_HEADERS_CONSENSUS if include_consensus else DETAIL_HEADERS_SINGLE
    widths = DETAIL_WIDTHS_CONSENSUS if include_consensus else DETAIL_WIDTHS_SINGLE
    _write_header(ws, headers)
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A2"

    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width

    if not rows:
        ws.merge_cells(
            start_row=2,
            start_column=1,
            end_row=2,
            end_column=len(headers),
        )
        cell = ws.cell(row=2, column=1, value="本表无记录。")
        cell.font = _NOTE_FONT
        cell.alignment = _LEFT_TOP
        ws.row_dimensions[2].height = 24
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"
        return

    for index, report_row in enumerate(rows, start=1):
        if index % 200 == 0:
            raise_if_cancelled()
        excel_row = index + 1
        fill = _ALT_FILL if index % 2 == 0 else None
        normalized = normalize_status(report_row.status)
        label = status_label(report_row.status)
        status_font = Font(
            name=_FONT_NAME,
            size=_BASE_SIZE,
            bold=True,
            color=status_color(report_row.status),
        )
        write_cell(ws, excel_row, 1, index, fill=fill, alignment=_CENTER_TOP)
        write_cell(ws, excel_row, 2, report_row.hlr_id, fill=fill)
        write_cell(
            ws,
            excel_row,
            3,
            report_row.hlr_display or report_row.hlr_content,
            fill=fill,
        )
        write_cell(
            ws,
            excel_row,
            4,
            label,
            font=status_font,
            fill=fill,
            alignment=_CENTER_TOP,
        )
        write_cell(ws, excel_row, 5, report_row.icd_display, fill=fill)
        if include_consensus:
            attr_text = " | ".join(
                (
                    f"{attr.attribute}（来源：引用技术内容：{attr.origin}）"
                    if attr.origin
                    else attr.attribute
                )
                for attr in report_row.inconsistent_attributes
                if attr.attribute
            ) or "—"
            write_cell(ws, excel_row, 6, attr_text, fill=fill)
            write_cell(ws, excel_row, 7, report_row.analysis_display, fill=fill)
            if normalized == "无匹配":
                write_cell(ws, excel_row, 8, "—", fill=fill, alignment=_CENTER_TOP)
                write_cell(ws, excel_row, 9, "—", fill=fill, alignment=_CENTER_TOP)
            else:
                write_cell(
                    ws,
                    excel_row,
                    8,
                    report_row.consensus_label or "—",
                    fill=fill,
                    alignment=_CENTER_TOP,
                )
                write_cell(
                    ws,
                    excel_row,
                    9,
                    star_str(report_row.stars) if report_row.stars else "—",
                    font=Font(name=_FONT_NAME, size=_BASE_SIZE, color="FFCC8800"),
                    fill=fill,
                    alignment=_CENTER_TOP,
                )
        else:
            write_cell(ws, excel_row, 6, report_row.analysis_display, fill=fill)
            confidence = (
                f"{report_row.confidence:.2f}"
                if report_row.confidence and report_row.confidence > 0
                else "—"
            )
            write_cell(
                ws,
                excel_row,
                7,
                confidence,
                fill=fill,
                alignment=_CENTER_TOP,
            )

        analysis_width = widths[6] if include_consensus else widths[5]
        ws.row_dimensions[excel_row].height = _row_height(
            (
                (report_row.hlr_id, widths[1]),
                (str(report_row.hlr_display or report_row.hlr_content), widths[2]),
                (str(report_row.icd_display), widths[4]),
                (str(report_row.analysis_display), analysis_width),
            )
        )

    last_row = len(rows) + 1
    last_col = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A1:{last_col}{last_row}"
    ws.print_title_rows = "1:1"
    ws.print_area = f"A1:{last_col}{last_row}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.3
    ws.page_margins.right = 0.3
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5


# ============================================================
# Summary-sheet helpers
# ============================================================


def write_summary_title(
    ws,
    *,
    title: str,
    meta_lines: Iterable[str],
    last_column: int = 6,
) -> int:
    last_col = get_column_letter(last_column)
    ws.merge_cells(f"A1:{last_col}1")
    cell = ws.cell(row=1, column=1, value=title)
    cell.font = _TITLE_FONT
    cell.fill = _TITLE_FILL
    cell.alignment = _CENTER
    ws.row_dimensions[1].height = 30

    row = 2
    for line in meta_lines:
        ws.merge_cells(f"A{row}:{last_col}{row}")
        meta = ws.cell(row=row, column=1, value=line)
        meta.font = _META_FONT
        meta.alignment = _LEFT_TOP
        ws.row_dimensions[row].height = 20
        row += 1
    return row + 1


def write_section(ws, row: int, text: str, last_column: int = 6) -> int:
    last_col = get_column_letter(last_column)
    ws.merge_cells(f"A{row}:{last_col}{row}")
    cell = ws.cell(row=row, column=1, value=text)
    cell.font = _SECTION_FONT
    cell.alignment = _LEFT_TOP
    ws.row_dimensions[row].height = 22
    return row + 1


def write_text_row(
    ws,
    row: int,
    text: str,
    *,
    last_column: int = 6,
    bold: bool = False,
    color: str = _BLACK,
) -> int:
    last_col = get_column_letter(last_column)
    ws.merge_cells(f"A{row}:{last_col}{row}")
    cell = ws.cell(row=row, column=1, value=text)
    cell.font = Font(
        name=_FONT_NAME,
        size=_BASE_SIZE,
        bold=bold,
        color=color,
    )
    cell.alignment = _LEFT_TOP
    ws.row_dimensions[row].height = min(
        120.0,
        max(20.0, _estimated_lines(text, 160) * 14.5 + 6),
    )
    return row + 1


def write_table(
    ws,
    row: int,
    headers: list[str],
    data: list[list[object]],
    *,
    widths: Optional[list[int]] = None,
) -> int:
    for column, header in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=column, value=header)
        cell.font = Font(name=_FONT_NAME, size=10, bold=True, color=_BLACK)
        cell.fill = _TABLE_HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
    ws.row_dimensions[row].height = 24
    row += 1

    for values in data:
        for column, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=column, value=value)
            cell.font = _CELL_FONT
            cell.alignment = _LEFT_TOP
            cell.border = _BORDER
            if widths is not None and column <= len(widths):
                ws.column_dimensions[get_column_letter(column)].width = widths[column - 1]
        ws.row_dimensions[row].height = _row_height(
            (
                (values[column - 1], widths[column - 1] if widths else 20)
                for column in range(1, min(len(values), len(widths or [])) + 1)
            )
        )
        row += 1
    return row + 1


def write_note(ws, row: int, text: str, last_column: int = 6) -> int:
    return write_text_row(
        ws,
        row,
        text,
        last_column=last_column,
        color=_GRAY,
    )

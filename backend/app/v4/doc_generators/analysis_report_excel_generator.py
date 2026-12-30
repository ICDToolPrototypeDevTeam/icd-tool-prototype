# -*- coding: utf-8 -*-
"""Excel generator: human-readable EoICD–SWHLR inconsistency report.

One row per HLR whose final consensus status is ``inconsistent``.  The table
has six columns — 需求编号 / 对应需求原文 / ICD信息 / 差异类型 / 不一致点 /
分析 — so a requirement owner can read one workbook and manually check the
mismatch without opening the wide multi-model judgment tables.

Inconsistent values are rendered as red bold rich-text runs.  The heuristic is
deterministic and driven by ``inconsistent_attributes``: the EoICD side is
highlighted by attribute name, while the requirement side highlights the
attribute-specific value tokens (bit ranges, units, periods, codes, signal
names, quoted phrases) that also appear in the judge's detail text.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.job_manager import raise_if_cancelled
from app.v4.models import (
    AnalysisReportBlock,
    AnalysisReportData,
    AnalysisReportEntry,
    InconsistentAttribute,
)
from app.v4.reference_integration.report_sheet import append_reference_sheet
from app.v4.reference_integration.report_view import strip_reference_sections

_FONT_NAME = "微软雅黑"
_BASE_SIZE = 10
_BLACK = "FF000000"
_RED = "FFFF0000"
_GRAY = "FF666666"
_WHITE = "FFFFFFFF"
_DARK_BLUE = "FF1F4E79"
_LIGHT_BLUE = "FFF2F6FB"
_BORDER_COLOR = "FFD9D9D9"

_TITLE_FONT = Font(name=_FONT_NAME, size=16, bold=True, color=_WHITE)
_META_FONT = Font(name=_FONT_NAME, size=9, color=_GRAY)
_HEADER_FONT = Font(name=_FONT_NAME, size=11, bold=True, color=_WHITE)
_CELL_FONT = Font(name=_FONT_NAME, size=_BASE_SIZE, color=_BLACK)
_DIFF_FONT = Font(name=_FONT_NAME, size=_BASE_SIZE, bold=True, color=_BLACK)
_NOTE_FONT = Font(name=_FONT_NAME, size=9, color=_GRAY, italic=True)

_TITLE_FILL = PatternFill("solid", fgColor=_DARK_BLUE)
_HEADER_FILL = PatternFill("solid", fgColor=_DARK_BLUE)
_ALT_FILL = PatternFill("solid", fgColor=_LIGHT_BLUE)

_THIN = Side(style="thin", color=_BORDER_COLOR)
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_LEFT_TOP = Alignment(horizontal="left", vertical="top", wrap_text=True)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_CENTER_TOP = Alignment(horizontal="center", vertical="top", wrap_text=True)

# 列宽（Excel 字符宽度）：
# A 需求编号 / B 原文 / C ICD信息 / D 差异类型 / E 不一致点 / F 分析
_COLUMN_WIDTHS = (24, 55, 75, 18, 60, 85)
_HEADER_ROW = 3
_FIRST_DATA_ROW = 4
_MAX_BLOCKS_PER_ENTRY = 2
_CANCEL_CHECK_ROWS = 20

_CN_TZ = timezone(timedelta(hours=8))

_ATTRIBUTE_ORDER = [
    "BitOffsetWithinDS",
    "BitOffsetWithinMsg",
    "ParameterSize",
    "DataFormatType",
    "FullScaleRngMin",
    "FullScaleRngMax",
    "FuncRngMin",
    "FuncRngMax",
    "LsbRes",
    "Units",
    "CodedSet",
    "OneState",
    "ZeroState",
    "Label",
    "SDIExpected",
    "SSM",
    "TransmissionIntervalMinimum",
]

_ATTRIBUTE_LABELS = {
    "units": "单位",
    "lsbres": "分辨率",
    "parametersize": "位宽",
    "bitoffset": "位偏移",
    "dataformattype": "数据类型",
    "transmissionintervalminimum": "发送周期",
    "label": "Label / 信号语义",
    "sdiexpected": "SDI 编码",
    "ssm": "SSM 编码",
    "onestate": "状态编码",
    "zerostate": "状态编码",
    "codedset": "编码集合",
    "direction": "传输方向",
    "signalname": "信号名称",
}

_BLOCK_ATTRS_BY_KEY = {
    "units": ("Units",),
    "lsbres": ("LsbRes", "Multiplier"),
    "parametersize": ("ParameterSize",),
    "bitoffset": ("BitOffsetWithinDS", "BitOffsetWithinMsg"),
    "dataformattype": ("DataFormatType",),
    "transmissionintervalminimum": ("TransmissionIntervalMinimum",),
    "label": ("Label",),
    "sdiexpected": ("SDIExpected", "CodedSet"),
    "ssm": ("SSM", "CodedSet"),
    "onestate": ("OneState",),
    "zerostate": ("ZeroState",),
    "codedset": ("CodedSet",),
}

_CODE_KEYS = {"onestate", "zerostate", "codedset", "sdiexpected", "ssm"}
_BIT_KEYS = {"bitoffset", "parametersize"}
_KNOWN_ATTRIBUTE_KEYS = (
    _CODE_KEYS
    | _BIT_KEYS
    | {
        "units",
        "lsbres",
        "dataformattype",
        "transmissionintervalminimum",
        "label",
        "signalname",
        "direction",
    }
)

# 报告正文中的通用词不作为红色强调，避免满屏红字。
_GENERIC_QUOTE_STOP = {
    "正常",
    "故障",
    "需求",
    "不一致",
    "一致",
    "发送",
    "接收",
    "是",
    "否",
    "有",
    "无",
}

_BIT_REF_RE = re.compile(
    r"第\s*\d+(?:\s*(?:到|至|~|～|-|—|－)\s*\d+)?\s*位"
    r"|第\s*\d+\s*[、,，和及]\s*\d+\s*位"
    r"|(?i:bit\s*\d+(?:\s*(?:~|～|-|到|至)\s*\d+)?)"
    r"|(?i:offset\s*=\s*\d+)"
)
_TIME_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:ms|毫秒|s|秒|min|分钟|hz|赫兹)", re.IGNORECASE
)
_UNIT_RE = re.compile(
    r"(?<![A-Za-z])(?:kgs|kg|lbs|lb|磅|千克|公斤|degrees?\s*[cC]|℃|°\s*[cC]|摄氏度|%|psi|ft|feet|knots?|kts?)"
    r"(?![A-Za-z])",
    re.IGNORECASE,
)
_DECLARED_UNIT_RE = re.compile(r"单位(?:为|是)\s*([^\s，。；;、）)\]]{1,12})")
_LABEL_RE = re.compile(r"Label\s*[A-Za-z]*\s*\d+", re.IGNORECASE)
_DATAFORMAT_RE = re.compile(
    r"(?<![A-Za-z])(?:BNR|BCD|DIS|DISC|ISO)(?![A-Za-z])", re.IGNORECASE
)
_QUOTED_RE = re.compile(r"[“\"「『]([^”\"」』\n]{1,60})[”\"」』]")
_QUOTED_CODE_RE = re.compile(r"[“\"「『]([01]{1,4})[”\"」』]")
_IDENT_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)(?![A-Za-z0-9_])"
)


# ============================================================
# Rich text helpers
# ============================================================


def _inline_font(
    *,
    highlight: bool = False,
    bold: bool = False,
    color: str = _BLACK,
    size: int = _BASE_SIZE,
    italic: bool = False,
) -> InlineFont:
    return InlineFont(
        rFont=_FONT_NAME,
        sz=size,
        b=True if highlight else bold,
        i=italic,
        color=_RED if highlight else color,
    )


class _RichBuilder:
    """Accumulate rich-text runs, inserting line breaks only between lines."""

    def __init__(self) -> None:
        self._runs: list[TextBlock] = []

    @property
    def has_content(self) -> bool:
        return bool(self._runs)

    def add(
        self,
        text: str,
        *,
        highlight: bool = False,
        bold: bool = False,
        color: str = _BLACK,
        size: int = _BASE_SIZE,
        italic: bool = False,
    ) -> "_RichBuilder":
        if not text:
            return self
        if not text.strip():
            # 纯空白 run 不单独成块：openpyxl 不会写 xml:space="preserve"，
            # Excel 会把它当成需要修复的字符串属性。
            if self._runs:
                self._runs[-1].text += text
            return self
        self._runs.append(
            TextBlock(
                _inline_font(
                    highlight=highlight,
                    bold=bold,
                    color=color,
                    size=size,
                    italic=italic,
                ),
                text,
            )
        )
        return self

    def add_highlighted(
        self,
        text: str,
        patterns: Iterable[str],
        *,
        bold: bool = False,
        color: str = _BLACK,
        size: int = _BASE_SIZE,
    ) -> "_RichBuilder":
        for chunk, hit in _split_by_patterns(text, list(patterns)):
            self.add(
                chunk,
                highlight=hit,
                bold=bold,
                color=color,
                size=size,
            )
        return self

    def newline(self, count: int = 1) -> "_RichBuilder":
        # 不要把纯换行写成独立 run：openpyxl 对纯空白 run 不会写
        # xml:space="preserve"，Excel 打开时会报「字符串属性」并触发修复。
        if self._runs:
            self._runs[-1].text += "\n" * count
        return self

    def value(self) -> CellRichText | str:
        if not self._runs:
            return ""
        return CellRichText(self._runs)


def _term_pattern(term: str) -> str:
    """Compile one human-readable term into a forgiving regex pattern."""
    term = term.strip()
    if not term:
        return ""
    if len(term) > 120:
        term = term[:120]

    bit = re.fullmatch(
        r"第\s*(\d+)\s*(?:(?:到|至|~|～|-|—|－|、|,|，|和|及)\s*(\d+))?\s*位",
        term,
    )
    if bit:
        first, second = bit.group(1), bit.group(2)
        connector = r"\s*(?:到|至|~|～|-|—|－|、|,|，|和|及)\s*"
        if second:
            return rf"第\s*{first}\s*{connector}{second}\s*位"
        return rf"第\s*{first}\s*位"

    number_unit = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*([A-Za-z%℃°]+|毫秒|秒|分钟|位|磅|千克|公斤|摄氏度|度|赫兹)",
        term,
    )
    if number_unit:
        return (
            rf"(?<!\d){re.escape(number_unit.group(1))}"
            rf"\s*{re.escape(number_unit.group(2))}"
        )

    if re.fullmatch(r"offset\s*=\s*\d+", term, re.IGNORECASE):
        return r"offset\s*=\s*\d+"

    if re.fullmatch(r"Label\s*\d+", term, re.IGNORECASE):
        number = re.search(r"\d+", term)
        return rf"(?<![A-Za-z])Label\s*{number.group(0)}(?![0-9])"

    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-/.]*", term):
        return rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])"

    parts = [part for part in re.split(r"\s+", term) if part]
    return r"\s*".join(re.escape(part) for part in parts)


def _find_intervals(
    text: str, patterns: Iterable[str], *, limit: int = 400
) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pattern in patterns:
        if not pattern:
            continue
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error:
            continue
        for match in regex.finditer(text):
            if match.end() > match.start():
                spans.append((match.start(), match.end()))
            if len(spans) >= limit:
                break
        if len(spans) >= limit:
            break
    if not spans:
        return []
    spans.sort()
    merged: list[tuple[int, int]] = [spans[0]]
    for start, end in spans[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            if end > last_end:
                merged[-1] = (last_start, end)
        else:
            merged.append((start, end))
    return merged


def _split_by_patterns(
    text: str, patterns: Iterable[str]
) -> list[tuple[str, bool]]:
    if not text:
        return []
    intervals = _find_intervals(text, patterns)
    if not intervals:
        return [(text, False)]
    chunks: list[tuple[str, bool]] = []
    last = 0
    for start, end in intervals:
        if start > last:
            chunks.append((text[last:start], False))
        chunks.append((text[start:end], True))
        last = end
    if last < len(text):
        chunks.append((text[last:], False))
    return [(chunk, hit) for chunk, hit in chunks if chunk]


def _patterns_for_terms(terms: Iterable[str]) -> list[str]:
    return [pattern for term in terms if (pattern := _term_pattern(term))]


# ============================================================
# Attribute / value extraction
# ============================================================


def _canonical_attribute(name: str) -> str:
    key = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    return {
        "period": "transmissionintervalminimum",
        "transmissionintervalminimum": "transmissionintervalminimum",
        "bitoffset": "bitoffset",
        "bitoffsetwithinds": "bitoffset",
        "bitoffsetwithinmsg": "bitoffset",
        "multiplier": "lsbres",
        "signal": "signalname",
    }.get(key, key)


def _attribute_label(name: str) -> str:
    key = _canonical_attribute(name)
    return _ATTRIBUTE_LABELS.get(key, name or key)


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text:
            continue
        marker = text.lower()
        if marker in seen:
            continue
        seen.add(marker)
        result.append(text)
    return result


def _detail_text(entry: AnalysisReportEntry) -> str:
    return " ".join(
        attr.detail.strip()
        for attr in entry.inconsistent_attributes
        if attr.detail and attr.detail.strip()
    )


def _label_is_semantic(entry: AnalysisReportEntry) -> bool:
    for attr in entry.inconsistent_attributes:
        if _canonical_attribute(attr.attribute) != "label":
            continue
        detail = attr.detail or ""
        if any(word in detail for word in ("语义", "错配", "内容", "信号名", "张冠李戴")):
            return True
    return False


def _bit_refs(text: str) -> list[str]:
    return [match.group(0) for match in _BIT_REF_RE.finditer(text or "")]


def _bit_ref_numbers(text: str) -> set[tuple[int, Optional[int]]]:
    pairs: set[tuple[int, Optional[int]]] = set()
    for term in _bit_refs(text):
        numbers = [int(value) for value in re.findall(r"\d+", term)]
        if not numbers:
            continue
        pairs.add((numbers[0], numbers[1] if len(numbers) > 1 else None))
    return pairs


def _select_bit_refs(hlr: str, detail: str) -> list[str]:
    """Prefer bit ranges the judge's detail actually cites."""
    all_refs = _bit_refs(hlr)
    if not all_refs:
        return []
    cited = _bit_ref_numbers(detail)
    if not cited:
        return all_refs
    selected: list[str] = []
    for term in all_refs:
        numbers = [int(value) for value in re.findall(r"\d+", term)]
        if not numbers:
            continue
        pair = (numbers[0], numbers[1] if len(numbers) > 1 else None)
        if pair in cited:
            selected.append(term)
    return selected or all_refs


def _normalize_unit(value: str) -> str:
    text = re.sub(r"\s+", "", (value or "").strip().lower())
    return {
        "kgs": "kg",
        "千克": "kg",
        "公斤": "kg",
        "lbs": "lb",
        "pound": "lb",
        "pounds": "lb",
        "磅": "lb",
        "degreesc": "°c",
        "degreec": "°c",
        "℃": "°c",
        "°c": "°c",
        "摄氏度": "°c",
        "degc": "°c",
    }.get(text, text)


def _units_in(text: str) -> list[str]:
    terms = [match.group(0) for match in _UNIT_RE.finditer(text or "")]
    terms += [match.group(1) for match in _DECLARED_UNIT_RE.finditer(text or "")]
    return _unique(terms)


def _icd_units(entry: AnalysisReportEntry) -> set[str]:
    units: set[str] = set()
    for block in entry.blocks:
        value = block.attributes.get("Units")
        if value:
            units.add(_normalize_unit(value))
    return units


def _hlr_unit_terms(entry: AnalysisReportEntry) -> list[str]:
    hlr = entry.hlr_content or ""
    icd_units = _icd_units(entry)
    terms = []
    for term in _units_in(hlr):
        normalized = _normalize_unit(term)
        if normalized and normalized not in icd_units:
            terms.append(term)
    return terms


def _time_to_ms(value: str) -> Optional[float]:
    match = re.fullmatch(
        r"\s*(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒|min|分钟|hz|赫兹)?\s*",
        value or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    number = float(match.group(1))
    unit = (match.group(2) or "ms").lower()
    if unit in ("s", "秒"):
        return number * 1000
    if unit in ("min", "分钟"):
        return number * 60000
    if unit in ("hz", "赫兹"):
        return None
    return number


def _icd_times(entry: AnalysisReportEntry) -> set[float]:
    times: set[float] = set()
    for block in entry.blocks:
        for name in ("TransmissionIntervalMinimum", "Period"):
            value = block.attributes.get(name)
            if not value:
                continue
            ms = _time_to_ms(value)
            if ms is not None:
                times.add(ms)
    return times


def _hlr_time_terms(entry: AnalysisReportEntry) -> list[str]:
    hlr = entry.hlr_content or ""
    icd_times = _icd_times(entry)
    terms = []
    for term in _unique(match.group(0) for match in _TIME_RE.finditer(hlr)):
        ms = _time_to_ms(term)
        if ms is None or ms not in icd_times:
            terms.append(term)
    return terms


def _icd_label_numbers(entry: AnalysisReportEntry) -> set[str]:
    numbers: set[str] = set()
    for block in entry.blocks:
        for value in (
            block.attributes.get("Label"),
            block.label,
            block.block_key,
        ):
            if not value:
                continue
            numbers.update(re.findall(r"\d+", str(value)))
    return numbers


def _hlr_label_terms(entry: AnalysisReportEntry) -> list[str]:
    hlr = entry.hlr_content or ""
    icd_labels = _icd_label_numbers(entry)
    terms = []
    for match in _LABEL_RE.finditer(hlr):
        number = re.search(r"\d+", match.group(0))
        if number and number.group(0) not in icd_labels:
            terms.append(match.group(0))
    return _unique(terms)


def _icd_dataformats(entry: AnalysisReportEntry) -> set[str]:
    formats: set[str] = set()
    for block in entry.blocks:
        value = block.attributes.get("DataFormatType")
        if value:
            formats.add(str(value).strip().upper())
    return formats


def _hlr_dataformat_terms(entry: AnalysisReportEntry) -> list[str]:
    hlr = entry.hlr_content or ""
    icd_formats = _icd_dataformats(entry)
    terms = []
    for match in _DATAFORMAT_RE.finditer(hlr):
        if match.group(0).strip().upper() not in icd_formats:
            terms.append(match.group(0))
    return _unique(terms)


def _quoted_tokens(text: str) -> list[tuple[str, str]]:
    return [
        (match.group(0), match.group(1))
        for match in _QUOTED_RE.finditer(text or "")
    ]


def _quoted_phrases_in(text: str, source: str) -> list[str]:
    return [
        inner
        for _full, inner in _quoted_tokens(text)
        if len(inner) >= 2 and inner in (source or "") and inner not in _GENERIC_QUOTE_STOP
    ]


def _quoted_code_tokens(text: str) -> list[str]:
    return _unique(match.group(0) for match in _QUOTED_CODE_RE.finditer(text or ""))


def _identifiers(text: str) -> list[str]:
    return _unique(match.group(1) for match in _IDENT_RE.finditer(text or ""))


def _attribute_terms(
    entry: AnalysisReportEntry, attr: InconsistentAttribute
) -> list[str]:
    """Requirement-side terms that belong to one inconsistent attribute."""
    key = _canonical_attribute(attr.attribute)
    hlr = entry.hlr_content or ""
    detail = attr.detail or ""
    terms: list[str] = []

    if key in _BIT_KEYS:
        terms.extend(_select_bit_refs(hlr, detail))
    if key == "units":
        terms.extend(_hlr_unit_terms(entry))
    if key == "transmissionintervalminimum":
        terms.extend(_hlr_time_terms(entry))
    if key == "label":
        if _label_is_semantic(entry):
            terms.extend(_quoted_phrases_in(detail, hlr))
        else:
            terms.extend(_hlr_label_terms(entry))
    if key == "dataformattype":
        terms.extend(_hlr_dataformat_terms(entry))
    if key in _CODE_KEYS:
        terms.extend(_select_bit_refs(hlr, detail))
        terms.extend(_quoted_code_tokens(hlr))
    if key == "signalname":
        identifiers = [value for value in _identifiers(hlr) if value in detail]
        terms.extend(identifiers or _identifiers(hlr))
    if key not in _KNOWN_ATTRIBUTE_KEYS:
        # Unknown/new attribute names (e.g. BitOrder): fall back to the bit
        # ranges, time values and units cited by the detail and present in HLR.
        terms.extend(_select_bit_refs(hlr, detail))
        lowered = hlr.lower()
        terms.extend(
            match.group(0)
            for match in _TIME_RE.finditer(detail)
            if match.group(0).lower() in lowered
        )
        terms.extend(
            value for value in _units_in(detail) if value.lower() in lowered
        )

    terms.extend(_quoted_phrases_in(detail, hlr))
    terms.extend(value for value in _identifiers(hlr) if value in detail)
    return _unique(terms)


def _hlr_terms(entry: AnalysisReportEntry) -> list[str]:
    terms: list[str] = []
    for attr in entry.inconsistent_attributes:
        terms.extend(_attribute_terms(entry, attr))
    return _unique(terms)


def _icd_values(entry: AnalysisReportEntry, key: str) -> list[str]:
    values: list[str] = []
    semantic_label = key == "label" and _label_is_semantic(entry)
    for block in _blocks_for_display(entry)[0]:
        if key == "signalname" or semantic_label:
            value = block.signal_family or block.block_key
            if value:
                values.append(value)
            continue
        if key == "direction":
            if block.direction:
                values.append(block.direction)
            continue
        if key == "label" and block.label:
            values.append(f"Label={block.label}")
        for name in _BLOCK_ATTRS_BY_KEY.get(key, ()):
            value = block.attributes.get(name)
            if value not in (None, ""):
                values.append(f"{name}={value}")
    return _unique(values)[:4]


def _analysis_patterns(entry: AnalysisReportEntry) -> list[str]:
    """Term patterns used in the explanation column (values, not field names)."""
    terms: list[str] = []
    code_keys: set[str] = set()
    for attr in entry.inconsistent_attributes:
        key = _canonical_attribute(attr.attribute)
        if key in _CODE_KEYS:
            code_keys.add(key)
        terms.extend(_attribute_terms(entry, attr))
        for value in _icd_values(entry, key):
            terms.append(value)
            if "=" in value:
                terms.append(value.split("=", 1)[1].strip())
        terms.extend(
            inner
            for _full, inner in _quoted_tokens(attr.detail or "")
            if len(inner) >= 2 and inner not in _GENERIC_QUOTE_STOP
        )
        terms.extend(_identifiers(attr.detail or ""))
        terms.extend(match.group(0) for match in _TIME_RE.finditer(attr.detail or ""))
        terms.extend(_bit_refs(attr.detail or ""))
        if key in _CODE_KEYS:
            terms.extend(_quoted_code_tokens(attr.detail or ""))

    for block in entry.blocks:
        terms.extend([block.block_key, block.signal_family])

    patterns = _patterns_for_terms(_unique(terms))
    patterns.append(r"offset\s*=\s*\d+")
    if code_keys:
        patterns.append(r"(?<!\d)(?:00|01|10|11)(?!\d)")
    return patterns


def _display_terms(
    terms: Iterable[str], *, limit: int = 3, empty: str = "—"
) -> str:
    values = _unique(terms)
    if not values:
        return empty
    shown = values[:limit]
    text = "、".join(shown)
    if len(values) > limit:
        text += " 等"
    return text


# ============================================================
# EoICD block rendering
# ============================================================


def _source_display(data: AnalysisReportData, source: str) -> str:
    lowered = source.strip().lower()
    if lowered.startswith("publisher") and data.publisher_file:
        return data.publisher_file
    if lowered.startswith("subscriber") and data.subscriber_file:
        return data.subscriber_file
    return source


def _ordered_attributes(block: AnalysisReportBlock) -> list[tuple[str, str]]:
    indexed = {name: index for index, name in enumerate(_ATTRIBUTE_ORDER)}
    return sorted(
        block.attributes.items(),
        key=lambda item: (indexed.get(item[0], len(_ATTRIBUTE_ORDER)), item[0]),
    )


def _blocks_for_display(
    entry: AnalysisReportEntry,
    fallback_limit: int = 1,
) -> tuple[list[AnalysisReportBlock], int]:
    detail_text = _detail_text(entry)
    mentioned = [
        block
        for block in entry.blocks
        if (block.block_key and block.block_key in detail_text)
        or (block.signal_family and block.signal_family in detail_text)
    ]
    if not mentioned:
        # 宽匹配下可能命中几十个块；判定依据没有点名任何块时，只给少量
        # 代表块，避免 ICD 信息列被无关块撑满。
        if not entry.blocks:
            return [], 0
        limit = max(1, fallback_limit)
        return entry.blocks[:limit], len(entry.blocks) - limit
    mentioned_keys = {block.block_key for block in mentioned}
    ordered = mentioned + [
        block for block in entry.blocks if block.block_key not in mentioned_keys
    ]
    return ordered[:_MAX_BLOCKS_PER_ENTRY], max(
        0, len(ordered) - _MAX_BLOCKS_PER_ENTRY
    )


def _highlight_attributes(entry: AnalysisReportEntry) -> set[str]:
    keys = {_canonical_attribute(attr.attribute) for attr in entry.inconsistent_attributes}
    semantic_label = "label" in keys and _label_is_semantic(entry)
    names: set[str] = set()
    for key in keys:
        if semantic_label and key == "label":
            continue
        names.update(_BLOCK_ATTRS_BY_KEY.get(key, ()))
    return names


def _identity_parts(
    block: AnalysisReportBlock,
    data: AnalysisReportData,
    entry: AnalysisReportEntry,
) -> list[tuple[str, bool]]:
    detail_text = _detail_text(entry)
    keys = {_canonical_attribute(attr.attribute) for attr in entry.inconsistent_attributes}
    semantic_label = "label" in keys and _label_is_semantic(entry)
    highlight_block = bool(
        block.block_key
        and (block.block_key in detail_text or semantic_label or "signalname" in keys)
    )
    highlight_family = bool(
        block.signal_family
        and (block.signal_family in detail_text or semantic_label or "signalname" in keys)
    )
    highlight_direction = "direction" in keys

    parts: list[tuple[str, bool]] = []
    if block.sources:
        parts.append(("、".join(_source_display(data, source) for source in block.sources), False))
    if block.bus_types:
        parts.append((" / ".join(block.bus_types), False))
    if block.words:
        parts.append(("A429 字 " + "、".join(block.words), False))
    if block.direction:
        parts.append((f"方向 {block.direction}", highlight_direction))
    if block.signal_family:
        parts.append((f"信号 {block.signal_family}", highlight_family))
    if block.block_key:
        parts.append((f"参数 {block.block_key}", highlight_block))
    return parts


def _sub_signal_text(block: AnalysisReportBlock) -> str:
    rows: list[str] = []
    for item in block.sub_signals[:12]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("dp_name") or "").strip() or "（未命名字信号）"
        fields: list[str] = []
        for key in ("bit_offset", "size", "dtype"):
            value = item.get(key)
            if value not in (None, ""):
                fields.append(f"{key}={value}")
        for key in ("coded_set", "one_state", "zero_state"):
            value = item.get(key)
            if value not in (None, ""):
                fields.append(f"{key}={value}")
        rows.append(f"{name}（{'，'.join(fields)}）" if fields else name)
    if not rows:
        return ""
    suffix = f" 等 {len(block.sub_signals)} 个子信号" if len(block.sub_signals) > 12 else ""
    return "子信号：" + "；".join(rows) + suffix


def _icd_cell(
    entry: AnalysisReportEntry,
    data: AnalysisReportData,
    *,
    fallback_limit: int = 1,
    compact_later_blocks: bool = True,
) -> CellRichText | str:
    builder = _RichBuilder()
    blocks, omitted = _blocks_for_display(entry, fallback_limit)
    if not blocks:
        builder.add("现有匹配结果未包含可复述的 EoICD 定义。", color=_GRAY)
        return builder.value()

    highlight_attrs = _highlight_attributes(entry)
    patterns = _analysis_patterns(entry)
    multiple_blocks = len(blocks) > 1
    for index, block in enumerate(blocks):
        if index:
            builder.newline(2)
        if multiple_blocks:
            builder.add(f"【EoICD 块 {index + 1}】", bold=True)
            builder.newline()
        parts = _identity_parts(block, data, entry)
        if parts:
            for part_index, (text, hit) in enumerate(parts):
                if part_index:
                    builder.add(" → ")
                builder.add(text, highlight=hit, bold=True)
            builder.newline(2)
        attributes = _ordered_attributes(block)
        # 不一致属性置顶：行高有限时也能先看到要红色标出的那几行。
        attributes.sort(key=lambda item: 0 if item[0] in highlight_attrs else 1)
        if index > 0 and compact_later_blocks:
            # 后续块只列判定不一致的属性，避免多个块的完整属性表把行撑爆。
            attributes = [
                (name, value)
                for name, value in attributes
                if name in highlight_attrs
            ]
        builder.add("关键属性：" if index == 0 else "不一致属性：", bold=True)
        builder.newline()
        if attributes:
            for attr_index, (name, value) in enumerate(attributes):
                if attr_index:
                    builder.newline()
                builder.add("· ")
                builder.add(
                    f"{name} = {value}",
                    highlight=name in highlight_attrs,
                )
        else:
            builder.add(
                "（未提供关键属性）"
                if index == 0
                else "（该块未包含判定不一致的关键属性）",
                color=_GRAY,
            )

        sub_signal_text = _sub_signal_text(block) if index == 0 else ""
        if sub_signal_text:
            builder.newline(2)
            builder.add_highlighted(sub_signal_text, patterns)

    if omitted:
        builder.newline(2)
        builder.add(f"（其余 {omitted} 个 EoICD 块略）", color=_GRAY)
    return builder.value()


# ============================================================
# Explanation cells: 差异类型 / 不一致点 / 分析
# ============================================================


def _difference_type_cell(entry: AnalysisReportEntry) -> str:
    return (entry.difference_type or "").strip() or "—"


def _inconsistency_points_cell(entry: AnalysisReportEntry) -> CellRichText | str:
    builder = _RichBuilder()
    if not entry.inconsistent_attributes:
        builder.add(
            "现有分析未提取到具体的属性差异，建议人工复核。",
            color=_GRAY,
        )
        return builder.value()

    detail_patterns = _analysis_patterns(entry)
    for index, attr in enumerate(entry.inconsistent_attributes):
        if index:
            builder.newline(2)
        key = _canonical_attribute(attr.attribute)
        label = _attribute_label(attr.attribute)
        hlr_terms = _attribute_terms(entry, attr)
        icd_values = _icd_values(entry, key)
        builder.add(f"· {label}：", bold=True)
        builder.newline()
        builder.add("需求侧「")
        builder.add_highlighted(
            _display_terms(hlr_terms),
            _patterns_for_terms(hlr_terms),
        )
        builder.add("」  ↔  EoICD 侧「")
        builder.add_highlighted(
            _display_terms(icd_values, empty="—（见依据）"),
            _patterns_for_terms(icd_values),
        )
        builder.add("」")
        if attr.detail:
            builder.newline()
            builder.add("依据：", color=_GRAY)
            builder.add_highlighted(attr.detail, detail_patterns)
        if attr.origin:
            builder.newline()
            builder.add("来源：", color=_GRAY)
            builder.add(f"引用技术内容（{attr.origin}）", color=_GRAY)
    return builder.value()


def _analysis_text_cell(entry: AnalysisReportEntry) -> CellRichText | str:
    builder = _RichBuilder()
    analysis = (entry.analysis or "").strip()
    if not analysis:
        builder.add(
            "现有分析未提供可复述的差异说明，建议人工复核。",
            color=_GRAY,
        )
        return builder.value()

    detail_patterns = _analysis_patterns(entry)
    first_paragraph = True
    for paragraph in analysis.split("\n\n"):
        text = paragraph.strip()
        if not text:
            continue
        if not first_paragraph:
            builder.newline(2)
        builder.add_highlighted(text, detail_patterns)
        first_paragraph = False
    return builder.value()


# ============================================================
# Workbook layout
# ============================================================


def _report_date(generated_at: str) -> str:
    try:
        normalized = generated_at.replace("Z", "+00:00")
        value = datetime.fromisoformat(normalized)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(_CN_TZ).strftime("%Y 年 %m 月 %d 日")
    except Exception:  # noqa: BLE001 — 时间格式异常时退化为日期切片
        return generated_at[:10] if generated_at else "—"


def _text_units(text: str) -> int:
    return sum(2 if ord(char) > 127 else 1 for char in text)


def _estimated_lines(text: str, width: int) -> int:
    lines = 0
    for raw in str(text).split("\n"):
        if not raw:
            lines += 1
            continue
        lines += max(1, math.ceil(_text_units(raw) / max(width, 8)))
    return max(1, lines)


def _row_height(values: Iterable[tuple[object, int]]) -> float:
    lines = max(
        (_estimated_lines(str(value), width) for value, width in values),
        default=1,
    )
    return min(400.0, max(24.0, lines * 14.5 + 6))


def _write_cell(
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


def _add_note(ws, row: int, text: str) -> int:
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
    cell = ws.cell(row=row, column=1, value=text)
    cell.font = _NOTE_FONT
    cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    ws.row_dimensions[row].height = min(
        80.0,
        max(18.0, _estimated_lines(text, sum(_COLUMN_WIDTHS)) * 14.0 + 4),
    )
    return row + 1


def _analysis_scope_note(has_reference: bool) -> str:
    """Comparison-scope note shown at the bottom of the inconsistency sheet."""
    if has_reference:
        return (
            "注：红色加粗文字为需求与 EoICD 的不一致点；"
            "本表比对 SWHLR 正文及引用文件技术内容中已核实的技术声明，"
            "未核实或未提及的属性不作为已证实不一致依据。"
        )
    return (
        "注：红色加粗文字为需求与 EoICD 的不一致点；"
        "本表仅比对需求明确写出的技术声明，"
        "未提及的属性不作为不一致依据。"
    )


def generate_analysis_report(
    data: AnalysisReportData,
    output_path,
    *,
    total_tokens: Optional[int] = None,
    reference_notes=None,
    neutral: bool = False,
) -> None:
    """Write the six-column inconsistency workbook.

    ``neutral`` is the F3-05 presentation boundary: model/cache prose is kept;
    fallback, failure placeholders and mock rule prose are replaced with a
    fixed explanation without exposing failure reasons or counts.  The
    historical default keeps the legacy renderer unchanged.
    """
    from app.v4.reporting.adoption_projection import NEUTRAL_ANALYSIS_TEXT

    entries = list(data.entries)
    cleaned_entries = []
    for entry in entries:
        if neutral:
            analysis = strip_reference_sections(str(entry.analysis or ""))
            if (
                data.mock
                or entry.narrative_source not in ("llm", "cache")
                or not analysis.strip()
            ):
                analysis = NEUTRAL_ANALYSIS_TEXT
                entry = entry.model_copy(update={"analysis": analysis, "narrative_error": ""})
            elif analysis != entry.analysis:
                entry = entry.model_copy(update={"analysis": analysis})
        else:
            analysis = strip_reference_sections(entry.analysis)
            if analysis != entry.analysis:
                entry = entry.model_copy(update={"analysis": analysis})
        cleaned_entries.append(entry)
    entries = cleaned_entries

    wb = Workbook()
    ws = wb.active
    ws.title = "不一致问题清单"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90

    for index, width in enumerate(_COLUMN_WIDTHS, start=1):
        ws.column_dimensions[chr(ord("A") + index - 1)].width = width

    system_name = (data.system_name or "软件高层需求").strip()
    title = f"{system_name} 软件高层需求与 EoICD 不一致问题清单"
    ws.merge_cells("A1:F1")
    title_cell = ws.cell(row=1, column=1, value=title)
    title_cell.font = _TITLE_FONT
    title_cell.fill = _TITLE_FILL
    title_cell.alignment = _CENTER
    ws.row_dimensions[1].height = 30

    sources = [name for name in (data.publisher_file, data.subscriber_file) if name]
    baseline = "、".join(sources) if sources else "EoICD 发布/订阅接口控制表"
    meta_parts = [
        f"共 {len(entries)} 条不一致需求（摘自 {data.total_hlr} 条 SWHLR）",
        f"需求来源：{data.hlr_file or 'SWHLR 需求文件'}",
        f"比对基准：{baseline}",
        f"日期：{_report_date(data.generated_at)}",
    ]
    if neutral:
        if data.mock:
            meta_parts.append("运行方式：模拟运行（模拟合成数据，不代表实际模型调用）")
    else:
        if data.mock:
            meta_parts.append("MOCK 模式，分析文字为规则生成")
        fallback_count = sum(
            1 for entry in entries if entry.narrative_source == "fallback"
        )
        if fallback_count:
            meta_parts.append(f"{fallback_count} 条分析文字因模型调用未成功而采用规则生成")
    ws.merge_cells("A2:F2")
    meta_cell = ws.cell(row=2, column=1, value=" ｜ ".join(meta_parts))
    meta_cell.font = _META_FONT
    meta_cell.alignment = Alignment(
        horizontal="left", vertical="center", wrap_text=True
    )
    meta_text = " ｜ ".join(meta_parts)
    ws.row_dimensions[2].height = min(
        60.0,
        max(30.0, _estimated_lines(meta_text, sum(_COLUMN_WIDTHS)) * 14.0 + 6),
    )

    headers = ["需求编号", "对应需求原文", "ICD信息", "差异类型", "不一致点", "分析"]
    for column, header in enumerate(headers, start=1):
        cell = ws.cell(row=_HEADER_ROW, column=column, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
    ws.row_dimensions[_HEADER_ROW].height = 28

    if not entries:
        row = _FIRST_DATA_ROW
        ws.merge_cells(
            start_row=row, start_column=1, end_row=row, end_column=6
        )
        cell = ws.cell(
            row=row, column=1, value="本次分析未发现判定为不一致的条目。"
        )
        cell.font = _CELL_FONT
        cell.alignment = _LEFT_TOP
        cell.border = _BORDER
        ws.row_dimensions[row].height = 28
        last_row = row
    else:
        for index, entry in enumerate(entries):
            if index % _CANCEL_CHECK_ROWS == 0:
                raise_if_cancelled()
            row = _FIRST_DATA_ROW + index
            fill = _ALT_FILL if index % 2 else None
            hlr_cell = _RichBuilder().add_highlighted(
                entry.hlr_content or "（需求正文为空）",
                _patterns_for_terms(_hlr_terms(entry)),
            ).value()
            icd_cell = _icd_cell(entry, data)
            difference_type = _difference_type_cell(entry)
            points_cell = _inconsistency_points_cell(entry)
            analysis_cell = _analysis_text_cell(entry)
            _write_cell(
                ws,
                row,
                1,
                entry.hlr_id or entry.case_id,
                fill=fill,
                alignment=_CENTER_TOP,
            )
            _write_cell(ws, row, 2, hlr_cell, fill=fill)
            _write_cell(ws, row, 3, icd_cell, fill=fill)
            _write_cell(
                ws,
                row,
                4,
                difference_type,
                font=_DIFF_FONT,
                fill=fill,
                alignment=_CENTER_TOP,
            )
            _write_cell(ws, row, 5, points_cell, fill=fill)
            _write_cell(ws, row, 6, analysis_cell, fill=fill)
            ws.row_dimensions[row].height = _row_height(
                (
                    (entry.hlr_id or entry.case_id, _COLUMN_WIDTHS[0]),
                    (entry.hlr_content, _COLUMN_WIDTHS[1]),
                    (str(icd_cell), _COLUMN_WIDTHS[2]),
                    (difference_type, _COLUMN_WIDTHS[3]),
                    (str(points_cell), _COLUMN_WIDTHS[4]),
                    (str(analysis_cell), _COLUMN_WIDTHS[5]),
                )
            )
        last_row = _FIRST_DATA_ROW + len(entries) - 1

    # Bottom notes: keep the reader aware of scope/limits without crowding the table.
    note_row = last_row + 2
    note_row = _add_note(
        ws,
        note_row,
        "ICD信息路径说明：路径不是文件路径，而是这条需求对应的 EoICD 参数定位，"
        "按“来源表 → 总线类型 → 字/报文（如有）→ 方向 → 信号名 → 参数”阅读。"
        "最后的“参数”是本次比对使用的 EoICD 参数标识：有分组号时显示为“分组号/信号名”，"
        "没有分组号时直接显示信号名，斜杠不是文件夹；不同条目的标识不同，读法相同。"
        "下方属性都属于这条参数，块内有多个位段时会另列“子信号”。",
    )
    note_row = _add_note(
        ws,
        note_row,
        _analysis_scope_note(bool(reference_notes)),
    )
    note_row = _add_note(
        ws,
        note_row,
        "位编号约定：连续位段内，位号较小一端为 LSB、位号较大一端为 MSB；"
        "EoICD 中 BitOffsetWithinDS / BitOffsetWithinMsg 为位段起始偏移，"
        "ParameterSize 为位宽。",
    )
    if total_tokens is not None and not neutral:
        note_row = _add_note(ws, note_row, f"总 Token 用量：{total_tokens:,}")
    note_row = _add_note(
        ws,
        note_row,
        "本表仅用于辅助需求整理与差异分析，不替代人工工程判断；"
        "相关结论需由需求方与 EoICD 编制方确认。",
    )

    ws.freeze_panes = f"A{_FIRST_DATA_ROW}"
    if entries:
        ws.auto_filter.ref = f"A{_HEADER_ROW}:F{last_row}"
    else:
        ws.auto_filter.ref = f"A{_HEADER_ROW}:F{_HEADER_ROW}"

    # Print setup: landscape, fit to width, repeat the header row.
    ws.print_title_rows = f"{_HEADER_ROW}:{_HEADER_ROW}"
    ws.print_area = f"A1:F{note_row - 1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.3
    ws.page_margins.right = 0.3
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5

    wb.properties.title = title
    wb.properties.subject = "EoICD 与软件高层需求不一致分析"
    wb.properties.creator = "ICD工具原型"
    append_reference_sheet(wb, reference_notes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    print(f"  Analysis report Excel: {output_path}")

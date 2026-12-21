# -*- coding: utf-8 -*-
"""Deterministic HLR controller-profile detection for the upload preview.

This module is intentionally a stateless preview helper:

- no task creation, job directory, database write or LLM call;
- no profile hook execution;
- no full requirement parsing;
- evidence contains only counts / field names / configured keywords, never
  requirement body text.

The legacy ``coverage._detect_system_type`` path is intentionally left
untouched so omitted-profile requests without reference options keep their
historical behaviour.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Iterable, Sequence

import openpyxl
from docx import Document

from app.v4.parsers.hlr_excel_parser import (
    _build_field_index,
    _find_header_row,
    _first_non_empty_value,
    _single_column_value,
)
from app.v4.parsers.zip_entry_normalize import ensure_standard_path
from app.v4.profiles import ProfileRegistry


PROFILES_DIR = Path(__file__).resolve().parent / "profiles"
AUTO_DETECTABLE_PROFILES = ("ams", "fgmc", "hscu", "rpdu")
_SUPPORTED_SUFFIXES = (".docx", ".xlsx")

# Bounded preview extraction: enough rows for the largest RPDU sample, but
# capped so a malformed / huge upload cannot balloon memory during detection.
_MAX_TABLES = 300
_MAX_ROWS_PER_TABLE = 800
_MAX_COLS_PER_ROW = 60
_MAX_TEXT_CHARS = 40_000
_MAX_PARAGRAPHS = 300
_MAX_TITLE_CHARS = 1_000

_WEIGHT_ID_PREFIX = 0.40
_WEIGHT_STRUCTURE = 0.40
_WEIGHT_TITLE = 0.10
_WEIGHT_KEYWORD = 0.07
_WEIGHT_FILENAME = 0.03

_MIN_CANDIDATE_SCORE = 0.28
_RESOLVE_SCORE = 0.72
_RESOLVE_MARGIN = 0.20
_TOP_CANDIDATES = 3


class ProfileDetectionFileError(ValueError):
    """Raised when the uploaded file cannot be read for profile detection."""


@dataclass(frozen=True)
class DetectionEvidence:
    kind: str
    text: str


@dataclass(frozen=True)
class DetectionCandidate:
    profile: str
    display_name: str
    score: float
    evidence: tuple[DetectionEvidence, ...]


@dataclass(frozen=True)
class ProfileDetectionResult:
    status: str
    recommended: str | None
    confidence: str
    candidates: tuple[DetectionCandidate, ...]
    message: str


@dataclass(frozen=True)
class _DocumentFeatures:
    extension: str
    filename: str
    tables: tuple[tuple[tuple[str, ...], ...], ...]
    title_text: str
    text_sample: str


@dataclass
class _CandidateStats:
    profile: str
    display_name: str
    structure_fit: bool
    structure_score: float
    matched_fields: int
    valid_rows: int
    header_driven: bool
    auto_detect_match: bool
    id_hits: int
    id_values_count: int
    matched_prefixes: list[str]
    title_hits: list[str]
    keyword_hits: list[str]
    filename_hits: list[str]

    @property
    def score(self) -> float:
        if self.id_hits and self.id_values_count:
            ratio = self.id_hits / self.id_values_count
            hit_factor = min(1.0, self.id_hits / 2.0)
            id_score = (0.80 + 0.20 * hit_factor) * ratio
        else:
            id_score = 0.0
        title_score = min(1.0, len(self.title_hits) / 2.0)
        keyword_score = min(1.0, len(self.keyword_hits) / 3.0)
        filename_score = 1.0 if self.filename_hits else 0.0
        return round(
            _WEIGHT_ID_PREFIX * id_score
            + _WEIGHT_STRUCTURE * self.structure_score
            + _WEIGHT_TITLE * title_score
            + _WEIGHT_KEYWORD * keyword_score
            + _WEIGHT_FILENAME * filename_score,
            3,
        )


def _normalise(value: object) -> str:
    return str(value or "").strip().casefold()


def _cell_text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _collect_text(parts: list[str], text: str, budget: list[int]) -> None:
    if budget[0] <= 0 or not text:
        return
    chunk = text[: budget[0]]
    parts.append(chunk)
    budget[0] -= len(chunk)


def _extract_docx(path: Path) -> _DocumentFeatures:
    doc = Document(str(path))
    tables: list[tuple[tuple[str, ...], ...]] = []
    parts: list[str] = []
    budget = [_MAX_TEXT_CHARS]

    paragraphs: list[str] = []
    for paragraph in islice(doc.paragraphs, _MAX_PARAGRAPHS):
        text = paragraph.text.strip()
        if not text:
            continue
        paragraphs.append(text)
        _collect_text(parts, text, budget)
    title_text = " ".join(paragraphs[:5])[:_MAX_TITLE_CHARS]

    for table in islice(doc.tables, _MAX_TABLES):
        rows: list[tuple[str, ...]] = []
        for row in islice(table.rows, _MAX_ROWS_PER_TABLE):
            values = tuple(
                cell.text.strip() for cell in islice(row.cells, _MAX_COLS_PER_ROW)
            )
            rows.append(values)
            # Include a small cell sample in the weak keyword text.
            if len(rows) <= 30:
                for value in values[:10]:
                    _collect_text(parts, value, budget)
        if rows:
            tables.append(tuple(rows))

    return _DocumentFeatures(
        extension=".docx",
        filename=path.name,
        tables=tuple(tables),
        title_text=title_text,
        text_sample=" ".join(parts),
    )


def _extract_xlsx(path: Path) -> _DocumentFeatures:
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        tables: list[tuple[tuple[str, ...], ...]] = []
        sheet_names = list(wb.sheetnames[:_MAX_TABLES])
        parts: list[str] = []
        budget = [_MAX_TEXT_CHARS]
        _collect_text(parts, " ".join(sheet_names), budget)

        for ws in islice(wb.worksheets, _MAX_TABLES):
            rows: list[tuple[str, ...]] = []
            for raw_row in islice(ws.iter_rows(values_only=True), _MAX_ROWS_PER_TABLE):
                values = tuple(
                    _cell_text(value) for value in islice(raw_row, _MAX_COLS_PER_ROW)
                )
                rows.append(values)
                if len(rows) <= 30:
                    for value in values[:10]:
                        _collect_text(parts, value, budget)
            if any(any(cell for cell in row) for row in rows):
                tables.append(tuple(rows))
    finally:
        wb.close()

    title_text = " ".join(sheet_names)[:_MAX_TITLE_CHARS]
    return _DocumentFeatures(
        extension=".xlsx",
        filename=path.name,
        tables=tuple(tables),
        title_text=title_text,
        text_sample=" ".join(parts),
    )


def _extract_features(path: Path) -> _DocumentFeatures:
    suffix = path.suffix.lower()
    if suffix not in _SUPPORTED_SUFFIXES:
        raise ProfileDetectionFileError(f"unsupported file extension: {suffix}")
    standard = ensure_standard_path(path)
    try:
        if suffix == ".docx":
            return _extract_docx(standard)
        return _extract_xlsx(standard)
    except ProfileDetectionFileError:
        raise
    except Exception as exc:  # noqa: BLE001 — all reader failures map to one domain error
        raise ProfileDetectionFileError("无法读取 HLR 文件") from exc


def _load_profiles():
    registry = ProfileRegistry()
    registry.load_all(PROFILES_DIR)
    return [registry.get(pid) for pid in AUTO_DETECTABLE_PROFILES if pid in registry.list_ids()]


def _matches_auto_detect(
    tables: Sequence[Sequence[Sequence[str]]], auto_detect: dict
) -> bool:
    """Same rule semantics as ``coverage._match_auto_detect`` (bounded tables)."""
    required_rows = auto_detect.get("required_rows")
    min_rows = auto_detect.get("min_rows")
    required_cols = auto_detect.get("required_cols")
    cell_patterns = auto_detect.get("cell_patterns", {}) or {}

    for table in tables:
        rows = len(table)
        cols = max((len(row) for row in table), default=0)
        if required_rows is not None and rows != required_rows:
            continue
        if min_rows is not None and rows < min_rows:
            continue
        if required_cols is not None and cols != required_cols:
            continue

        matched = True
        for cell_pos, pattern in cell_patterns.items():
            row_idx = pattern.get("row", 0)
            col_idx = int(cell_pos)
            if row_idx >= rows or col_idx >= cols:
                matched = False
                break
            try:
                cell_value = table[row_idx][col_idx]
            except IndexError:
                matched = False
                break
            if "contains" in pattern and pattern["contains"] not in cell_value:
                matched = False
                break
            if "starts_with" in pattern and not cell_value.startswith(
                pattern["starts_with"]
            ):
                matched = False
                break
        if matched:
            return True
    return False


def _detect_prefixes(profile) -> tuple[str, ...]:
    auto_detect = profile.auto_detect or {}
    explicit = auto_detect.get("id_prefixes")
    if isinstance(explicit, str):
        values = [explicit]
    elif isinstance(explicit, (list, tuple)):
        values = [str(value) for value in explicit]
    else:
        values = []

    if not values:
        for pattern in (auto_detect.get("cell_patterns", {}) or {}).values():
            prefix = pattern.get("starts_with") if isinstance(pattern, dict) else None
            if prefix:
                values.append(str(prefix))

    if not values:
        id_pattern = getattr(profile.hlr_parser.requirement_scan, "id_pattern", "")
        if id_pattern.startswith("^"):
            prefix = id_pattern[1:]
            if prefix and not any(ch in prefix for ch in ".*+?[](){}|\\"):
                values.append(prefix)

    cleaned: list[str] = []
    for value in values:
        prefix = value.strip()
        if prefix and prefix not in cleaned:
            cleaned.append(prefix)
    return tuple(cleaned)


def _keyword_list(auto_detect: dict, key: str) -> tuple[str, ...]:
    raw = auto_detect.get(key)
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return ()
    values: list[str] = []
    for item in raw:
        text = str(item).strip()
        if text and text not in values:
            values.append(text)
    return tuple(values)


def _starts_with_prefix(value: str, prefixes: Iterable[str]) -> bool:
    upper = value.strip().upper()
    return bool(upper) and any(upper.startswith(prefix.upper()) for prefix in prefixes)


def _analyse_profile(features: _DocumentFeatures, profile) -> _CandidateStats:
    field_map = profile.hlr_parser.field_map
    alias_info: dict[str, tuple[str, int]] = {}
    for std_field, aliases in field_map.items():
        for priority, alias in enumerate(aliases):
            key = _normalise(alias)
            if key and key not in alias_info:
                alias_info[key] = (std_field, priority)

    matched_fields = 0
    valid_rows = 0
    id_values: list[str] = []
    header_driven = False
    required_present = False

    if features.extension == ".xlsx":
        field_index = _build_field_index(field_map)
        for rows in features.tables:
            header_index, columns = _find_header_row(rows, field_index)
            if header_index is None or columns is None:
                continue
            header_driven = True
            if "id" in columns and "content" in columns:
                required_present = True
            matched_fields = max(matched_fields, len(columns))
            for row in rows[header_index + 1:]:
                id_value = _single_column_value(row, columns, "id")
                content_value = _first_non_empty_value(row, columns, "content")
                if id_value and content_value:
                    valid_rows += 1
                    id_values.append(id_value)
    else:
        for table in features.tables:
            table_fields: set[str] = set()
            id_candidates: list[tuple[int, str]] = []
            content_present = False
            for row in table:
                if not row:
                    continue
                info = alias_info.get(_normalise(row[0]))
                if info is None:
                    continue
                std_field, priority = info
                table_fields.add(std_field)
                value = next((cell for cell in row[1:] if cell.strip()), "")
                if std_field == "id" and value:
                    id_candidates.append((priority, value))
                elif std_field == "content" and value:
                    content_present = True
            if not table_fields:
                continue
            matched_fields = max(matched_fields, len(table_fields))
            chosen_id = ""
            if id_candidates:
                id_candidates.sort(key=lambda item: item[0])
                chosen_id = id_candidates[0][1]
            if (
                "id" in table_fields
                and "content" in table_fields
                and chosen_id
                and content_present
            ):
                required_present = True
                valid_rows += 1
                id_values.append(chosen_id)

    auto_detect = profile.auto_detect or {}
    auto_match = bool(auto_detect) and _matches_auto_detect(features.tables, auto_detect)
    prefixes = _detect_prefixes(profile)

    if auto_match and valid_rows == 0 and features.extension == ".xlsx":
        # Legacy xlsx layouts (RPDU) may not expose id/content header aliases.
        col0_values = [
            row[0].strip()
            for table in features.tables
            for row in table
            if row and row[0].strip()
        ]
        prefixed = [value for value in col0_values if _starts_with_prefix(value, prefixes)]
        if prefixed:
            id_values = prefixed
            valid_rows = len(prefixed)
        elif col0_values:
            id_values = col0_values
            valid_rows = len(col0_values)

    structure_fit = valid_rows > 0 and (required_present or auto_match)
    if structure_fit:
        total_fields = max(1, min(len(field_map), 6))
        coverage = min(1.0, matched_fields / total_fields)
        row_bonus = min(1.0, valid_rows / 3.0)
        structure_score = round(0.65 + 0.25 * coverage + 0.10 * row_bonus, 3)
    else:
        structure_score = 0.0

    id_hits = sum(1 for value in id_values if _starts_with_prefix(value, prefixes))
    matched_prefixes = sorted(
        {
            prefix
            for value in id_values
            for prefix in prefixes
            if value.strip().upper().startswith(prefix.upper())
        }
    )

    title_hits = [
        keyword
        for keyword in _keyword_list(auto_detect, "title_keywords")
        if keyword.casefold() in features.title_text.casefold()
    ]
    keyword_hits = [
        keyword
        for keyword in _keyword_list(auto_detect, "domain_keywords")
        if keyword.casefold() in features.text_sample.casefold()
    ]
    filename_hits = [
        keyword
        for keyword in _keyword_list(auto_detect, "title_keywords")
        if keyword.casefold() in features.filename.casefold()
    ]

    stats = _CandidateStats(
        profile=profile.profile_id,
        display_name=profile.display_name,
        structure_fit=structure_fit,
        structure_score=structure_score,
        matched_fields=matched_fields,
        valid_rows=valid_rows,
        header_driven=header_driven,
        auto_detect_match=auto_match,
        id_hits=id_hits,
        id_values_count=len(id_values),
        matched_prefixes=matched_prefixes,
        title_hits=title_hits,
        keyword_hits=keyword_hits,
        filename_hits=filename_hits,
    )
    return stats


def _build_evidence(stats: _CandidateStats) -> tuple[DetectionEvidence, ...]:
    evidence: list[DetectionEvidence] = []
    if stats.id_hits:
        prefix = stats.matched_prefixes[0] if stats.matched_prefixes else ""
        if prefix:
            text = f"命中 {stats.id_hits} 条 {prefix} 开头的需求编号"
        else:
            text = f"命中 {stats.id_hits} 条符合该系统的需求编号"
        evidence.append(DetectionEvidence(kind="requirement_id_prefix", text=text))

    if stats.structure_fit:
        if stats.header_driven:
            text = (
                f"需求表头匹配 {stats.matched_fields} 个字段，"
                f"识别到 {stats.valid_rows} 条需求记录"
            )
        elif stats.matched_fields:
            text = (
                f"需求表行标签匹配 {stats.matched_fields} 个字段，"
                f"识别到 {stats.valid_rows} 条需求记录"
            )
        else:
            text = f"表格结构与行/列约束匹配，识别到 {stats.valid_rows} 条需求记录"
        evidence.append(DetectionEvidence(kind="structure", text=text))

    if stats.title_hits:
        evidence.append(
            DetectionEvidence(
                kind="title",
                text=f"标题或 Sheet 名命中「{stats.title_hits[0]}」",
            )
        )
    if stats.keyword_hits:
        evidence.append(
            DetectionEvidence(
                kind="keyword",
                text=f"文本命中 {len(stats.keyword_hits)} 个领域关键词",
            )
        )
    if stats.filename_hits:
        evidence.append(
            DetectionEvidence(
                kind="filename",
                text=f"文件名命中「{stats.filename_hits[0]}」",
            )
        )
    return tuple(evidence)


def _display_name_for_message(display_name: str) -> str:
    return display_name.replace(" (", "（").replace(")", "）")


def detect_hlr_profile(
    path: Path,
    *,
    original_filename: str | None = None,
) -> ProfileDetectionResult:
    """Score all auto-detectable built-in profiles for one uploaded HLR file."""
    features = _extract_features(path)
    if original_filename:
        features = _DocumentFeatures(
            extension=features.extension,
            filename=original_filename,
            tables=features.tables,
            title_text=features.title_text,
            text_sample=features.text_sample,
        )

    scored: list[tuple[_CandidateStats, float]] = []
    for profile in _load_profiles():
        # RPDU is xlsx-native; do not auto-fill it for a Word document.
        if profile.profile_id == "rpdu" and features.extension != ".xlsx":
            continue
        stats = _analyse_profile(features, profile)
        score = stats.score
        if score >= _MIN_CANDIDATE_SCORE:
            scored.append((stats, score))

    scored.sort(key=lambda item: (-item[1], item[0].profile))
    top = scored[:_TOP_CANDIDATES]
    candidates = tuple(
        DetectionCandidate(
            profile=stats.profile,
            display_name=stats.display_name,
            score=score,
            evidence=_build_evidence(stats),
        )
        for stats, score in top
    )

    if not candidates:
        return ProfileDetectionResult(
            status="unknown",
            recommended=None,
            confidence="low",
            candidates=(),
            message="未识别为内置系统，请手动选择系统类型",
        )

    best_stats, best_score = scored[0]
    second_score = scored[1][1] if len(scored) > 1 else 0.0
    margin = best_score - second_score
    if (
        best_stats.structure_fit
        and best_score >= _RESOLVE_SCORE
        and margin >= _RESOLVE_MARGIN
    ):
        return ProfileDetectionResult(
            status="resolved",
            recommended=best_stats.profile,
            confidence="high",
            candidates=candidates,
            message=f"已识别为{_display_name_for_message(best_stats.display_name)}",
        )

    confidence = (
        "medium"
        if best_stats.structure_fit and best_score >= 0.50
        else "low"
    )
    return ProfileDetectionResult(
        status="ambiguous",
        recommended=None,
        confidence=confidence,
        candidates=candidates,
        message="检测到多个可能的系统类型，请人工确认",
    )

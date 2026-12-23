# -*- coding: utf-8 -*-
"""Strict evidence extraction for inherited section references.

This module is deliberately independent from the explicit reference
selection path.  It only reuses low-level, read-only structural helpers from
``scope.py`` (row/cell layout, header metadata, locator construction and the
attribute dictionary).  It never calls the loose ``select_rows`` /
``select_columns`` / ``build_row_assertions`` functions and never copies
parent evidence.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Sequence

from .scope import (
    SelectedRow,
    _assertion_locator,
    _cells_for_block,
    _header_index,
    _header_infos,
    _row_key_for,
    _unit_from_notes,
    attribute_for_header,
)
from .section_inheritance import SubjectKey, normalize_subject

INHERITED_ROWS = "INHERITED_ROWS"
INHERITED_PARTIAL = "INHERITED_PARTIAL"
INHERITED_POINTER_ONLY = "INHERITED_POINTER_ONLY"

_WHITESPACE_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")

_ERROR_VALUES = frozenset(
    {
        "#REF!",
        "#VALUE!",
        "#N/A",
        "#DIV/0!",
        "#NAME?",
        "#NUM!",
        "#NULL!",
        "#SPILL!",
        "#CALC!",
        "#FIELD!",
        "#BLOCKED!",
        "#UNKNOWN!",
        "#CONNECT!",
        "#BUSY!",
        "#EXTERNAL!",
        "#GETTING_DATA",
        "#DATATYPE!",
    }
)

_KNOWN_ROLES = frozenset(
    {"signal", "channel", "direction", "device", "parameter", "label"}
)
_IDENTITY_ROLES = _KNOWN_ROLES
_LABEL_ROLES = ("signal", "parameter", "label")
_QUALIFIER_ROLES = ("device", "channel")
_PARAMETER_HEADERS = frozenset(
    {
        "参数",
        "参数名",
        "参数名称",
        "参数标签",
        "parameter",
        "parametername",
        "parameterlabel",
        "paramname",
        "param",
    }
)
_LABEL_HEADERS = frozenset({"id", "identifier", "ident", "tag", "tagname", "tagid"})
_NUMERIC_QUALIFIER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")


@dataclass
class InheritedEvidence:
    reason_code: str
    rows: list[dict[str, Any]]
    # Optional sidecar detail added by the ADR-014 single-table strategy
    # (``inherited_evidence.py``).  The legacy strict extractor never fills
    # them; they default to empty lists so its output stays unchanged.
    unmatched_items: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _DataRow:
    rel_index: int
    cells: list[str]
    identity: dict[str, str]
    role_values: dict[str, list[str]]
    labels: list[str]


def _pointer() -> InheritedEvidence:
    return InheritedEvidence(INHERITED_POINTER_ONLY, [])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _norm_plain(text: Any) -> str:
    return _WHITESPACE_RE.sub("", unicodedata.normalize("NFKC", str(text or "")).casefold())


def _header_key(text: Any) -> str:
    return _norm_plain(text)


def _has_cjk(text: str) -> bool:
    return _CJK_RE.search(text) is not None


def _strict_role(header_text: Any, base_role: Any = "") -> str:
    base = str(base_role or "")
    if base in _KNOWN_ROLES:
        return base
    key = _header_key(header_text)
    if not key:
        return ""
    if "设备" in key or "device" in key or "dev" in key:
        return "device"
    if (
        "参数名称" in key
        or "参数名" in key
        or "参数标签" in key
        or key in _PARAMETER_HEADERS
    ):
        return "parameter"
    if (
        "标签" in key
        or "label" in key
        or "标识" in key
        or "标号" in key
        or "名称" in key
        or key.endswith("name")
        or key in _LABEL_HEADERS
    ):
        return "label"
    return ""


def strict_header_role(header_text: Any, base_role: Any = "") -> str:
    """Public wrapper for the shared header role classifier."""
    return _strict_role(header_text, base_role)


# ---------------------------------------------------------------------------
# Structure and safe row pre-filtering
# ---------------------------------------------------------------------------


def _header_relative_indices(
    block: dict, rows: list[list[Any]], header_idx: int
) -> list[int]:
    indices = {header_idx}
    row_numbers = block.get("row_numbers")
    header_rows = block.get("header_rows")
    if not isinstance(header_rows, (list, tuple)):
        return sorted(indices)
    for raw in header_rows:
        if not _is_int(raw):
            continue
        rel: int | None = None
        if isinstance(row_numbers, (list, tuple)) and raw in row_numbers:
            try:
                rel = list(row_numbers).index(raw)
            except ValueError:
                rel = None
        elif block.get("kind") == "sheet_region":
            row_start = block.get("row_start", 1)
            if _is_int(row_start):
                rel = raw - row_start
        else:
            rel = raw - 1
        if rel is not None and 0 <= rel < len(rows):
            indices.add(rel)
    return sorted(indices)


def _row_tuple(cells: Sequence[Any]) -> tuple[str, ...]:
    values = [_cell_text(cell) for cell in cells]
    while values and not values[-1]:
        values.pop()
    return tuple(values)


def _build_data_rows(
    block: dict,
    cells: list[list[Any]],
    header_idx: int,
    header_end: int,
    infos: list[dict[str, Any]],
) -> list[_DataRow]:
    header_tuples = {
        _row_tuple(cells[index])
        for index in _header_relative_indices(block, cells, header_idx)
        if index < len(cells)
    }
    header_tuples.discard(())

    data_rows: list[_DataRow] = []
    for rel_index in range(header_end + 1, len(cells)):
        values = [_cell_text(cell) for cell in cells[rel_index]]
        nonempty = [value for value in values if value]
        if not nonempty:
            continue
        if _row_tuple(values) in header_tuples:
            continue
        # Marker/title rows: at least two different non-empty cell positions
        # all carry the same non-empty text.  A single non-empty cell or a
        # normal row with differing values is never removed.
        if len(nonempty) >= 2 and len(set(nonempty)) == 1:
            continue

        role_values: dict[str, list[str]] = {}
        for info in infos:
            role = info["_strict_role"]
            if not role:
                continue
            rel_col = info["rel_col"]
            value = values[rel_col] if rel_col < len(values) else ""
            role_values.setdefault(role, []).append(value)
        identity: dict[str, str] = {}
        for role, role_cells in role_values.items():
            if role not in _IDENTITY_ROLES:
                continue
            first = next((value for value in role_cells if value), "")
            if first:
                identity[role] = first
        labels: list[str] = []
        for role in _LABEL_ROLES:
            for value in role_values.get(role, []):
                if value and value not in labels:
                    labels.append(value)
        data_rows.append(
            _DataRow(
                rel_index=rel_index,
                cells=values,
                identity=identity,
                role_values=role_values,
                labels=labels,
            )
        )
    return data_rows


# ---------------------------------------------------------------------------
# Strict text-to-row matching
# ---------------------------------------------------------------------------


def _technical_mentioned(needle: str, haystack: str) -> bool:
    if not needle:
        return False
    if not any(char.isalnum() for char in needle):
        return False
    pattern = (
        r"(?<![a-z0-9_])" + re.escape(needle) + r"(?![a-z0-9_])"
    )
    return re.search(pattern, haystack) is not None


def _label_mentioned(text: str, label: str) -> bool:
    needle = unicodedata.normalize("NFKC", str(label or "")).strip().casefold()
    if not needle:
        return False
    haystack = unicodedata.normalize("NFKC", str(text or "")).casefold()
    if _has_cjk(needle):
        # Free-form Chinese descriptions are never matched fuzzily; only an
        # exact original label of at least two characters is acceptable.
        return len(needle) >= 2 and needle in haystack
    return _technical_mentioned(needle, haystack)


def _qualifier_mentioned(value: str, text_folded: str) -> bool:
    """Match a normalised table qualifier value against folded requirement
    text.  Case is already folded and the value has no whitespace; technical
    values keep token boundaries and tolerate whitespace between characters
    (for example ``d 1`` still names ``D1`` but ``D10`` does not)."""
    if not value:
        return False
    if _NUMERIC_QUALIFIER_RE.fullmatch(value):
        # Numeric-only device/channel cells are indistinguishable from measured
        # values and bit widths in free text; never infer a qualifier from them.
        return False
    if _has_cjk(value):
        compact_text = _WHITESPACE_RE.sub("", text_folded)
        return len(value) >= 2 and value in compact_text
    if not any(char.isalnum() for char in value):
        return False
    body = r"\s*".join(re.escape(char) for char in value)
    pattern = r"(?<![a-z0-9_])" + body + r"(?![a-z0-9_])"
    return re.search(pattern, text_folded) is not None


def _distinguishing_label(label: str, subject_core: str) -> bool:
    normalized = normalize_subject(label)
    return bool(normalized.core) and normalized.core != subject_core


def _row_label_hit(row: _DataRow, text: str, subject_core: str) -> bool:
    return any(
        _distinguishing_label(label, subject_core)
        and _label_mentioned(text, label)
        for label in row.labels
    )


def _collect_mentioned(
    data_rows: list[_DataRow], role: str, text_folded: str
) -> set[str]:
    mentioned: set[str] = set()
    for row in data_rows:
        for raw in row.role_values.get(role, []):
            value = _norm_plain(raw)
            if value and _qualifier_mentioned(value, text_folded):
                mentioned.add(value)
    return mentioned


def _qualifier_matches(row: _DataRow, role: str, mentioned: set[str]) -> bool:
    if not mentioned:
        return True
    values = {
        _norm_plain(raw)
        for raw in row.role_values.get(role, [])
        if _norm_plain(raw)
    }
    return bool(values & mentioned)


def _qualifier_hit(
    row: _DataRow, mentioned_devices: set[str], mentioned_channels: set[str]
) -> bool:
    devices = {
        _norm_plain(raw) for raw in row.role_values.get("device", []) if _norm_plain(raw)
    }
    channels = {
        _norm_plain(raw)
        for raw in row.role_values.get("channel", [])
        if _norm_plain(raw)
    }
    return bool(devices & mentioned_devices or channels & mentioned_channels)


def _direction_ok(row: _DataRow, subject_direction: str, has_direction: bool) -> bool:
    if not has_direction or not subject_direction:
        return True
    values = row.role_values.get("direction", [])
    if not values:
        return False
    return all(_norm_plain(value) == subject_direction for value in values)


def _subject_mapped_to_table_or_row(
    block: dict, row: _DataRow, subject_core: str
) -> bool:
    if not subject_core:
        return False
    context_parts: list[str] = []
    for key in ("caption", "sheet"):
        value = block.get(key)
        if _nonempty_str(value):
            context_parts.append(value)
    section_path = block.get("section_path")
    if isinstance(section_path, str) and section_path.strip():
        context_parts.append(section_path)
    elif isinstance(section_path, (list, tuple)):
        context_parts.extend(
            part for part in section_path if isinstance(part, str) and part.strip()
        )
    if context_parts and _label_mentioned(" ".join(context_parts), subject_core):
        return True
    return any(
        normalize_subject(label).core == subject_core for label in row.labels
    )


def _resolve_unique_identity(hit_rows: list[_DataRow]) -> list[_DataRow]:
    if not hit_rows:
        return []
    grouped: dict[tuple[tuple[str, str], ...], list[_DataRow]] = {}
    for row in hit_rows:
        key = tuple(sorted(row.identity.items()))
        grouped.setdefault(key, []).append(row)
    if len(grouped) != 1:
        # More than one distinct identity still matched: no safe choice.
        return []
    rows = next(iter(grouped.values()))
    distinct_values = {tuple(row.cells) for row in rows}
    if len(distinct_values) != 1:
        # Same identity with different row values: identity conflict.
        return []
    # Only fully identical duplicate matches may collapse to one row.
    return [rows[0]]


# ---------------------------------------------------------------------------
# Strict column selection and assertion construction
# ---------------------------------------------------------------------------


def _requested_attributes(attribute_scope: Sequence[str]) -> list[str]:
    requested: list[str] = []
    for item in attribute_scope or ():
        if isinstance(item, str) and item.strip():
            attribute = item.strip()
            if attribute not in requested:
                requested.append(attribute)
    return requested


def _select_columns(
    infos: list[dict[str, Any]], requested: list[str]
) -> list[tuple[str, dict[str, Any]]]:
    selected: list[tuple[str, dict[str, Any]]] = []
    if requested:
        for attribute in requested:
            matches = [
                info
                for info in infos
                if str(info.get("header_text") or "").strip()
                and attribute_for_header(str(info.get("header_text") or ""))
                == attribute
            ]
            if len(matches) == 1:
                selected.append((attribute, matches[0]))
        return selected

    # No attribute words: only identity/definition columns are allowed.  No
    # data attribute column can enter through this branch.
    for info in infos:
        header_text = str(info.get("header_text") or "").strip()
        if not header_text:
            continue
        if info["_strict_role"] in _KNOWN_ROLES:
            selected.append((header_text, info))
    return selected


def _normalize_cell_ref(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip().upper()
    return text.replace("$", "")


def _unknown_ranges(block: dict) -> set[str]:
    raw = block.get("unknown_cells")
    if isinstance(raw, dict):
        entries: Sequence[Any] = list(raw.keys())
    elif isinstance(raw, str):
        entries = [raw]
    elif isinstance(raw, (list, tuple, set, frozenset)):
        entries = list(raw)
    else:
        entries = []
    unknown: set[str] = set()
    for entry in entries:
        if isinstance(entry, str):
            key = _normalize_cell_ref(entry)
            if key:
                unknown.add(key)
        elif isinstance(entry, dict):
            for name in ("range", "cell", "coord", "address"):
                value = entry.get(name)
                if isinstance(value, str):
                    key = _normalize_cell_ref(value)
                    if key:
                        unknown.add(key)
    return unknown


def _extract_strict(
    *,
    block: dict[str, Any],
    text: str,
    subject: SubjectKey,
    attribute_scope: Sequence[str],
    unmapped_attributes: Sequence[str],
) -> InheritedEvidence:
    if not isinstance(block, dict):
        return _pointer()
    kind = block.get("kind")
    if kind not in ("table", "sheet_region"):
        return _pointer()
    raw_rows = block.get("rows")
    if not isinstance(raw_rows, (list, tuple)) or not raw_rows:
        return _pointer()
    if any(not isinstance(row, (list, tuple)) for row in raw_rows):
        return _pointer()
    if kind == "sheet_region" and not _nonempty_str(block.get("sheet")):
        return _pointer()

    cells, _row_start, _col_start, header_abs = _cells_for_block(block)
    if not cells:
        return _pointer()
    header_idx = _header_index(block, cells, header_abs)
    if header_idx < 0 or header_idx >= len(cells):
        return _pointer()
    raw_infos = _header_infos(block)
    if not raw_infos:
        return _pointer()
    infos: list[dict[str, Any]] = []
    for raw_info in raw_infos:
        info = dict(raw_info)
        info["_strict_role"] = _strict_role(
            info.get("header_text"), info.get("role")
        )
        infos.append(info)
    if not any(str(info.get("header_text") or "").strip() for info in infos):
        return _pointer()

    header_indices = _header_relative_indices(block, cells, header_idx)
    header_end = max(header_indices)
    data_rows = _build_data_rows(block, cells, header_idx, header_end, infos)
    if not data_rows:
        return _pointer()

    text_value = "" if text is None else str(text)
    text_folded = unicodedata.normalize("NFKC", text_value).casefold()
    subject_core = _norm_plain(subject.core)
    subject_direction = _norm_plain(subject.direction)
    requested = _requested_attributes(attribute_scope)
    has_direction = any(
        info["_strict_role"] == "direction" for info in infos
    )

    mentioned_devices = _collect_mentioned(data_rows, "device", text_folded)
    mentioned_channels = _collect_mentioned(data_rows, "channel", text_folded)

    selected: list[_DataRow] = []
    if len(data_rows) == 1:
        row = data_rows[0]
        # A single data row is not trusted by uniqueness alone.
        if not requested:
            return _pointer()
        if not _subject_mapped_to_table_or_row(block, row, subject_core):
            return _pointer()
        if not _direction_ok(row, subject_direction, has_direction):
            return _pointer()
        if not _qualifier_matches(row, "device", mentioned_devices):
            return _pointer()
        if not _qualifier_matches(row, "channel", mentioned_channels):
            return _pointer()
        selected = [row]
    else:
        candidates = [
            row
            for row in data_rows
            if _direction_ok(row, subject_direction, has_direction)
        ]
        if mentioned_devices:
            candidates = [
                row
                for row in candidates
                if _qualifier_matches(row, "device", mentioned_devices)
            ]
        if mentioned_channels:
            candidates = [
                row
                for row in candidates
                if _qualifier_matches(row, "channel", mentioned_channels)
            ]
        hit_rows: list[_DataRow] = []
        for row in candidates:
            label_hit = _row_label_hit(row, text_value, subject_core)
            qualifier_hit = _qualifier_hit(
                row, mentioned_devices, mentioned_channels
            )
            if label_hit or qualifier_hit:
                hit_rows.append(row)
        selected = _resolve_unique_identity(hit_rows)

    if not selected:
        return _pointer()
    row = selected[0]
    selected_columns = _select_columns(infos, requested)
    if not selected_columns:
        return _pointer()

    row_key = _row_key_for(block, row.rel_index)
    doc_id = str(block.get("doc_id") or "")
    selected_row = SelectedRow(
        rel_index=row.rel_index,
        physical_row=row.rel_index + 1,
        cells=list(row.cells),
        row_key=row_key,
        identity=dict(row.identity),
    )
    unknown = _unknown_ranges(block)
    assertions: list[dict[str, Any]] = []
    for attribute, info in selected_columns:
        rel_col = info.get("rel_col")
        if not _is_int(rel_col) or rel_col < 0 or rel_col >= len(row.cells):
            continue
        raw = row.cells[rel_col]
        if not raw:
            continue
        if raw.startswith("="):
            continue
        if raw.upper() in _ERROR_VALUES:
            continue
        locator = _assertion_locator(block, selected_row, info, doc_id)
        if kind == "sheet_region":
            range_key = _normalize_cell_ref(locator.get("range"))
            if not range_key or range_key in unknown:
                continue
        header_text = str(info.get("header_text") or "")
        unit = _unit_from_notes(block, attribute, header_text) or str(
            info.get("unit") or ""
        )
        assertions.append(
            {
                "attribute": attribute,
                "raw_value": raw,
                "unit": unit,
                "locator": locator,
            }
        )
    if not assertions:
        return _pointer()

    has_unmapped = any(bool(item) for item in (unmapped_attributes or ()))
    missing_requested = False
    if requested:
        verified = {assertion["attribute"] for assertion in assertions}
        missing_requested = any(attribute not in verified for attribute in requested)
    reason_code = (
        INHERITED_PARTIAL
        if missing_requested or has_unmapped
        else INHERITED_ROWS
    )
    return InheritedEvidence(
        reason_code,
        [
            {
                "row_key": row_key,
                "identity": dict(row.identity),
                "assertions": assertions,
            }
        ],
    )


def extract_inherited_evidence(
    *,
    block: dict[str, Any],
    text: str,
    subject: SubjectKey,
    attribute_scope: Sequence[str],
    unmapped_attributes: Sequence[str] = (),
) -> InheritedEvidence:
    """Extract only strictly verified row values for an inherited reference.

    Returns one of ``INHERITED_ROWS``, ``INHERITED_PARTIAL`` or
    ``INHERITED_POINTER_ONLY``.  Pointer-only results never contain row
    values.  Malformed blocks degrade to a pointer instead of raising.
    """
    try:
        return _extract_strict(
            block=block,
            text=text,
            subject=subject,
            attribute_scope=attribute_scope,
            unmapped_attributes=unmapped_attributes,
        )
    except (
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
        ZeroDivisionError,
        OverflowError,
    ):
        return _pointer()

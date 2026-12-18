# -*- coding: utf-8 -*-
"""HLR Excel parser — extracts software high-level requirements from .xlsx sheets.

Two layouts are supported:

1. Header-driven (the default whenever a ``ControllerProfile`` is supplied).
   The header row is located within the first ``_HEADER_SCAN_ROWS`` rows of a
   sheet and column names are resolved against
   ``profile.hlr_parser.field_map`` — the same label -> standard-field map the
   Word parser uses for row labels.  Extra columns are ignored and missing
   fields stay empty; only ``id`` and ``content`` are required for a sheet to
   be treated as a requirement list.

   This is deliberately controller-agnostic: adapting to a new device's Excel
   layout is a configuration change (add the real header string to that
   profile's ``field_map`` alias list), not a parser change.  Fields may be
   more, fewer, or exactly the same as the Word table's attributes.

2. Legacy RPDU layout (fallback for xlsx-native profiles / profile-less
   callers): row 1 title, row 2 headers, row 3+ data, columns A/B/C map to
   requirement_id / implementation_method / content.  Kept byte-identical to
   the pre-header-driven behaviour so existing RPDU workbooks do not change.

Outputs the same ``HLROutput`` shape as ``HLRWordParser`` so downstream
stages (labeling, matching, judging) stay parser-agnostic.
"""
from __future__ import annotations

from itertools import chain
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import openpyxl

from app.v4.models import HLROutput, HLRRequirement
from app.v4.parsers.hlr_parser_base import HLRParserBase

# How many leading rows are scanned for a header row in each sheet.
_HEADER_SCAN_ROWS = 10

# A sheet must expose these standard fields in its header row.  Other fields
# are optional: an Excel requirement list may have fewer columns than the
# same controller's Word table, and extra columns are simply ignored.
_REQUIRED_FIELDS: tuple[str, ...] = ("id", "content")

# Legacy RPDU layout: data starts at row 3 (skip Row 1 title + Row 2 header).
_DATA_START_ROW = 3

# Legacy column index map (0-based)
_COL_REQUIREMENT_ID = 0      # A: 需求编号
_COL_MODULE_NAME = 1          # B: 模块名称 -> implementation_method
_COL_CONTENT = 2              # C: 需求内容


def _cell_str(value: Any) -> str:
    """Safely extract cell text; None/empty uniformly yield empty string."""
    if value is None:
        return ""
    return str(value).strip()


def _normalise_label(value: Any) -> str:
    """Header/alias comparison key (trimmed, case-insensitive)."""
    return _cell_str(value).casefold()


def _build_field_index(
    field_map: Mapping[str, Sequence[str]],
) -> dict[str, tuple[str, int]]:
    """Reverse index: header/alias -> (standard field, alias priority).

    ``field_map``'s alias order doubles as priority order: for a sheet that
    has both ``需求编号`` and ``ID`` columns, the first alias declared for
    ``id`` wins, so the official requirement id is preferred over an internal
    sequence number.  The first field registering an alias keeps it; profiles
    are not expected to reuse one alias for two fields.
    """
    index: dict[str, tuple[str, int]] = {}
    for std_field, aliases in field_map.items():
        for priority, alias in enumerate(aliases):
            key = _normalise_label(alias)
            if key and key not in index:
                index[key] = (std_field, priority)
    return index


def _resolve_header_columns(
    header_row: Sequence[Any],
    field_index: Mapping[str, tuple[str, int]],
) -> dict[str, list[tuple[int, int]]]:
    """Resolve one header row to ``{field: [(priority, column), ...]}``.

    Positions are sorted by (alias priority, column index), which also makes
    the leftmost column win when a sheet repeats the same header (e.g. RPDU's
    ``需求编号 | 模块名称 | 需求内容`` repeated for "当前需求文档" and
    "下层需求文档").
    """
    columns: dict[str, list[tuple[int, int]]] = {}
    for col, cell in enumerate(header_row):
        hit = field_index.get(_normalise_label(cell))
        if hit is None:
            continue
        std_field, priority = hit
        columns.setdefault(std_field, []).append((priority, col))
    for positions in columns.values():
        positions.sort()
    return columns


def _find_header_row(
    rows: Sequence[Sequence[Any]],
    field_index: Mapping[str, tuple[str, int]],
) -> tuple[int, dict[str, list[tuple[int, int]]]] | tuple[None, None]:
    """Return ``(row_index, columns)`` for the first qualifying header row."""
    for row_index, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        columns = _resolve_header_columns(row, field_index)
        if all(field in columns for field in _REQUIRED_FIELDS):
            return row_index, columns
    return None, None


def _scan_sheet_header(
    ws,
    field_index: Mapping[str, tuple[str, int]],
) -> (
    tuple[dict[str, list[tuple[int, int]]], Iterator[Sequence[Any]], int]
    | tuple[None, None, None]
):
    """Find a sheet's header while buffering only the leading rows.

    Returns ``(columns, data_rows_iterator, header_row)`` or
    ``(None, None, None)`` when no row within ``_HEADER_SCAN_ROWS`` resolves
    id + content.  ``header_row`` is the 1-based Excel row number of the
    header row.  Data rows are streamed so a large sheet is never
    materialised in memory.
    """
    rows_iter = ws.iter_rows(values_only=True)
    buffered: list[Sequence[Any]] = []
    for _ in range(_HEADER_SCAN_ROWS):
        try:
            buffered.append(next(rows_iter))
        except StopIteration:
            break

    header_index, columns = _find_header_row(buffered, field_index)
    if header_index is None:
        return None, None, None
    return columns, chain(buffered[header_index + 1:], rows_iter), header_index + 1


def _single_column_value(
    row: Sequence[Any],
    columns: Mapping[str, list[tuple[int, int]]],
    field: str,
) -> str:
    """Value from the highest-priority column for ``field`` (id semantics)."""
    positions = columns.get(field) or ()
    if not positions:
        return ""
    _, col = positions[0]
    return _cell_str(row[col]) if col < len(row) else ""


def _first_non_empty_value(
    row: Sequence[Any],
    columns: Mapping[str, list[tuple[int, int]]],
    field: str,
) -> str:
    """First non-empty value among ``field``'s columns, in priority order."""
    for _, col in columns.get(field, ()):
        if col < len(row):
            value = _cell_str(row[col])
            if value:
                return value
    return ""


def _is_filtered_non_requirement(
    row: Sequence[Any],
    columns: Mapping[str, list[tuple[int, int]]],
    config: Any,
) -> bool:
    """Reuse the profile's non-requirement filter for Excel rows.

    The indicator field is only applied when its header actually resolved;
    sheets without the indicator keep every row that has an id and content
    (the same "don't drop tables that lack the field" rule as the Word parser).
    """
    if not config.filter_non_requirement:
        return False
    for field in config.non_requirement_field_aliases:
        if field in columns:
            value = _first_non_empty_value(row, columns, field)
            return value.strip() == config.non_requirement_value
    return False


def sheet_matches_profile(
    rows: Sequence[Sequence[Any]],
    field_map: Mapping[str, Sequence[str]],
) -> bool:
    """Return True when a sheet exposes ``id`` and ``content`` headers.

    Shared with the API's Excel system-type auto-detection so detection and
    parsing use exactly the same header-matching rules.
    """
    field_index = _build_field_index(field_map)
    header_index, _ = _find_header_row(rows, field_index)
    return header_index is not None


class HLRExcelParser(HLRParserBase):
    """Parse HLR rows from an Excel sheet into a standard ``HLROutput``."""

    def __init__(self, source_path: Path, profile=None):
        super().__init__(source_path)
        self.profile = profile
        self.requirement_locations: list[dict] = []

    def parse(self) -> HLROutput:
        wb = openpyxl.load_workbook(str(self.source_path), data_only=True)
        try:
            return self.parse_workbook(wb)
        finally:
            wb.close()

    def parse_workbook(self, wb) -> HLROutput:
        """Parse an already-opened openpyxl workbook (single parse)."""
        self.requirement_locations = []
        if self.profile is None:
            # Direct/legacy callers without a profile keep the fixed
            # A/B/C layout used before the header-driven parser.
            requirements = self._parse_legacy(wb)
        else:
            config = self.profile.hlr_parser
            field_index = _build_field_index(config.field_map)
            matched, requirements = self._parse_header_driven(
                wb, config, field_index
            )
            if not matched:
                if self._is_xlsx_native():
                    # RPDU-style workbook without a resolvable header:
                    # fall back to the historical fixed layout.
                    requirements = self._parse_legacy(wb)
                else:
                    raise ValueError(self._header_mismatch_message(config))

        return HLROutput(
            source_file=self.source_name,
            total_count=len(requirements),
            requirements=requirements,
            glossary=[],  # Excel format has no glossary table.
        )

    # ------------------------------------------------------------------
    # Header-driven layout
    # ------------------------------------------------------------------

    def _parse_header_driven(
        self,
        wb,
        config,
        field_index: Mapping[str, tuple[str, int]],
    ) -> tuple[bool, list[HLRRequirement]]:
        """Parse every sheet whose header resolves id+content.

        Returns ``(matched_any_sheet, requirements)``.  ``matched_any_sheet``
        is True when at least one sheet produced a header row, even if that
        sheet's data rows all filtered out — callers must distinguish "no
        requirement sheet" from "a requirement sheet with zero rows".
        """
        requirements: list[HLRRequirement] = []
        matched = False

        for ws in wb.worksheets:
            # Scan only the leading rows for the header, then stream the data
            # rows: large workbooks must not be materialised in memory.
            columns, data_rows, header_row = _scan_sheet_header(ws, field_index)
            if columns is None:
                continue
            matched = True
            col_positions = {
                field: positions[0][1]
                for field, positions in columns.items()
                if positions
            }
            for offset, row in enumerate(data_rows):
                requirement = self._extract_row(row, columns, config)
                if requirement is not None:
                    requirements.append(requirement)
                    self.requirement_locations.append(
                        {
                            "sheet": ws.title,
                            "row": header_row + 1 + offset,
                            "header_row": header_row,
                            "columns": col_positions,
                        }
                    )

        return matched, requirements

    def _extract_row(
        self,
        row: Sequence[Any],
        columns: Mapping[str, list[tuple[int, int]]],
        config,
    ) -> HLRRequirement | None:
        """Build one requirement from a data row; None = skip the row."""
        requirement_id = _single_column_value(row, columns, "id")
        content = _first_non_empty_value(row, columns, "content")

        # Headings/blank rows have no requirement id; rows without body text
        # are not requirements either.  This is the same skip rule the legacy
        # layout used.
        if not requirement_id or not content:
            return None
        if _is_filtered_non_requirement(row, columns, config):
            return None

        return HLRRequirement(
            requirement_id=requirement_id,
            content=content,
            object_type=_first_non_empty_value(row, columns, "object_type"),
            is_derived=_first_non_empty_value(row, columns, "is_derived"),
            rationale=_first_non_empty_value(row, columns, "rationale"),
            is_safety_related=_first_non_empty_value(
                row, columns, "is_safety_related"
            ),
            verification_method=_first_non_empty_value(
                row, columns, "verification_method"
            ),
            implementation_method=_first_non_empty_value(
                row, columns, "implementation"
            ),
            source_file=self.source_name,
            code=_first_non_empty_value(row, columns, "code"),
            source=_first_non_empty_value(row, columns, "source"),
            covered_ids=_first_non_empty_value(row, columns, "covered_ids"),
            notes=_first_non_empty_value(row, columns, "notes"),
            input_data=_first_non_empty_value(row, columns, "input_data"),
            output_data=_first_non_empty_value(row, columns, "output_data"),
        )

    def _is_xlsx_native(self) -> bool:
        """True for profiles whose native HLR driver is Excel (e.g. RPDU)."""
        driver = getattr(
            getattr(self.profile, "hlr_parser_driver", None), "driver", "docx"
        )
        return str(driver).strip().lower() == "xlsx"

    def _header_mismatch_message(self, config) -> str:
        id_aliases = "、".join(config.field_map.get("id", ())) or "id"
        content_aliases = "、".join(config.field_map.get("content", ())) or "content"
        return (
            f"无法识别 Excel 需求表（{self.source_name}）：表头未匹配到 "
            f"需求编号或需求正文对应的列。"
            f"当前系统类型的 id 别名：{id_aliases}；"
            f"content 别名：{content_aliases}。"
            "请选择正确的系统类型，或在「解析规则」中配置自定义表格样式。"
        )

    # ------------------------------------------------------------------
    # Legacy RPDU layout (unchanged)
    # ------------------------------------------------------------------

    def _parse_legacy(self, wb) -> list[HLRRequirement]:
        """Fixed A/B/C columns from row 3 — pre-header-driven behaviour."""
        ws = wb[wb.sheetnames[0]]
        requirements: list[HLRRequirement] = []

        for row_number, row in enumerate(
            ws.iter_rows(
                min_row=_DATA_START_ROW, max_row=ws.max_row, values_only=True
            ),
            start=_DATA_START_ROW,
        ):
            requirement_id = (
                _cell_str(row[_COL_REQUIREMENT_ID])
                if len(row) > _COL_REQUIREMENT_ID else ""
            )
            content = (
                _cell_str(row[_COL_CONTENT])
                if len(row) > _COL_CONTENT else ""
            )
            module_name = (
                _cell_str(row[_COL_MODULE_NAME])
                if len(row) > _COL_MODULE_NAME else ""
            )

            # Skip empty rows (no requirement_id or no content).
            if not requirement_id or not content:
                continue

            requirements.append(
                HLRRequirement(
                    requirement_id=requirement_id,
                    content=content,
                    object_type="",
                    is_derived="",
                    rationale="",
                    is_safety_related="",
                    verification_method="",
                    implementation_method=module_name,
                    source_file=self.source_name,
                )
            )
            self.requirement_locations.append(
                {
                    "sheet": ws.title,
                    "row": row_number,
                    "header_row": 2,
                    "columns": {
                        "id": _COL_REQUIREMENT_ID,
                        "implementation": _COL_MODULE_NAME,
                        "content": _COL_CONTENT,
                    },
                }
            )

        return requirements

# -*- coding: utf-8 -*-
"""Pure table evidence kernel (ADR-014 step 1).

This module is a policy-free fact layer over an already extracted table block.
It profiles every column, resolves merged-cell ownership, normalises logical
rows (placeholder / repeated-header / exact-duplicate governance) and projects
owned cells into field assertions.  It never decides whether a row is
"inherited" or whether it matches a requirement; those decisions belong to the
inheritance policy layered on top.

Only generic, shared rules are used:

* layout and header metadata come from ``scope._cells_for_block`` /
  ``scope._header_infos`` / ``scope._abs_row`` / ``scope._row_key_for`` and
  locators follow ``scope._assertion_locator``;
* structural roles come from ``inherited_scope.strict_header_role``;
* canonical attribute names come from the shared ``ATTR_KEYWORDS`` aliases via
  ``_header_infos``; unknown headers keep their raw text as ``attribute``.

No header, signal, message, system or business term is hard-coded here.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .inherited_scope import (
    _ERROR_VALUES,
    _header_relative_indices,
    _normalize_cell_ref,
    _row_tuple,
    _unknown_ranges,
    strict_header_role,
)
from .scope import (
    SelectedRow,
    _abs_row,
    _assertion_locator,
    _cells_for_block,
    _header_index,
    _header_infos,
    _parse_cell_coord,
    _row_key_for,
    _unit_from_notes,
)

_WHITESPACE_RE = re.compile(r"\s+")
_SUPPORTED_KINDS = frozenset({"table", "sheet_region"})
_LABEL_ROLES = ("signal", "parameter", "label")
# Generous upper bound for one A1 coordinate token (column letters + row
# digits).  Real spreadsheet references are far shorter; the bound rejects
# pathological strings before any unbounded integer conversion.
_MAX_CELL_REF_LEN = 16

#: Non-degrading governance diagnostic: adjacent identical physical rows were
#: collapsed into one logical row.  ``row_keys`` lists every physical row key
#: of the logical row in physical order (kept key first).
DUPLICATE_ROWS_COLLAPSED = "INHERITED_DUPLICATE_ROWS_COLLAPSED"

__all__ = [
    "ColumnSpec",
    "LogicalRow",
    "TableSnapshot",
    "DUPLICATE_ROWS_COLLAPSED",
    "normalize_key",
    "snapshot_table",
    "row_fields",
]


@dataclass(frozen=True)
class ColumnSpec:
    """Profile of one grid column (including unnamed/blank-header columns)."""

    rel_col: int
    header_text: str
    header_key: str
    attribute: str
    column_key: str
    role: str
    canonical: str
    unit: str
    header_cell: str
    header_row: int
    col_letter: str
    abs_col: int


@dataclass
class LogicalRow:
    """One business row after merge ownership and duplicate governance.

    ``cells`` holds the row's effective values: cells owned by the row carry
    their own text; a covered cell of a vertically merged identity/qualifier
    column is filled from its anchor above and listed in
    ``merged_identity_cols`` (it stays outside ``owned_cols`` and therefore is
    never projected as an independent assertion).  Covered cells of other
    columns stay empty.

    ``row_keys`` lists all physical row keys folded into this logical row
    (always at least the kept ``row_key`` at ``rel_index``).
    """

    rel_index: int
    row_key: str
    row_keys: list[str]
    identity: dict[str, str]
    labels: list[str]
    role_values: dict[str, list[str]]
    cells: list[str]
    owned_cols: frozenset[int]
    merged_identity_cols: frozenset[int]


@dataclass
class TableSnapshot:
    doc_id: str
    columns: list[ColumnSpec]
    rows: list[LogicalRow]
    diagnostics: list[dict[str, Any]] = field(default_factory=list)


def normalize_key(value: Any) -> str:
    """Generic header key: NFKC, whitespace removed, case-folded."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    return _WHITESPACE_RE.sub("", text).casefold()


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _usable_cell_value(value: str) -> bool:
    """False for empty, formula (leading ``=``) and spreadsheet error values."""
    if not value:
        return False
    if value.startswith("="):
        return False
    if value.upper() in _ERROR_VALUES:
        return False
    return True


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _column_spec(block: dict[str, Any], info: dict[str, Any], fallback_rel: int) -> ColumnSpec:
    rel_col = info.get("rel_col")
    if not _is_int(rel_col):
        rel_col = fallback_rel
    header_text = str(info.get("header_text") or "")
    header_key = normalize_key(header_text)
    canonical = str(info.get("canonical") or "")
    attribute = canonical or header_text.strip()
    column_key = f"{header_key or 'unnamed'}#{rel_col + 1}"
    role = strict_header_role(header_text, info.get("role"))
    try:
        notes_unit = _unit_from_notes(block, attribute, header_text)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        notes_unit = ""
    unit = notes_unit or str(info.get("unit") or "")
    header_row = info.get("header_row")
    if not _is_int(header_row):
        header_row = 1
    abs_col = info.get("abs_col")
    if not _is_int(abs_col):
        abs_col = rel_col + 1
    return ColumnSpec(
        rel_col=rel_col,
        header_text=header_text,
        header_key=header_key,
        attribute=attribute,
        column_key=column_key,
        role=role,
        canonical=canonical,
        unit=unit,
        header_cell=str(info.get("header_cell") or ""),
        header_row=header_row,
        col_letter=str(info.get("col_letter") or ""),
        abs_col=abs_col,
    )


def _parse_cell_ref(text: str) -> tuple[int, int] | None:
    """Bounded A1 coordinate parser; oversized/malformed refs yield ``None``."""
    ref = text.strip()
    if not ref or len(ref) > _MAX_CELL_REF_LEN:
        return None
    try:
        row, col = _parse_cell_coord(ref)
    except (OverflowError, ValueError):
        return None
    if row is None or col is None or row < 1 or col < 1:
        return None
    return row, col


def _parse_merged_range(value: Any) -> tuple[int, int, int, int] | None:
    """Parse an A1-style merged range into absolute ``(r1, c1, r2, c2)``.

    Malformed entries (wrong type, oversized coordinates, bad syntax) yield
    ``None`` and are ignored by the caller; this function never raises.
    """
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).replace("$", "").strip()
    if not text or ":" not in text:
        return None
    parts = text.split(":")
    if len(parts) != 2:
        return None
    first = _parse_cell_ref(parts[0])
    second = _parse_cell_ref(parts[1])
    if first is None or second is None:
        return None
    r1, c1 = first
    r2, c2 = second
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def snapshot_table(block: dict[str, Any]) -> TableSnapshot | None:
    """Build a :class:`TableSnapshot` for a table-like block.

    Returns ``None`` when the input is not a usable table (wrong kind, missing
    rows, unnamed sheet region, no headed column) or when malformed numeric
    block metadata cannot be interpreted safely.  A table with headers but no
    data rows yields a snapshot with ``rows == []``.  Malformed merged ranges
    are ignored individually; they never raise or discard the whole table.
    """
    try:
        return _snapshot_table(block)
    except (
        AttributeError,
        IndexError,
        KeyError,
        OverflowError,
        TypeError,
        ValueError,
        ZeroDivisionError,
    ):
        return None


def _snapshot_table(block: dict[str, Any]) -> TableSnapshot | None:
    """Implementation of :func:`snapshot_table` (see the public wrapper)."""
    if not isinstance(block, dict):
        return None
    kind = block.get("kind")
    if kind not in _SUPPORTED_KINDS:
        return None
    raw_rows = block.get("rows")
    if not isinstance(raw_rows, (list, tuple)) or not raw_rows:
        return None
    if any(not isinstance(row, (list, tuple)) for row in raw_rows):
        return None
    if kind == "sheet_region":
        sheet = block.get("sheet")
        if not isinstance(sheet, str) or not sheet.strip():
            return None
    try:
        raw_cells, _row_start, _col_start, header_abs = _cells_for_block(block)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        return None
    if not raw_cells:
        return None
    grid = [[_cell_text(cell) for cell in row] for row in raw_cells]
    work_block: dict[str, Any] = dict(block)
    work_block["rows"] = grid

    try:
        infos = _header_infos(work_block)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        return None
    if not infos:
        return None
    columns = [_column_spec(work_block, info, idx) for idx, info in enumerate(infos)]
    if not any(col.header_text.strip() for col in columns):
        return None
    doc_id = str(work_block.get("doc_id") or "")
    ncols = len(columns)
    nrows = len(grid)
    # Pad ragged rows to the grid width (ncols is the widest row length).
    grid = [row[:ncols] + [""] * max(0, ncols - len(row)) for row in grid]

    abs_rows: list[int] = []
    for rel in range(nrows):
        try:
            abs_rows.append(int(_abs_row(work_block, rel)))
        except (IndexError, OverflowError, TypeError, ValueError):
            abs_rows.append(rel + 1)

    # Effective-value grid: formula, error and unknown cells are treated as
    # empty before any governance, identity, label, placeholder or duplicate
    # decision.  Raw grid text stays available for header-row comparison.
    unknown_refs = (
        _unknown_ranges(work_block) if kind == "sheet_region" else set()
    )
    valid_grid: list[list[str]] = []
    for rel in range(nrows):
        abs_row = abs_rows[rel]
        valid_row: list[str] = []
        for c in range(ncols):
            value = grid[rel][c]
            if not _usable_cell_value(value):
                valid_row.append("")
                continue
            if kind == "sheet_region":
                cell_ref = _normalize_cell_ref(
                    f"{columns[c].col_letter}{abs_row}"
                )
                if not cell_ref or cell_ref in unknown_refs:
                    valid_row.append("")
                    continue
            valid_row.append(value)
        valid_grid.append(valid_row)

    try:
        header_idx = _header_index(work_block, grid, header_abs)
    except (OverflowError, TypeError, ValueError):
        header_idx = 0
    if not _is_int(header_idx) or header_idx < 0 or header_idx >= nrows:
        header_idx = 0
    header_indices = [
        i
        for i in _header_relative_indices(work_block, grid, header_idx)
        if _is_int(i) and 0 <= i < nrows
    ]
    if header_idx not in header_indices:
        header_indices = sorted(set(header_indices) | {header_idx})
    header_end = max(header_indices)
    header_tuples = {_row_tuple(grid[i]) for i in header_indices}
    header_tuples.discard(())

    # --- merged ranges: clip absolute rectangles to the block, then map ----
    # Extractors may report a merged range that extends past the current block
    # (e.g. block A1:B4 with merged range A3:D3).  Only the part intersecting
    # this block's actual row/column coordinates is used; the intersection's
    # top-left cell is the anchor inside the block.
    ranges: list[tuple[int, int, int, int]] = []
    raw_merged = block.get("merged_ranges")
    if isinstance(raw_merged, (list, tuple)):
        for item in raw_merged:
            parsed = _parse_merged_range(item)
            if parsed is None:
                continue
            r1_abs, c1_abs, r2_abs, c2_abs = parsed
            row_rels = [
                rel
                for rel, abs_row in enumerate(abs_rows)
                if r1_abs <= abs_row <= r2_abs
            ]
            col_rels = [
                col.rel_col
                for col in columns
                if c1_abs <= col.abs_col <= c2_abs
            ]
            if not row_rels or not col_rels:
                continue
            r1, r2 = min(row_rels), max(row_rels)
            c1, c2 = min(col_rels), max(col_rels)
            if r1 == r2 and c1 == c2:
                continue
            ranges.append((r1, c1, r2, c2))

    # Only the top-left anchor owns a merged value; every other covered grid
    # position is recorded with its anchor.  A horizontally spanning range that
    # covers the full grid width marks a banner row at its anchor.
    covered: dict[tuple[int, int], tuple[int, int]] = {}
    banner_rows: set[int] = set()
    for r1, c1, r2, c2 in ranges:
        if c1 <= 0 and c2 >= ncols - 1 and c2 > c1:
            banner_rows.add(r1)
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if r == r1 and c == c1:
                    continue
                covered.setdefault((r, c), (r1, c1))

    # --- logical rows ------------------------------------------------------
    rows: list[LogicalRow] = []
    last_rel: int | None = None
    last_tuple: tuple[str, ...] | None = None
    last_logical: LogicalRow | None = None
    # Physical rows rejected by row governance (repeated header, blank /
    # invalid only, banner, no usable owned value, uniform placeholder).  They
    # are not business rows and must never act as merge anchors for later rows.
    skipped_rows: set[int] = set()

    for rel in range(header_end + 1, nrows):
        raw = grid[rel]
        raw_tuple = _row_tuple(raw)
        if raw_tuple in header_tuples:
            skipped_rows.add(rel)
            continue  # repeated header row (structural exact copy)
        valid = valid_grid[rel]
        valid_tuple = _row_tuple(valid)
        if not valid_tuple:
            skipped_rows.add(rel)
            continue  # blank row, or only formula/error/unknown cells
        if rel in banner_rows:
            skipped_rows.add(rel)
            continue  # full-width merged banner / section row

        owned = frozenset(c for c in range(ncols) if (rel, c) not in covered)
        owned_values = [
            valid[c] for c in range(ncols) if c in owned and valid[c]
        ]
        if not owned_values:
            skipped_rows.add(rel)
            continue  # no usable owned value (blank/covered/invalid only)
        # Uniform placeholder/marker row over usable owned values: at least
        # two non-empty cells all carrying the same text.  A single value, or
        # the same value in only one column across many rows, keeps the row.
        if len(owned_values) >= 2 and len(set(owned_values)) == 1:
            skipped_rows.add(rel)
            continue

        cells = [valid[c] if c in owned else "" for c in range(ncols)]
        merged_identity: set[int] = set()
        for c in range(ncols):
            if c in owned or not columns[c].role:
                continue
            anchor = covered.get((rel, c))
            if anchor is None:
                continue
            ar, ac = anchor
            # Only a pure vertical merge whose anchor is an earlier, kept
            # business data row propagates a usable identity/qualifier value
            # downwards.  Governance-skipped rows are never trusted anchors.
            if ac != c or ar >= rel or ar <= header_end or ar in skipped_rows:
                continue
            anchor_value = valid_grid[ar][c] if c < len(valid_grid[ar]) else ""
            if anchor_value:
                cells[c] = anchor_value
                merged_identity.add(c)

        effective_tuple = _row_tuple(cells)
        if (
            rows
            and last_logical is not None
            and last_rel is not None
            and last_tuple is not None
            and rel == last_rel + 1
            and effective_tuple == last_tuple
        ):
            # Exact duplicate of the immediately preceding physical row.
            last_logical.row_keys.append(_row_key_for(work_block, rel))
            last_rel = rel
            continue

        role_values: dict[str, list[str]] = {}
        for col in columns:
            if col.role:
                role_values.setdefault(col.role, []).append(cells[col.rel_col])
        identity: dict[str, str] = {}
        for role, role_cells in role_values.items():
            first = next((value for value in role_cells if value), "")
            if first:
                identity[role] = first
        labels: list[str] = []
        for role in _LABEL_ROLES:
            for value in role_values.get(role, ()):
                if value and value not in labels:
                    labels.append(value)

        row_key = _row_key_for(work_block, rel)
        logical = LogicalRow(
            rel_index=rel,
            row_key=row_key,
            row_keys=[row_key],
            identity=identity,
            labels=labels,
            role_values=role_values,
            cells=cells,
            owned_cols=owned,
            merged_identity_cols=frozenset(merged_identity),
        )
        rows.append(logical)
        last_logical = logical
        last_rel = rel
        last_tuple = effective_tuple

    diagnostics: list[dict[str, Any]] = [
        {"code": DUPLICATE_ROWS_COLLAPSED, "row_keys": list(row.row_keys)}
        for row in rows
        if len(row.row_keys) > 1
    ]
    snapshot = TableSnapshot(
        doc_id=doc_id,
        columns=columns,
        rows=rows,
        diagnostics=diagnostics,
    )
    # Private back-reference used only to build locators with the shared
    # ``scope._assertion_locator`` convention.  It is intentionally not a
    # dataclass field so the public snapshot shape stays minimal.
    snapshot._block = work_block  # type: ignore[attr-defined]
    return snapshot


def _locator_col(col: ColumnSpec) -> dict[str, Any]:
    return {
        "rel_col": col.rel_col,
        "col_letter": col.col_letter,
        "header_cell": col.header_cell,
        "header_row": col.header_row,
    }


def row_fields(snapshot: TableSnapshot, row: LogicalRow) -> list[dict[str, Any]]:
    """Project the owned, valid cells of ``row`` into field dictionaries.

    Only columns owned by this physical row are projected: merged continuations
    never produce an independent assertion.  Unheaded/blank-header columns,
    empty cells, formulas (leading ``=``), spreadsheet error values and cells
    flagged in ``unknown_cells`` are skipped.  Values are kept verbatim apart
    from outer whitespace; composite text is never split.  Every returned
    dictionary has exactly the keys ``attribute``, ``header``, ``column_key``,
    ``raw_value``, ``unit`` and ``locator``.
    """
    block = getattr(snapshot, "_block", None)
    if not isinstance(block, dict):
        block = {}
    doc_id = snapshot.doc_id or str(block.get("doc_id") or "")
    kind = block.get("kind")
    unknown = _unknown_ranges(block) if kind == "sheet_region" else set()
    out: list[dict[str, Any]] = []
    for col in snapshot.columns:
        rel = col.rel_col
        if rel not in row.owned_cols:
            continue
        if not col.header_text.strip():
            continue
        if rel < 0 or rel >= len(row.cells):
            continue
        raw_value = row.cells[rel].strip()
        if not _usable_cell_value(raw_value):
            continue
        selected_row = SelectedRow(
            rel_index=row.rel_index,
            physical_row=row.rel_index + 1,
            cells=list(row.cells),
            row_key=row.row_key,
            identity=dict(row.identity),
        )
        locator = _assertion_locator(block, selected_row, _locator_col(col), doc_id)
        if kind == "sheet_region":
            range_key = _normalize_cell_ref(locator.get("range"))
            if not range_key or range_key in unknown:
                continue
        out.append(
            {
                "attribute": col.attribute,
                "header": col.header_text,
                "column_key": col.column_key,
                "raw_value": raw_value,
                "unit": col.unit,
                "locator": locator,
            }
        )
    return out

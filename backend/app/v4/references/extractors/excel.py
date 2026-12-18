# -*- coding: utf-8 -*-
"""Excel (.xlsx) content block extraction on an already-opened Workbook."""
from __future__ import annotations

import re
from typing import Any

from . import ExtractedDocument

_UNIT_RE = re.compile(r"[（(]\s*([^（）()]+?)\s*[）)]\s*$")
_UNIT_MAP = {
    "ms": "ms",
    "毫秒": "ms",
    "msec": "ms",
    "s": "s",
    "秒": "s",
    "sec": "s",
    "bit": "bit",
    "bits": "bit",
    "位": "bit",
    "比特": "bit",
    "hz": "Hz",
    "赫兹": "Hz",
    "%": "%",
    "百分比": "%",
}


def _col_letter(col_idx: int) -> str:
    n = col_idx
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cell_ref(row: int, col: int) -> str:
    return f"{_col_letter(col)}{row}"


def _range_ref(r1: int, c1: int, r2: int, c2: int) -> str:
    return f"{_cell_ref(r1, c1)}:{_cell_ref(r2, c2)}"


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_header_unit(header_text: str) -> str:
    m = _UNIT_RE.search(header_text or "")
    if not m:
        return ""
    raw = m.group(1).strip()
    return _UNIT_MAP.get(raw.lower(), _UNIT_MAP.get(raw, raw))


def _group_consecutive(nums: list[int]) -> list[tuple[int, int]]:
    if not nums:
        return []
    values = sorted(set(nums))
    groups: list[tuple[int, int]] = []
    start = prev = values[0]
    for n in values[1:]:
        if n == prev + 1:
            prev = n
            continue
        groups.append((start, prev))
        start = prev = n
    groups.append((start, prev))
    return groups


class ExcelExtractor:
    """Extract all sheets (including non-requirement sheets) as sheet regions."""

    def __init__(self, workbook, doc_id: str, formula_unknown: dict[str, set[str]] | None = None):
        self.workbook = workbook
        self.doc_id = doc_id
        self.formula_unknown = formula_unknown or {}

    def extract(self) -> ExtractedDocument:
        blocks: list[dict] = []
        order = 0
        sheets_meta: list[dict] = []
        for sheet_index, ws in enumerate(self.workbook.worksheets):
            sheets_meta.append({"name": ws.title, "index": sheet_index})
            texts: dict[tuple[int, int], str] = {}
            max_row = ws.max_row or 0
            max_col = ws.max_column or 0
            for r in range(1, max_row + 1):
                for c in range(1, max_col + 1):
                    value = _to_text(ws.cell(row=r, column=c).value)
                    if value:
                        texts[(r, c)] = value
            if not texts:
                continue
            active_cells = set(texts.keys())
            for coord in self.formula_unknown.get(ws.title, set()):
                frow, fcol = self._parse_coord(coord)
                if frow is not None and fcol is not None:
                    active_cells.add((frow, fcol))
            active_rows = sorted({r for r, _ in active_cells})
            row_bands = _group_consecutive(active_rows)
            region_no = 0
            for band_start, band_end in row_bands:
                cols = sorted(
                    c
                    for r, c in active_cells
                    if band_start <= r <= band_end
                )
                for col_start, col_end in _group_consecutive(cols):
                    region_no += 1
                    block = self._build_region(
                        ws,
                        sheet_index,
                        region_no,
                        band_start,
                        band_end,
                        col_start,
                        col_end,
                        texts,
                    )
                    block["order"] = order
                    blocks.append(block)
                    order += 1
        metadata: dict[str, Any] = {"sheets": sheets_meta}
        if blocks:
            metadata["summary"] = blocks[0].get("text", "")[:200]
        return ExtractedDocument(blocks=blocks, metadata=metadata)

    def _build_region(
        self,
        ws,
        sheet_index: int,
        region_no: int,
        row_start: int,
        row_end: int,
        col_start: int,
        col_end: int,
        texts: dict[tuple[int, int], str],
    ) -> dict:
        rows: list[list[str]] = []
        for r in range(row_start, row_end + 1):
            rows.append(
                [texts.get((r, c), "") for c in range(col_start, col_end + 1)]
            )
        header_rows = self._detect_header_rows(
            row_start, row_end, col_start, col_end, texts
        )
        header_row = header_rows[-1] if header_rows else None
        headers: list[dict] = []
        if header_row is not None:
            for c in range(col_start, col_end + 1):
                header_text = ""
                header_cell_row = header_row
                for hr in reversed(header_rows):
                    candidate = texts.get((hr, c), "")
                    if candidate:
                        header_text = candidate
                        header_cell_row = hr
                        break
                if not header_text:
                    for hr in reversed(header_rows):
                        for cc in range(c, col_start - 1, -1):
                            if texts.get((hr, cc)):
                                header_text = texts[(hr, cc)]
                                header_cell_row = hr
                                break
                        if header_text:
                            break
                headers.append(
                    {
                        "col": c,
                        "col_letter": _col_letter(c),
                        "header_cell": _cell_ref(header_cell_row, c),
                        "header_text": header_text,
                        "unit": parse_header_unit(header_text),
                    }
                )
        merged = self._merged_ranges(ws, row_start, row_end, col_start, col_end)
        unknown: list[str] = []
        for coord in sorted(self.formula_unknown.get(ws.title, set())):
            row, col = self._parse_coord(coord)
            if (
                row is not None
                and col is not None
                and row_start <= row <= row_end
                and col_start <= col <= col_end
            ):
                unknown.append(coord)
        comments: list[dict] = []
        links: list[dict] = []
        for r in range(row_start, row_end + 1):
            for c in range(col_start, col_end + 1):
                cell = ws.cell(row=r, column=c)
                coord = _cell_ref(r, c)
                if cell.comment is not None and cell.comment.text:
                    comments.append({"cell": coord, "text": cell.comment.text})
                hyperlink = getattr(cell, "hyperlink", None)
                if hyperlink is not None:
                    target = getattr(hyperlink, "target", None) or ""
                    location = getattr(hyperlink, "location", None) or ""
                    links.append(
                        {
                            "cell": coord,
                            "target": str(target),
                            "location": str(location),
                        }
                    )
        range_text = _range_ref(row_start, col_start, row_end, col_end)
        block_id = f"{self.doc_id}:S{sheet_index}:R{region_no}"
        text = "\n".join(" | ".join(row) for row in rows)
        return {
            "block_id": block_id,
            "doc_id": self.doc_id,
            "kind": "sheet_region",
            "order": 0,
            "section_path": [ws.title],
            "locator": {
                "doc_id": self.doc_id,
                "kind": "excel_region",
                "sheet": ws.title,
                "sheet_index": sheet_index,
                "range": range_text,
            },
            "text": text,
            "sheet": ws.title,
            "sheet_index": sheet_index,
            "range": range_text,
            "row_start": row_start,
            "col_start": col_start,
            "rows": rows,
            "header_rows": header_rows,
            "headers": headers,
            "merged_ranges": merged,
            "comments": comments,
            "links": links,
            "unknown_cells": unknown,
        }

    @staticmethod
    def _looks_like_header_row(values: list[str]) -> bool:
        if not values:
            return False
        for value in values:
            v = str(value).strip()
            if not v or len(v) > 30:
                return False
            if re.fullmatch(r"-?\d+(?:\.\d+)?", v):
                return False
            if "_" in v or re.fullmatch(r"[A-Za-z]\d*", v):
                return False
        return True

    @classmethod
    def _detect_header_rows(
        cls,
        row_start: int,
        row_end: int,
        col_start: int,
        col_end: int,
        texts: dict[tuple[int, int], str],
    ) -> list[int]:
        candidate_rows: list[int] = []
        for r in range(row_start, min(row_end, row_start + 3) + 1):
            nonempty = [
                texts.get((r, c), "")
                for c in range(col_start, col_end + 1)
                if texts.get((r, c), "")
            ]
            if len(nonempty) >= 2:
                candidate_rows.append(r)
        if not candidate_rows:
            for r in range(row_start, row_end + 1):
                if texts.get((r, col_start)):
                    return [r]
            return []
        header_rows = [candidate_rows[0]]
        for r in candidate_rows[1:]:
            if r != header_rows[-1] + 1 or len(header_rows) >= 3:
                break
            values = [
                texts.get((r, c), "")
                for c in range(col_start, col_end + 1)
                if texts.get((r, c), "")
            ]
            if cls._looks_like_header_row(values):
                header_rows.append(r)
            else:
                break
        return header_rows

    @staticmethod
    def _merged_ranges(ws, row_start: int, row_end: int, col_start: int, col_end: int) -> list[str]:
        out: list[str] = []
        try:
            ranges = list(ws.merged_cells.ranges)
        except Exception:
            ranges = []
        for rng in ranges:
            if (
                rng.max_row < row_start
                or rng.min_row > row_end
                or rng.max_col < col_start
                or rng.min_col > col_end
            ):
                continue
            out.append(str(rng))
        return out

    @staticmethod
    def _parse_coord(coord: str) -> tuple[int | None, int | None]:
        m = re.match(r"^([A-Za-z]+)(\d+)$", coord or "")
        if not m:
            return None, None
        letters, row_s = m.group(1).upper(), m.group(2)
        col = 0
        for ch in letters:
            col = col * 26 + (ord(ch) - 64)
        return int(row_s), col

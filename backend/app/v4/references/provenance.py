# -*- coding: utf-8 -*-
"""Build anchor records linking each HLR requirement back to source location."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import AnchorRecord


def _col_letter(col_idx: int) -> str:
    """0-based column index -> Excel letters."""
    n = col_idx + 1
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def build_anchors(
    hlr_out,
    locations: list[dict],
    pre_hook_contents: list[str],
    blocks: list[dict],
) -> list[dict]:
    table_blocks = {
        b.get("table_index"): b
        for b in blocks
        if b.get("kind") == "table" and b.get("doc_id") == "main"
    }
    region_blocks = [
        b
        for b in blocks
        if b.get("kind") == "sheet_region" and b.get("doc_id") == "main"
    ]
    anchors: list[dict] = []
    for idx, req in enumerate(hlr_out.requirements):
        req_key = f"main:{idx}"
        loc = locations[idx] if idx < len(locations) else {}
        raw = (
            pre_hook_contents[idx]
            if idx < len(pre_hook_contents)
            else getattr(req, "content", "")
        )
        if "table_index" in loc:
            tb = table_blocks.get(loc.get("table_index"))
            locator: dict[str, Any] = {
                "doc_id": "main",
                "format": "docx",
                "kind": "word_requirement",
                "table_index": loc.get("table_index"),
                "table_block_id": tb.get("block_id") if tb else "",
                "block_id": tb.get("block_id") if tb else "",
                "order": tb.get("order") if tb else None,
                "row": int(loc.get("row_index", 0)) + 1,
                "field_rows": {
                    k: int(v) + 1 for k, v in (loc.get("field_rows") or {}).items()
                },
                "section_path": list(tb.get("section_path", [])) if tb else [],
            }
        elif "sheet" in loc:
            sheet = loc.get("sheet")
            row = loc.get("row")
            columns = loc.get("columns") or {}
            block_id = ""
            for b in region_blocks:
                if b.get("sheet") != sheet:
                    continue
                row_start = b.get("row_start", 0)
                row_end = row_start + len(b.get("rows", [])) - 1
                if row_start <= row <= row_end:
                    block_id = b.get("block_id", "")
                    break
            id_col = columns.get("id")
            content_col = columns.get("content")
            locator = {
                "doc_id": "main",
                "format": "xlsx",
                "kind": "excel_requirement",
                "sheet": sheet,
                "row": row,
                "header_row": loc.get("header_row"),
                "columns": dict(columns),
                "id_cell": (
                    f"{_col_letter(id_col)}{row}" if isinstance(id_col, int) else ""
                ),
                "content_cell": (
                    f"{_col_letter(content_col)}{row}"
                    if isinstance(content_col, int)
                    else ""
                ),
                "block_id": block_id,
            }
        else:
            locator = {
                "doc_id": "main",
                "format": Path(str(getattr(hlr_out, "source_file", ""))).suffix.lstrip("."),
                "kind": "unknown",
            }
        anchors.append(
            AnchorRecord(
                req_key=req_key,
                hlr_id=getattr(req, "requirement_id", ""),
                ordinal=idx,
                raw_content=raw,
                locator=locator,
            ).to_dict()
        )
    return anchors

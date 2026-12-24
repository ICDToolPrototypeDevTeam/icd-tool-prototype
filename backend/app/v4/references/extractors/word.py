# -*- coding: utf-8 -*-
"""Word (.docx) content block extraction on an already-opened Document."""
from __future__ import annotations

import re
from typing import Any

from docx.oxml.ns import qn

from app.v4.parsers.hlr_word_parser import _cell_text

from . import ExtractedDocument

_HEADING_STYLE_RE = re.compile(r"(?:heading|标题)\s*(\d+)", re.IGNORECASE)
_CAPTION_RE = re.compile(r"^\s*表\s*(\d+(?:[-.．]\d+)*)")
_REF_INSTR_RE = re.compile(r"\b(?:REF|PAGEREF)\s+([^\s\\]+)", re.IGNORECASE)
_RID_ATTR = qn("r:id")
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _local(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _col_letter(col_idx: int) -> str:
    """1-based column index -> Excel letters."""
    n = col_idx
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cell_ref(row_1based: int, col_1based: int) -> str:
    return f"{_col_letter(col_1based)}{row_1based}"


def _range_ref(r1: int, c1: int, r2: int, c2: int) -> str:
    return f"{_cell_ref(r1, c1)}:{_cell_ref(r2, c2)}"


class WordExtractor:
    """Extract ordered headings, paragraphs, tables and nested tables."""

    def __init__(self, document, doc_id: str) -> None:
        self.document = document
        self.doc_id = doc_id

    def extract(self) -> ExtractedDocument:
        blocks: list[dict] = []
        order = 0
        section_stack: list[tuple[int, str]] = []
        recent_paragraphs: list[str] = []
        table_index = 0
        paragraph_index = 0

        body = self.document.element.body
        top_tables = self.document.tables
        for child in body.iterchildren():
            tag = _local(child.tag)
            if tag == "p":
                from docx.text.paragraph import Paragraph

                para = Paragraph(child, self.document)
                text = (para.text or "").strip()
                if not text:
                    continue
                paragraph_index += 1
                style_name = ""
                try:
                    style_name = para.style.name if para.style is not None else ""
                except Exception:
                    style_name = ""
                m_head = _HEADING_STYLE_RE.search(style_name) or _HEADING_STYLE_RE.search(text)
                if m_head:
                    level = int(m_head.group(1))
                    while section_stack and section_stack[-1][0] >= level:
                        section_stack.pop()
                    section_stack.append((level, text))
                    recent_paragraphs = []
                section_path = [t for _, t in section_stack]
                bookmarks, links = self._collect_links_and_bookmarks(
                    child, self.document
                )
                block = {
                    "block_id": f"{self.doc_id}:P{paragraph_index}",
                    "doc_id": self.doc_id,
                    "kind": "heading" if m_head else "paragraph",
                    "order": order,
                    "section_path": list(section_path),
                    "locator": {
                        "doc_id": self.doc_id,
                        "kind": "word_paragraph",
                        "paragraph_index": paragraph_index,
                    },
                    "text": text,
                }
                if m_head:
                    block["level"] = int(m_head.group(1))
                if bookmarks:
                    block["bookmarks"] = bookmarks
                if links:
                    block["links"] = links
                blocks.append(block)
                order += 1
                if not m_head:
                    recent_paragraphs.append(text)
                    recent_paragraphs = recent_paragraphs[-3:]
            elif tag == "tbl":
                if table_index >= len(top_tables):
                    continue
                table = top_tables[table_index]
                section_path = [t for _, t in section_stack]
                caption = ""
                table_number = ""
                notes: list[str] = []
                for p_text in reversed(recent_paragraphs):
                    cm = _CAPTION_RE.match(p_text)
                    if cm and not table_number:
                        caption = p_text
                        table_number = cm.group(1)
                    elif p_text not in notes:
                        notes.append(p_text)
                notes.reverse()
                block_id = f"{self.doc_id}:T{table_index}"
                rows = self._table_rows(table)
                merged = self._merged_ranges(table)
                nested_blocks: list[dict] = []
                seen_nested: set[int] = set()
                nested_counter = 0
                for r in range(len(table.rows)):
                    for c in range(len(table.columns)):
                        try:
                            cell = table.cell(r, c)
                        except (IndexError, AttributeError):
                            continue
                        try:
                            cell_tables = list(cell.tables)
                        except Exception:
                            cell_tables = []
                        for inner in cell_tables:
                            ident = id(inner._tbl)
                            if ident in seen_nested:
                                continue
                            seen_nested.add(ident)
                            nested_counter += 1
                            nested_block_id = (
                                f"{block_id}:N{nested_counter}"
                            )
                            inner_rows = self._table_rows(inner)
                            nested_blocks.append(
                                {
                                    "block_id": nested_block_id,
                                    "doc_id": self.doc_id,
                                    "kind": "nested_table",
                                    "order": order,
                                    "sub_order": nested_counter,
                                    "parent_block_id": block_id,
                                    "parent_cell": {"row": r + 1, "col": c + 1},
                                    "section_path": list(section_path),
                                    "locator": {
                                        "doc_id": self.doc_id,
                                        "kind": "word_nested_table",
                                        "table_index": table_index,
                                        "row": r + 1,
                                        "col": c + 1,
                                        "nested_index": nested_counter,
                                    },
                                    "text": "\n".join(
                                        " | ".join(row) for row in inner_rows
                                    ),
                                    "rows": inner_rows,
                                }
                            )
                t_bookmarks, t_links = self._collect_links_and_bookmarks(
                    table._tbl, self.document
                )
                block = {
                    "block_id": block_id,
                    "doc_id": self.doc_id,
                    "kind": "table",
                    "order": order,
                    "section_path": list(section_path),
                    "locator": {
                        "doc_id": self.doc_id,
                        "kind": "word_table",
                        "table_index": table_index,
                        "block_id": block_id,
                    },
                    "text": "\n".join(" | ".join(row) for row in rows),
                    "table_index": table_index,
                    "table_number": table_number,
                    "caption": caption,
                    "rows": rows,
                    "merged_ranges": merged,
                    "header_rows": [1] if rows else [],
                    "notes": notes,
                }
                if nested_blocks:
                    block["nested_table_ids"] = [
                        nb["block_id"] for nb in nested_blocks
                    ]
                if t_bookmarks:
                    block["bookmarks"] = t_bookmarks
                if t_links:
                    block["links"] = t_links
                blocks.append(block)
                blocks.extend(nested_blocks)
                table_index += 1
                order += 1
                recent_paragraphs = []

        metadata: dict[str, Any] = {}
        first_text = next(
            (b["text"] for b in blocks if b.get("text")), ""
        )
        metadata["summary"] = first_text[:200]
        metadata["block_count"] = len(blocks)
        return ExtractedDocument(blocks=blocks, metadata=metadata)

    def _table_rows(self, table) -> list[list[str]]:
        rows: list[list[str]] = []
        nrows = len(table.rows)
        ncols = len(table.columns)
        for r in range(nrows):
            row = [_cell_text(table, r, c) for c in range(ncols)]
            rows.append(row)
        return rows

    def _merged_ranges(self, table) -> list[str]:
        coords: dict[int, list[tuple[int, int]]] = {}
        keepalive: list[object] = []
        for r in range(len(table.rows)):
            for c in range(len(table.columns)):
                try:
                    tc = table.cell(r, c)._tc
                except (IndexError, AttributeError):
                    continue
                keepalive.append(tc)
                coords.setdefault(id(tc), []).append((r + 1, c + 1))
        merged: list[str] = []
        for points in coords.values():
            if len(points) <= 1:
                continue
            rs = [p[0] for p in points]
            cs = [p[1] for p in points]
            merged.append(_range_ref(min(rs), min(cs), max(rs), max(cs)))
        return merged

    def _collect_links_and_bookmarks(self, element, document):
        bookmarks: list[str] = []
        links: list[dict] = []
        for bm in element.iter(qn("w:bookmarkStart")):
            name = bm.get(qn("w:name"))
            if name:
                bookmarks.append(name)
        rels = getattr(document.part, "rels", {})
        for hl in element.iter(qn("w:hyperlink")):
            rid = hl.get(_RID_ATTR)
            target = ""
            if rid and rid in rels:
                target = getattr(rels[rid], "target_ref", "") or ""
            anchor = hl.get(qn("w:anchor")) or ""
            text = "".join(t.text or "" for t in hl.iter(qn("w:t")))
            links.append(
                {
                    "kind": "hyperlink",
                    "text": text,
                    "target": target,
                    "anchor": anchor,
                }
            )
        for fld in element.iter(qn("w:fldSimple")):
            instr = fld.get(qn("w:instr")) or ""
            m = _REF_INSTR_RE.search(instr)
            if m:
                links.append(
                    {
                        "kind": "ref",
                        "text": "".join(
                            t.text or "" for t in fld.iter(qn("w:t"))
                        ),
                        "target": m.group(1),
                        "anchor": "",
                    }
                )
        instr_texts = [t.text or "" for t in element.iter(qn("w:instrText"))]
        if instr_texts:
            combined = "".join(instr_texts)
            for m in _REF_INSTR_RE.finditer(combined):
                already = any(
                    l.get("kind") == "ref" and l.get("target") == m.group(1)
                    for l in links
                )
                if not already:
                    links.append(
                        {
                            "kind": "ref",
                            "text": "",
                            "target": m.group(1),
                            "anchor": "",
                        }
                    )
        return bookmarks, links

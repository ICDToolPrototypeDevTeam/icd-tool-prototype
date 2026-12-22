# -*- coding: utf-8 -*-
"""Index over the reference bundle for deterministic target lookup."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TargetCandidate:
    doc_id: str
    kind: str
    locator: dict[str, Any] = field(default_factory=dict)
    blocks: list[dict] = field(default_factory=list)
    block: dict | None = None
    text: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "")).casefold()


_TABLE_TITLE_PREFIX_RE = re.compile(r"^表\s*\d+(?:[-.．]\d+)*\s*")
_TABLE_TITLE_SUFFIXES = ("接口定义表", "结构表", "参数表", "定义表", "表")


def normalize_table_title(value: Any) -> str:
    """Normalize a table caption/title for deterministic caption matching."""
    text = str(value or "")
    text = re.sub(r"[《》<>＜＞]", "", text).strip()
    text = _TABLE_TITLE_PREFIX_RE.sub("", text).strip()
    return re.sub(r"\s+", "", text).casefold()


def canonical_table_title(value: Any) -> str:
    """Strip generic table-type suffixes for caption/title equivalence."""
    text = normalize_table_title(value)
    for suffix in _TABLE_TITLE_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


def _entry_fields(entry: Any) -> tuple[str, str, str]:
    if isinstance(entry, dict):
        return (
            str(entry.get("abbreviation") or ""),
            str(entry.get("english_name") or ""),
            str(entry.get("chinese_description") or ""),
        )
    return (
        str(getattr(entry, "abbreviation", "") or ""),
        str(getattr(entry, "english_name", "") or ""),
        str(getattr(entry, "chinese_description", "") or ""),
    )


class LocatorIndex:
    """Deterministic lookup over bundle documents/blocks/anchors."""

    def __init__(self, bundle: dict, hlr_out=None) -> None:
        self.bundle = bundle or {}
        self.hlr_out = hlr_out
        self.documents: list[dict] = list(self.bundle.get("documents") or [])
        self.docs_by_id: dict[str, dict] = {
            str(d.get("doc_id")): d for d in self.documents
        }
        self.blocks: list[dict] = list(self.bundle.get("blocks") or [])
        self.blocks_by_doc: dict[str, list[dict]] = {}
        self.blocks_by_id: dict[str, dict] = {}
        for b in self.blocks:
            doc_id = str(b.get("doc_id") or "")
            self.blocks_by_doc.setdefault(doc_id, []).append(b)
            if b.get("block_id"):
                self.blocks_by_id[str(b["block_id"])] = b
        for doc_blocks in self.blocks_by_doc.values():
            doc_blocks.sort(key=lambda b: (b.get("order", 0), b.get("sub_order", 0)))

        self.anchors: list[dict] = list(self.bundle.get("anchors") or [])
        self.anchors_by_hlr: dict[str, list[dict]] = {}
        for a in self.anchors:
            self.anchors_by_hlr.setdefault(str(a.get("hlr_id") or ""), []).append(a)
        self.requirement_block_ids: set[str] = set()
        for a in self.anchors:
            loc = a.get("locator") or {}
            for key in ("table_block_id", "block_id"):
                if loc.get(key):
                    self.requirement_block_ids.add(str(loc[key]))
            if loc.get("block_id"):
                self.requirement_block_ids.add(str(loc["block_id"]))

        self.tables_by_doc: dict[str, list[dict]] = {}
        self.bookmarks: dict[str, dict[str, list[dict]]] = {}
        for b in self.blocks:
            doc_id = str(b.get("doc_id") or "")
            if b.get("kind") == "table":
                self.tables_by_doc.setdefault(doc_id, []).append(b)
            for bm in b.get("bookmarks") or []:
                self.bookmarks.setdefault(doc_id, {}).setdefault(str(bm), []).append(b)

    @classmethod
    def from_bundle(cls, bundle: dict, hlr_out=None) -> "LocatorIndex":
        return cls(bundle, hlr_out)

    # -- relative position -------------------------------------------------
    def find_relative(
        self, anchor_locator: dict, direction: str, doc_id: str = "main"
    ) -> list[TargetCandidate]:
        block_id = (
            anchor_locator.get("table_block_id")
            or anchor_locator.get("block_id")
        )
        anchor_block = self.blocks_by_id.get(str(block_id)) if block_id else None
        anchor_order = anchor_locator.get("order")
        if anchor_order is None and anchor_block is not None:
            anchor_order = anchor_block.get("order")
        if anchor_order is None:
            return []
        tables = [
            b
            for b in self.blocks_by_doc.get(doc_id, [])
            if b.get("kind") in ("table", "sheet_region")
        ]
        if direction == "below":
            seq = sorted(
                [b for b in tables if b.get("order", 0) > anchor_order],
                key=lambda b: b.get("order", 0),
            )
        else:
            seq = sorted(
                [b for b in tables if b.get("order", 0) < anchor_order],
                key=lambda b: -b.get("order", 0),
            )
        for b in seq:
            bid = str(b.get("block_id") or "")
            if bid in self.requirement_block_ids:
                # Never cross/use another requirement table.
                return []
            return [
                TargetCandidate(
                    doc_id=doc_id,
                    kind="table",
                    locator=dict(b.get("locator") or {}),
                    blocks=[b],
                    block=b,
                    text=str(b.get("text") or ""),
                )
            ]
        return []

    # -- explicit structural targets ---------------------------------------
    def find_table_number(self, doc_id: str, number: str) -> list[TargetCandidate]:
        target = str(number or "").strip()
        target_norm = re.sub(r"[.．]", "-", target)
        out: list[TargetCandidate] = []
        for b in self.tables_by_doc.get(doc_id, []):
            bnum = str(b.get("table_number") or "").strip()
            caption = str(b.get("caption") or "")
            if (bnum and re.sub(r"[.．]", "-", bnum) == target_norm) or (
                caption
                and re.search(
                    rf"表\s*{re.escape(target)}(?![0-9.\-])", caption
                )
            ):
                out.append(
                    TargetCandidate(
                        doc_id=doc_id,
                        kind="table",
                        locator=dict(b.get("locator") or {}),
                        blocks=[b],
                        block=b,
                        text=str(b.get("text") or ""),
                    )
                )
        return out

    def find_table_title(
        self, title: str, doc_ids: list[str] | None = None
    ) -> list[TargetCandidate]:
        """Find Word table blocks whose caption matches a named table title."""
        query_full = normalize_table_title(title)
        query_canon = canonical_table_title(title)
        if not query_full:
            return []
        if doc_ids is None:
            doc_ids = [
                str(doc.get("doc_id"))
                for doc in self.documents
                if doc.get("status") in (None, "ok")
            ]
        out: list[TargetCandidate] = []
        for doc_id in doc_ids:
            for block in self.tables_by_doc.get(doc_id, []):
                if str(block.get("block_id") or "") in self.requirement_block_ids:
                    continue
                caption = str(block.get("caption") or "")
                cap_full = normalize_table_title(caption)
                cap_canon = canonical_table_title(caption)
                if not cap_full:
                    continue
                if cap_full == query_full or (
                    query_canon and cap_canon and query_canon == cap_canon
                ):
                    out.append(
                        TargetCandidate(
                            doc_id=doc_id,
                            kind="table",
                            locator=dict(block.get("locator") or {}),
                            blocks=[block],
                            block=block,
                            text=str(block.get("text") or ""),
                        )
                    )
        return out

    def _section_blocks(self, doc_id: str, heading_match) -> list[TargetCandidate]:
        doc_blocks = self.blocks_by_doc.get(doc_id, [])
        heading = None
        for b in doc_blocks:
            if b.get("kind") != "heading":
                continue
            if heading_match(str(b.get("text") or "")):
                heading = b
                break
        if heading is None:
            # Some documents have plain paragraphs as headings; inspect all block texts.
            for b in doc_blocks:
                if heading_match(str(b.get("text") or "")):
                    heading = b
                    break
        if heading is None:
            return []
        heading_path = list(heading.get("section_path") or [heading.get("text")])
        collected = []
        for b in doc_blocks:
            if b is heading:
                collected.append(b)
                continue
            block_path = list(b.get("section_path") or [])
            if (
                heading_path
                and block_path[: len(heading_path)] == heading_path
                and b.get("order", 0) >= heading.get("order", 0)
            ):
                collected.append(b)
        # Deduplicate preserving order.
        seen: set[str] = set()
        unique: list[dict] = []
        for b in collected:
            bid = str(b.get("block_id") or id(b))
            if bid in seen:
                continue
            seen.add(bid)
            unique.append(b)
        if not unique:
            unique = [heading]
        tables = [b for b in unique if b.get("kind") in ("table", "sheet_region")]
        primary = tables[0] if tables else heading
        return [
            TargetCandidate(
                doc_id=doc_id,
                kind="section",
                locator=dict(primary.get("locator") or {}),
                blocks=unique,
                block=primary,
                text="\n".join(str(b.get("text") or "") for b in unique),
                extra={"heading": heading.get("text", "")},
            )
        ]

    def find_section(self, doc_id: str, number: str) -> list[TargetCandidate]:
        num = str(number or "").strip()

        def matches(text: str) -> bool:
            return bool(
                re.search(
                    rf"(?:^|第|\s){re.escape(num)}(?:\s|节|[^\d.]|$)", text
                )
            )

        return self._section_blocks(doc_id, matches)

    def find_appendix(self, doc_id: str, label: str) -> list[TargetCandidate]:
        lab = str(label or "").strip()

        def matches(text: str) -> bool:
            return "附录" in text and (
                not lab
                or re.search(
                    rf"附录\s*{re.escape(lab)}(?![A-Za-z0-9])", text
                )
                is not None
            )

        return self._section_blocks(doc_id, matches)

    def find_literature(self, doc_id: str, number: str) -> list[TargetCandidate]:
        num = str(number or "").strip()
        pattern = re.compile(rf"[\[【(（]\s*{re.escape(num)}\s*[\]】)）]")
        out: list[TargetCandidate] = []
        for b in self.blocks_by_doc.get(doc_id, []):
            if str(b.get("block_id") or "") in self.requirement_block_ids:
                continue
            text = str(b.get("text") or "")
            if pattern.search(text):
                out.append(
                    TargetCandidate(
                        doc_id=doc_id,
                        kind="literature",
                        locator=dict(b.get("locator") or {}),
                        blocks=[b],
                        block=b,
                        text=text,
                    )
                )
        return out

    def find_requirement(self, hlr_id: str) -> list[TargetCandidate]:
        out: list[TargetCandidate] = []
        for a in self.anchors_by_hlr.get(str(hlr_id or ""), []):
            out.append(
                TargetCandidate(
                    doc_id="main",
                    kind="requirement",
                    locator=dict(a.get("locator") or {}),
                    blocks=[],
                    block=None,
                    text=str(a.get("raw_content") or ""),
                    extra={"req_key": a.get("req_key"), "hlr_id": a.get("hlr_id")},
                )
            )
        return out

    def find_bookmark(self, doc_id: str, name: str) -> list[TargetCandidate]:
        out: list[TargetCandidate] = []
        for b in self.bookmarks.get(doc_id, {}).get(str(name), []):
            out.append(
                TargetCandidate(
                    doc_id=doc_id,
                    kind="bookmark",
                    locator=dict(b.get("locator") or {}),
                    blocks=[b],
                    block=b,
                    text=str(b.get("text") or ""),
                )
            )
        return out

    # -- cross-document file/sheet lookup ----------------------------------
    def find_file_candidates(
        self, hint: str, glossary: list | None, version: str = ""
    ) -> list[dict]:
        hints: list[str] = []
        raw_hint = str(hint or "").strip()
        if raw_hint:
            hints.append(raw_hint)
        for entry in glossary or []:
            abbr, eng, chn = _entry_fields(entry)
            if raw_hint and (
                raw_hint.casefold() in (abbr.casefold(), chn.casefold(), eng.casefold())
            ):
                for value in (chn, eng, abbr):
                    if value and value not in hints:
                        hints.append(value)
        if not hints:
            return []
        want_version = re.sub(r"^[Vv]", "", str(version or "").strip())
        scored: list[tuple[int, int, dict]] = []
        for order, doc in enumerate(self.documents):
            if doc.get("role") == "main":
                continue
            if doc.get("status") not in (None, "ok"):
                continue
            doc_version = re.sub(r"^[Vv]", "", str(doc.get("version") or ""))
            if want_version and doc_version and doc_version != want_version:
                continue
            if want_version and not doc_version:
                name = str(doc.get("name") or "")
                if want_version not in name:
                    continue
            name = str(doc.get("name") or "").casefold()
            summary = str(doc.get("summary") or "").casefold()
            score = 0
            for h in hints:
                hn = h.casefold()
                if not hn:
                    continue
                if hn in name:
                    score = max(score, 3 if hn == name else 2)
                elif hn in summary:
                    score = max(score, 1)
            if score:
                scored.append((score, order, doc))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [doc for _, _, doc in scored]

    def find_sheet(self, doc_id: str, sheet_hint: str) -> list[dict]:
        hint = _norm(sheet_hint)
        out: list[dict] = []
        for b in self.blocks_by_doc.get(doc_id, []):
            if b.get("kind") != "sheet_region":
                continue
            sheet = str(b.get("sheet") or "")
            if not hint or hint in _norm(sheet):
                out.append(b)
        return out

    def find_region(
        self, doc_id: str, sheet_hint: str, cell_or_range: str
    ) -> list[TargetCandidate]:
        blocks = self.find_sheet(doc_id, sheet_hint)
        if not cell_or_range:
            return [
                TargetCandidate(
                    doc_id=doc_id,
                    kind="sheet_region",
                    locator=dict(b.get("locator") or {}),
                    blocks=[b],
                    block=b,
                    text=str(b.get("text") or ""),
                )
                for b in blocks
            ]
        coords = []
        for part in str(cell_or_range).split(":"):
            r, c = self._parse_cell(part)
            if r is not None:
                coords.append((r, c))
        if not coords:
            return []
        min_r = min(r for r, _ in coords)
        max_r = max(r for r, _ in coords)
        min_c = min(c for _, c in coords)
        max_c = max(c for _, c in coords)
        out: list[TargetCandidate] = []
        for b in blocks:
            row_start = int(b.get("row_start", 1))
            col_start = int(b.get("col_start", 1))
            rows = b.get("rows") or []
            row_end = row_start + len(rows) - 1
            max_cols = max((len(r) for r in rows), default=0)
            col_end = col_start + max_cols - 1
            if min_r >= row_start and max_r <= row_end and min_c >= col_start and max_c <= col_end:
                out.append(
                    TargetCandidate(
                        doc_id=doc_id,
                        kind="sheet_region",
                        locator=dict(b.get("locator") or {}),
                        blocks=[b],
                        block=b,
                        text=str(b.get("text") or ""),
                        extra={"cell_range": cell_or_range},
                    )
                )
        return out

    @staticmethod
    def _parse_cell(coord: str) -> tuple[int | None, int | None]:
        m = re.match(r"^([A-Za-z]+)(\d+)$", (coord or "").strip())
        if not m:
            return None, None
        letters = m.group(1).upper()
        col = 0
        for ch in letters:
            col = col * 26 + (ord(ch) - 64)
        return int(m.group(2)), col

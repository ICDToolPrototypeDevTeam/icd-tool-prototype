# -*- coding: utf-8 -*-
"""Scope extraction, row/column selection and assertion construction (P0)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .extractors.excel import parse_header_unit

ATTR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Period": (
        "周期", "发送周期", "周期时间", "重复周期", "刷新周期", "更新周期",
        "period", "cycle",
    ),
    "ParameterSize": (
        "位宽", "位长", "长度", "参数长度", "比特宽度", "数据位宽", "bit width",
        "width", "size", "bits", "parameter size",
    ),
    "Direction": (
        "方向", "发送方向", "接收方向", "传输方向", "direction",
    ),
    "Label": ("标签", "标签号", "标号", "label", "label号"),
    "Units": ("单位", "计量单位", "量纲", "unit", "units"),
    "BitOffsetWithinDS": (
        "数据字内偏移", "数据字内起始位", "起始位", "位偏移", "数据位偏移",
        "位段", "bit offset", "offset", "bitoffsetwithinds",
    ),
    "BitOffsetWithinMsg": (
        "报文内偏移", "消息内偏移", "消息位偏移", "bit offset within message",
        "bitoffsetwithinmsg",
    ),
    "DataFormatType": (
        "数据格式", "数据类型", "格式", "编码格式", "编码方式", "data format",
        "data type", "format",
    ),
    "SDIExpected": ("sdi", "sdi值", "sdi期望", "源/目的标识", "sdiexpected"),
    "FuncRngMin": (
        "量程下限", "最小量程", "最小值", "最小范围", "下限量程", "range min",
        "funcrngmin",
    ),
    "FuncRngMax": (
        "量程上限", "最大量程", "最大值", "最大范围", "上限量程", "range max",
        "funcrngmax",
    ),
    "OneState": ("一状态", "1状态", "置位状态", "one state"),
    "ZeroState": ("零状态", "0状态", "复位状态", "zero state"),
    "SSM": ("ssm", "符号状态矩阵", "符号/状态矩阵", "sign status matrix"),
}

ATTRIBUTE_CN_NAMES: dict[str, str] = {
    "Period": "周期",
    "ParameterSize": "位宽",
    "Direction": "方向",
    "Label": "标签",
    "Units": "单位",
    "BitOffsetWithinDS": "位偏移",
    "BitOffsetWithinMsg": "报文内偏移",
    "DataFormatType": "数据格式",
    "SDIExpected": "SDI",
    "FuncRngMin": "量程下限",
    "FuncRngMax": "量程上限",
    "OneState": "一状态",
    "ZeroState": "零状态",
    "SSM": "SSM",
}

_UNMAPPED_RE = re.compile(
    r"(波特率|[一-鿿]{1,6}(?:发送速率|速率|宽度|长度|频率|精度|阈值|偏移量|大小))"
)
_SIGNAL_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)(?![A-Za-z0-9_])"
)
_CHANNEL_RE = re.compile(r"(?:([A-Za-z0-9]+)\s*通道|通道\s*([A-Za-z0-9]+))")
_DIRECTION_CUES = ("发送", "接收", "采集", "上传", "下发", "输出", "输入")


@dataclass
class Entities:
    signals: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    direction: str = ""


@dataclass
class SelectedRow:
    rel_index: int
    physical_row: int
    cells: list[str]
    row_key: str
    identity: dict[str, Any] = field(default_factory=dict)


@dataclass
class RowSelection:
    block: dict
    header_row_index: int
    header_row_1based: int
    headers: list[dict]
    rows: list[SelectedRow] = field(default_factory=list)


@dataclass
class ColumnSelection:
    columns: list[dict]
    missing_attributes: list[str] = field(default_factory=list)
    unmapped_attributes: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").casefold())


def extract_attribute_scope(text: str) -> list[str]:
    lower = (text or "").casefold()
    found: list[str] = []
    positions: dict[str, int] = {}
    for canonical, aliases in ATTR_KEYWORDS.items():
        best = None
        for alias in aliases:
            idx = lower.find(alias.casefold())
            if idx >= 0 and (best is None or idx < best):
                best = idx
        if best is not None:
            found.append(canonical)
            positions[canonical] = best
    if "量程" in text or "范围" in text:
        for canonical in ("FuncRngMin", "FuncRngMax"):
            if canonical not in found:
                found.append(canonical)
                positions[canonical] = lower.find("量程")
    found.sort(key=lambda c: (positions.get(c, 0), c))
    return found


def detect_unmapped_attribute_terms(text: str, attributes: list[str]) -> list[str]:
    if not text:
        return []
    known_text = " ".join(
        alias for canonical in attributes for alias in ATTR_KEYWORDS.get(canonical, ())
    ).casefold()
    out: list[str] = []
    for m in _UNMAPPED_RE.finditer(text):
        term = m.group(1).strip()
        if not term or term.casefold() in known_text:
            continue
        if term not in out:
            out.append(term)
    return out


def extract_entities(text: str) -> Entities:
    text = text or ""
    signals: list[str] = []
    for m in _SIGNAL_RE.finditer(text):
        token = m.group(1)
        if token not in signals:
            signals.append(token)
    channels: list[str] = []
    for m in _CHANNEL_RE.finditer(text):
        token = m.group(1) or m.group(2) or ""
        if token and token not in channels:
            channels.append(token)
    direction = ""
    best_pos: int | None = None
    for cue in _DIRECTION_CUES:
        idx = text.find(cue)
        if idx < 0:
            continue
        if best_pos is None or idx < best_pos:
            best_pos = idx
            direction = cue
    return Entities(signals=signals, channels=channels, direction=direction)


def identity_role_for_header(header_text: str) -> str:
    h = _norm(header_text)
    if not h:
        return ""
    if "通道" in h or "channel" in h:
        return "channel"
    if "方向" in h or "direction" in h:
        return "direction"
    if (
        "信号名" in h
        or "信号名称" in h
        or h in ("信号", "signal", "名称", "name", "signalname")
        or "signalname" in h
    ):
        return "signal"
    return ""


def attribute_for_header(header_text: str) -> str | None:
    h = _norm(header_text)
    if not h:
        return None
    for canonical, aliases in ATTR_KEYWORDS.items():
        for alias in aliases:
            if alias.casefold() in h:
                return canonical
    return None


def _col_letter(col_idx: int) -> str:
    """0-based col index -> letters."""
    n = col_idx + 1
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cells_for_block(block: dict) -> tuple[list[list[str]], int, int, int]:
    """Return (rows, row_start, col_start, header_row_abs_1based)."""
    rows = [list(r) for r in (block.get("rows") or [])]
    if block.get("kind") == "sheet_region":
        row_start = int(block.get("row_start", 1))
        col_start = int(block.get("col_start", 1))
        header_rows = block.get("header_rows") or []
        row_numbers = block.get("row_numbers") or []
        if header_rows:
            header_abs = int(header_rows[0])
        elif row_numbers:
            header_abs = int(row_numbers[0])
        else:
            header_abs = row_start
        return rows, row_start, col_start, header_abs
    # Word table
    header_rows = block.get("header_rows") or [1]
    header_abs = int(header_rows[-1]) if header_rows else 1
    return rows, 1, 1, header_abs


def _header_index(block: dict, rows: list[list[str]], header_abs: int) -> int:
    row_numbers = block.get("row_numbers") or []
    if row_numbers and header_abs in row_numbers:
        return row_numbers.index(header_abs)
    _rows, row_start, _c, _h = _cells_for_block(block)
    idx = header_abs - row_start
    if idx < 0 or idx >= len(rows):
        return 0
    return idx


def _abs_row(block: dict, rel_index: int) -> int:
    row_numbers = block.get("row_numbers") or []
    if row_numbers and 0 <= rel_index < len(row_numbers):
        return int(row_numbers[rel_index])
    if block.get("kind") == "sheet_region":
        return int(block.get("row_start", 1)) + rel_index
    return rel_index + 1


def _header_infos(block: dict) -> list[dict]:
    rows, row_start, col_start, header_abs = _cells_for_block(block)
    if not rows:
        return []
    header_idx = _header_index(block, rows, header_abs)
    if header_idx < 0 or header_idx >= len(rows):
        header_idx = 0
        header_abs = _abs_row(block, 0)
    cols = max((len(r) for r in rows), default=0)
    out: list[dict] = []
    if block.get("kind") == "sheet_region":
        by_col = {
            int(h.get("col")): h
            for h in (block.get("headers") or [])
            if h.get("col") is not None
        }
        for rel in range(cols):
            abs_col = col_start + rel
            h = by_col.get(abs_col, {})
            header_text = str(h.get("header_text") or "")
            unit = str(h.get("unit") or "")
            col_letter = str(h.get("col_letter") or _col_letter(abs_col - 1))
            header_cell = str(h.get("header_cell") or f"{col_letter}{header_abs}")
            out.append(
                {
                    "rel_col": rel,
                    "abs_col": abs_col,
                    "col_letter": col_letter,
                    "header_row": header_abs,
                    "header_text": header_text,
                    "header_cell": header_cell,
                    "unit": unit,
                    "role": identity_role_for_header(header_text),
                    "canonical": attribute_for_header(header_text),
                }
            )
        return out
    header_row_cells = rows[header_idx]
    for rel in range(cols):
        header_text = header_row_cells[rel] if rel < len(header_row_cells) else ""
        unit = parse_header_unit(header_text)
        out.append(
            {
                "rel_col": rel,
                "abs_col": rel + 1,
                "col_letter": _col_letter(rel),
                "header_row": header_abs,
                "header_text": header_text,
                "header_cell": f"{_col_letter(rel)}{header_abs}",
                "unit": unit,
                "role": identity_role_for_header(header_text),
                "canonical": attribute_for_header(header_text),
            }
        )
    return out


def _row_key_for(block: dict, rel_index: int) -> str:
    doc_id = str(block.get("doc_id") or "")
    if block.get("kind") == "sheet_region":
        return f"{doc_id}/{block.get('sheet')}/{_abs_row(block, rel_index)}"
    block_id = str(block.get("block_id") or "")
    container = block_id
    prefix = f"{doc_id}:"
    if container.startswith(prefix):
        container = container[len(prefix):]
    return f"{doc_id}/{container}/{rel_index + 1}"


def _unit_from_notes(block: dict, attribute: str, header_text: str) -> str:
    header_unit = parse_header_unit(header_text)
    if header_unit:
        return header_unit
    note_parts = list(block.get("notes") or [])
    for comment in block.get("comments") or []:
        if isinstance(comment, dict) and comment.get("text"):
            note_parts.append(str(comment["text"]))
    notes = " ".join(note_parts)
    if not notes:
        return ""
    low = notes.casefold()
    has_ms = "毫秒" in notes or re.search(r"(?<![a-z])ms(?![a-z])", low) is not None
    has_hz = "赫兹" in notes or re.search(r"(?<![a-z])hz(?![a-z])", low) is not None
    has_bit = "比特" in notes or re.search(r"(?<![a-z])bits?(?![a-z])", low) is not None
    if attribute == "Period" or "周期" in header_text:
        if has_ms:
            return "ms"
        if "秒" in notes:
            return "s"
    if attribute == "ParameterSize" or "位宽" in header_text:
        if has_bit:
            return "bit"
    if has_hz:
        return "Hz"
    return ""


def _identity_from_row(
    headers: list[dict], cells: list[str], entities: Entities, block: dict
) -> dict[str, Any]:
    identity: dict[str, Any] = {}
    for h in headers:
        role = h.get("role")
        if not role:
            continue
        rel = h["rel_col"]
        value = cells[rel].strip() if rel < len(cells) else ""
        if role == "signal" and value:
            identity["signal"] = value
        elif role == "channel" and value:
            identity["channel"] = value
        elif role == "direction" and value:
            identity["direction"] = value
    if "signal" not in identity and entities.signals:
        identity["signal"] = entities.signals[0]
    if "channel" not in identity and entities.channels:
        identity["channel"] = entities.channels[0]
    if "direction" not in identity:
        direction = entities.direction
        if not direction:
            context = " ".join(
                [
                    str(block.get("sheet") or ""),
                    str(block.get("caption") or ""),
                    " ".join(block.get("section_path") or []),
                ]
            )
            for cue in _DIRECTION_CUES:
                if cue in context:
                    direction = cue
                    break
        if direction:
            identity["direction"] = direction
    return identity


def select_rows(block: dict, entities: Entities) -> RowSelection:
    rows, row_start, _col_start, header_abs = _cells_for_block(block)
    headers = _header_infos(block)
    header_idx = _header_index(block, rows, header_abs)
    if header_idx < 0 or header_idx >= len(rows):
        header_idx = 0
    selected: list[SelectedRow] = []
    for rel in range(header_idx + 1, len(rows)):
        cells = rows[rel]
        ok = True
        for h in headers:
            role = h.get("role")
            if not role:
                continue
            value = cells[h["rel_col"]].strip() if h["rel_col"] < len(cells) else ""
            if role == "channel" and entities.channels:
                if not any(
                    value.casefold() == ch.casefold()
                    or ch.casefold() in value.casefold()
                    for ch in entities.channels
                    if ch
                ):
                    ok = False
                    break
            elif role == "signal" and entities.signals:
                if not any(
                    value.casefold() == sig.casefold()
                    or sig.casefold() == value.casefold()
                    for sig in entities.signals
                    if sig
                ):
                    ok = False
                    break
            elif role == "direction" and entities.direction:
                if entities.direction not in value:
                    ok = False
                    break
        if not ok:
            continue
        identity = _identity_from_row(headers, cells, entities, block)
        if block.get("kind") == "sheet_region":
            physical = _abs_row(block, rel)
        else:
            physical = rel + 1
        selected.append(
            SelectedRow(
                rel_index=rel,
                physical_row=physical,
                cells=list(cells),
                row_key=_row_key_for(block, rel),
                identity=identity,
            )
        )
    return RowSelection(
        block=block,
        header_row_index=header_idx,
        header_row_1based=header_abs,
        headers=headers,
        rows=selected,
    )


def select_columns(
    block: dict,
    attributes: list[str],
    *,
    unmapped: list[str] | None = None,
) -> ColumnSelection:
    headers = _header_infos(block)
    cols: list[dict] = []
    missing: list[str] = []
    if attributes:
        for attr in attributes:
            matched = [h for h in headers if h.get("canonical") == attr]
            if not matched:
                missing.append(attr)
                continue
            for h in matched:
                col = dict(h)
                col["attribute"] = attr
                col["unit"] = _unit_from_notes(block, attr, h.get("header_text", ""))
                cols.append(col)
    else:
        for h in headers:
            if h.get("role"):
                continue
            attr = h.get("canonical") or (h.get("header_text") or "").strip()
            if not attr:
                continue
            col = dict(h)
            col["attribute"] = attr
            col["unit"] = _unit_from_notes(
                block, attr, h.get("header_text", "")
            )
            cols.append(col)
    # De-duplicate columns preserving header order.
    dedup: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for c in cols:
        key = (int(c["rel_col"]), str(c["attribute"]))
        if key in seen:
            continue
        seen.add(key)
        dedup.append(c)
    dedup.sort(key=lambda c: c["rel_col"])
    return ColumnSelection(
        columns=dedup,
        missing_attributes=missing,
        unmapped_attributes=list(unmapped or []),
    )


def _assertion_locator(block: dict, row: SelectedRow, col: dict, doc_id: str) -> dict:
    if block.get("kind") == "sheet_region":
        abs_row = _abs_row(block, row.rel_index)
        col_letter = str(col.get("col_letter") or "")
        if not col_letter:
            col_letter = _col_letter(int(block.get("col_start", 1)) + int(col["rel_col"]) - 1)
        cell = f"{col_letter}{abs_row}"
        return {
            "doc_id": doc_id,
            "sheet": block.get("sheet"),
            "range": cell,
            "header": col.get("header_cell", ""),
        }
    return {
        "doc_id": doc_id,
        "block_id": block.get("block_id"),
        "table_index": block.get("table_index"),
        "row": row.rel_index + 1,
        "col": col["rel_col"] + 1,
        "header_row": col.get("header_row", 1),
        "header_col": col["rel_col"] + 1,
    }


def build_row_assertions(
    block: dict, row: SelectedRow, columns: ColumnSelection, doc_id: str
) -> list[dict]:
    unknown = set(block.get("unknown_cells") or [])
    out: list[dict] = []
    for col in columns.columns:
        rel = int(col["rel_col"])
        raw = row.cells[rel].strip() if rel < len(row.cells) else ""
        if not raw:
            continue
        locator = _assertion_locator(block, row, col, doc_id)
        if locator.get("range") in unknown:
            continue
        out.append(
            {
                "attribute": col["attribute"],
                "raw_value": raw,
                "unit": col.get("unit", ""),
                "locator": locator,
            }
        )
    return out


def build_assertions(
    block: dict, rows: list[SelectedRow], columns: ColumnSelection, doc_id: str
) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        out.extend(build_row_assertions(block, row, columns, doc_id))
    return out


def unknown_selected_attributes(
    block: dict, row: SelectedRow, columns: ColumnSelection, doc_id: str
) -> list[str]:
    unknown = set(block.get("unknown_cells") or [])
    if not unknown:
        return []
    out: list[str] = []
    for col in columns.columns:
        locator = _assertion_locator(block, row, col, doc_id)
        if locator.get("range") in unknown and col.get("attribute") not in out:
            out.append(str(col.get("attribute")))
    return out


def _parse_cell_coord(coord: str) -> tuple[int | None, int | None]:
    m = re.match(r"^([A-Za-z]+)(\d+)$", (coord or "").strip())
    if not m:
        return None, None
    col = 0
    for ch in m.group(1).upper():
        col = col * 26 + (ord(ch) - 64)
    return int(m.group(2)), col


def clip_sheet_region(block: dict, cell_range: str) -> dict:
    """Clip an Excel region block to an explicit cell/range (keeps header row)."""
    if not cell_range:
        return block
    parts = str(cell_range).split(":")
    r1, c1 = _parse_cell_coord(parts[0])
    r2, c2 = _parse_cell_coord(parts[-1])
    if r1 is None or c1 is None:
        return block
    if r2 is None or c2 is None:
        r2, c2 = r1, c1
    min_r, max_r = min(r1, r2), max(r1, r2)
    min_c, max_c = min(c1, c2), max(c1, c2)
    rows = [list(r) for r in (block.get("rows") or [])]
    if not rows:
        return block
    row_start = int(block.get("row_start", 1))
    col_start = int(block.get("col_start", 1))
    cols_count = max((len(r) for r in rows), default=0)
    selected_cols = [
        rel for rel in range(cols_count)
        if min_c <= col_start + rel <= max_c
    ]
    if not selected_cols:
        return block
    header_abs = _cells_for_block(block)[3]
    header_idx = _header_index(block, rows, header_abs)
    selected_data_rows = []
    for rel in range(header_idx + 1, len(rows)):
        abs_row = _abs_row(block, rel)
        if min_r <= abs_row <= max_r:
            selected_data_rows.append(rel)
    if not selected_data_rows:
        # Range only covers the header row; keep just the header.
        selected_data_rows = []
    new_rows = [[rows[header_idx][c] if c < len(rows[header_idx]) else "" for c in selected_cols]]
    row_numbers = [header_abs]
    for rel in selected_data_rows:
        new_rows.append(
            [rows[rel][c] if c < len(rows[rel]) else "" for c in selected_cols]
        )
        row_numbers.append(_abs_row(block, rel))
    new_col_start = col_start + selected_cols[0]
    by_col = {
        int(h.get("col")): h
        for h in (block.get("headers") or [])
        if h.get("col") is not None
    }
    new_headers = []
    for rel, c in enumerate(selected_cols):
        abs_col = col_start + c
        h = dict(by_col.get(abs_col) or {})
        h.setdefault("col", abs_col)
        h.setdefault("col_letter", _col_letter(abs_col - 1))
        h.setdefault("header_cell", f"{h['col_letter']}{header_abs}")
        h.setdefault("header_text", "")
        h.setdefault("unit", parse_header_unit(str(h.get("header_text") or "")))
        new_headers.append(h)
    clipped = dict(block)
    clipped.update(
        {
            "rows": new_rows,
            "row_start": header_abs,
            "col_start": new_col_start,
            "header_rows": [header_abs],
            "headers": new_headers,
            "row_numbers": row_numbers,
            "range": cell_range,
            "text": "\n".join(" | ".join(r) for r in new_rows),
        }
    )
    return clipped


def build_identity(
    block: dict, row: SelectedRow, entities: Entities | None = None
) -> dict:
    if row.identity:
        return dict(row.identity)
    return _identity_from_row(_header_infos(block), row.cells, entities or Entities(), block)


def format_match_text(identity: dict, assertions: list[dict]) -> str:
    parts: list[str] = []
    if identity.get("channel"):
        parts.append(f"{identity['channel']} 通道")
    if identity.get("direction"):
        parts.append(str(identity["direction"]))
    if identity.get("signal"):
        parts.append(str(identity["signal"]))
    for assertion in assertions:
        cn = ATTRIBUTE_CN_NAMES.get(
            str(assertion.get("attribute") or ""),
            str(assertion.get("attribute") or ""),
        )
        piece = f"{cn} {assertion.get('raw_value', '')}"
        if assertion.get("unit"):
            piece += f" {assertion['unit']}"
        parts.append(piece.strip())
    return " ".join(p for p in parts if p)

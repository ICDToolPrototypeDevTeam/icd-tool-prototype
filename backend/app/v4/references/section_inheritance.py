# -*- coding: utf-8 -*-
"""Pure rules for section-total reference inheritance.

This module contains no I/O and does not import the resolver or any parser.
It only deals with subject identity, local clause pairing, physical section
slots and declaration gating.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Sequence

from .models import DetectedReference

DIRECTION_IN = "外入"
DIRECTION_OUT = "外出"

# ---------------------------------------------------------------------------
# Subject identity
# ---------------------------------------------------------------------------

_DIRECTION_MARKER_RE = re.compile(
    r"[【\[（(〔{]\s*(外入|外出)\s*[】\]）)〕}]|(外入|外出)"
)
_DIRECTION_SUFFIXES = ("消息", "报文", "信号", "数据", "message", "signal", "data")
_WHITESPACE_RE = re.compile(r"\s+")

# ASCII strong identifiers: at least two characters, containing ``_`` or a
# digit, on ASCII word boundaries.  They must start with an ASCII letter so
# that numbers/units such as ``20ms`` are never mistaken for objects.
_BARE_IDENTIFIER_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]*(?![A-Za-z0-9_])"
)
_SUFFIX_EXTENSION_RE = re.compile(
    r"\s*(?:消息|报文|信号|数据|message(?![A-Za-z0-9_])"
    r"|signal(?![A-Za-z0-9_])|data(?![A-Za-z0-9_]))",
    re.IGNORECASE,
)
_DIRECTION_EXTENSION_RE = re.compile(
    r"\s*(?:[【\[（(〔{]\s*(?:外入|外出)\s*[】\]）)〕}]|外入|外出)"
)

_OPEN_TO_CLOSE = {"<": ">", "＜": "＞", "（": "）", "(": ")"}
_CLAUSE_DELIMITERS = frozenset("。；;！？!?\n")
_REFERENCE_TRIGGER_RE = re.compile(
    r"参见|详见|定义见|(?<![意可出现罕少听遇常远预证识解闻效])见|参考|参照|查阅"
)


@dataclass(frozen=True)
class SubjectKey:
    core: str
    direction: str


@dataclass(frozen=True)
class SubjectMention:
    subject: SubjectKey
    raw: str
    span: tuple[int, int]


@dataclass
class SubjectBinding:
    subject: SubjectKey
    subject_display: str
    source_req_key: str
    source_hlr_id: str
    source_ref_id: str
    role: str
    target_doc_id: str
    target_block_id: str
    target_locator: dict[str, Any]
    scope_id: str


def _strip_outer_wrappers(text: str) -> str:
    """Strip repeated outer ``<...>`` / ``(...)`` pairs only when they wrap
    the whole string."""
    value = text.strip()
    while len(value) >= 2:
        stripped = False
        for opener, closer in (("<", ">"), ("(", ")")):
            if value[0] != opener or value[-1] != closer:
                continue
            depth = 0
            match_index = -1
            for index, char in enumerate(value):
                if char == opener:
                    depth += 1
                elif char == closer:
                    depth -= 1
                    if depth == 0:
                        match_index = index
                        break
            if match_index == len(value) - 1:
                value = value[1:-1].strip()
                stripped = True
                break
        if not stripped:
            break
    return value


def normalize_subject(text: str) -> SubjectKey:
    """Normalise a subject label into ``(core, direction)``.

    Only generic normalisation is performed: NFKC, removal of a whole
    direction marker, casefold, whitespace removal and loop stripping of
    generic trailing suffixes.  No fuzzy/similarity matching is done.
    """
    value = unicodedata.normalize("NFKC", text or "")
    value = _strip_outer_wrappers(value)
    direction = ""
    for match in _DIRECTION_MARKER_RE.finditer(value):
        found = match.group(1) or match.group(2) or ""
        if not direction:
            direction = found
    value = _DIRECTION_MARKER_RE.sub("", value)
    value = value.casefold()
    value = _WHITESPACE_RE.sub("", value)
    changed = True
    while changed and value:
        changed = False
        for suffix in _DIRECTION_SUFFIXES:
            if value.endswith(suffix):
                value = value[: -len(suffix)]
                changed = True
                break
    return SubjectKey(core=value, direction=direction)


def _find_matching_bracket(text: str, start: int, opener: str, closer: str) -> int | None:
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return index
    return None


def _looks_like_ordinal_marker(raw: str) -> bool:
    value = unicodedata.normalize("NFKC", raw).strip()
    if not value:
        return False
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*[.、)]?", value):
        return True
    if re.fullmatch(r"[A-Za-z]", value):
        return True
    if re.fullmatch(r"[一二三四五六七八九十百千零〇]+[、.]?", value):
        return True
    return False


def _make_mention(
    raw: str, span: tuple[int, int], *, round_bracket: bool = False
) -> SubjectMention | None:
    raw = raw.strip()
    if not raw:
        return None
    subject = normalize_subject(raw)
    if not subject.core:
        return None
    if round_bracket and _looks_like_ordinal_marker(raw):
        return None
    return SubjectMention(subject=subject, raw=raw, span=span)


def _extend_bare_end(text: str, end: int) -> int:
    position = end
    while position < len(text):
        match = _SUFFIX_EXTENSION_RE.match(text, position)
        if match and match.end() > position:
            position = match.end()
            continue
        match = _DIRECTION_EXTENSION_RE.match(text, position)
        if match and match.end() > position:
            position = match.end()
            continue
        break
    return position


def extract_subject_mentions(
    text: str, excluded_spans: Sequence[tuple[int, int]] = ()
) -> list[SubjectMention]:
    """Extract bracketed markers first, then bare ASCII strong identifiers
    outside brackets.  Mentions overlapping ``excluded_spans`` are dropped."""
    text = text or ""
    mentions: list[SubjectMention] = []
    regions: list[tuple[int, int]] = []

    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        closer = _OPEN_TO_CLOSE.get(char)
        if closer is not None:
            end = _find_matching_bracket(text, index, char, closer)
            if end is not None:
                regions.append((index, end + 1))
                raw = text[index + 1 : end]
                mention = _make_mention(
                    raw, (index, end + 1), round_bracket=char in ("（", "(")
                )
                if mention is not None:
                    mentions.append(mention)
                index = end + 1
                continue
        index += 1

    for match in _BARE_IDENTIFIER_RE.finditer(text):
        start, token_end = match.span()
        if any(start < region_end and region_start < token_end for region_start, region_end in regions):
            continue
        token = match.group(0)
        if len(token) < 2 or not re.search(r"[_0-9]", token):
            continue
        end = _extend_bare_end(text, token_end)
        raw = text[start:end].strip()
        subject = normalize_subject(raw)
        if not subject.core:
            continue
        mentions.append(SubjectMention(subject=subject, raw=raw, span=(start, end)))

    mentions.sort(key=lambda mention: (mention.span[0], mention.span[1]))
    if excluded_spans:
        ranges: list[tuple[int, int]] = []
        for span in excluded_spans:
            try:
                start, end = int(span[0]), int(span[1])
            except (TypeError, ValueError, IndexError):
                continue
            if end > start:
                ranges.append((start, end))
        if ranges:
            mentions = [
                mention
                for mention in mentions
                if not any(
                    mention.span[0] < end and start < mention.span[1]
                    for start, end in ranges
                )
            ]
    return mentions


def pair_references_to_subjects(
    text: str, detections: Sequence[DetectedReference]
) -> dict[str, SubjectMention]:
    """Pair each detection with the unique subject mention before it in the
    same local clause."""
    text = text or ""
    valid: list[tuple[DetectedReference, int, int]] = []
    for detection in detections:
        span = getattr(detection, "span", None)
        if not isinstance(span, (tuple, list)) or len(span) != 2:
            continue
        start_raw, end_raw = span
        if isinstance(start_raw, bool) or isinstance(end_raw, bool):
            continue
        if not isinstance(start_raw, int) or not isinstance(end_raw, int):
            continue
        if start_raw < 0 or end_raw <= start_raw or end_raw > len(text):
            continue
        valid.append((detection, start_raw, end_raw))
    if not valid:
        return {}

    excluded = [(start, end) for _, start, end in valid]
    mentions = extract_subject_mentions(text, excluded)

    clause_ids = [0] * len(text)
    clause = 0
    for index, char in enumerate(text):
        clause_ids[index] = clause
        if char in _CLAUSE_DELIMITERS:
            clause += 1

    mention_info: list[tuple[SubjectMention, int | None]] = []
    for mention in mentions:
        start, end = mention.span
        if start < 0 or end <= start or end > len(text):
            continue
        if clause_ids[start] != clause_ids[end - 1]:
            mention_info.append((mention, None))
        else:
            mention_info.append((mention, clause_ids[start]))

    triggers = [
        (clause_ids[match.start()], match.start(), match.end())
        for match in _REFERENCE_TRIGGER_RE.finditer(text)
        if clause_ids[match.start()] == clause_ids[match.end() - 1]
    ]
    result: dict[str, SubjectMention] = {}
    for detection, start, end in valid:
        det_clause = clause_ids[start]
        if clause_ids[end - 1] != det_clause:
            continue
        if text[start] in _CLAUSE_DELIMITERS:
            continue
        # A real detector's span may cover only the document title or table
        # title, leaving the trigger ("见") and document number before it.
        # The object must precede the nearest trigger of this detection in
        # the same local clause; anything between the trigger and the target
        # is part of the reference expression, not a subject.
        trigger_positions = [
            trigger_start
            for trigger_clause, trigger_start, trigger_end in triggers
            if trigger_clause == det_clause
            and (trigger_end <= start or trigger_start == start)
        ]
        if not trigger_positions:
            continue
        trigger_start = max(trigger_positions)
        clause_start = start
        while clause_start > 0 and clause_ids[clause_start - 1] == det_clause:
            clause_start -= 1
        # ``...<A>、<B>，其中<B>见...``: a same-clause "其中" narrows the
        # object list to the mentions following that marker.  Without it,
        # earlier subjects in the list stay outside this local relation.
        qizhong = text.rfind("其中", clause_start, trigger_start)
        lower_bound = qizhong + len("其中") if qizhong >= 0 else clause_start
        candidates = [
            mention
            for mention, mention_clause in mention_info
            if mention_clause == det_clause
            and mention.span[1] <= trigger_start
            and mention.span[0] >= lower_bound
        ]
        distinct = {mention.subject for mention in candidates}
        if len(distinct) != 1:
            continue
        chosen = candidates[-1]
        ref_id = getattr(detection, "ref_id", "")
        if ref_id not in result:
            result[ref_id] = chosen
    return result


class ScopeBindings:
    """Forward-only bindings inside a single logical scope."""

    def __init__(self, scope_id: str) -> None:
        self.scope_id = scope_id
        self._bindings: dict[SubjectKey, list[SubjectBinding]] = {}
        self._ambiguous: set[SubjectKey] = set()

    def reset(self, scope_id: str) -> None:
        self.scope_id = scope_id
        self._bindings.clear()
        self._ambiguous.clear()

    def add(self, binding: SubjectBinding) -> None:
        key = binding.subject
        if key in self._ambiguous:
            return
        target = (binding.target_doc_id, binding.target_block_id)
        existing = self._bindings.get(key)
        if not existing:
            self._bindings[key] = [binding]
            return
        existing_targets = {
            (item.target_doc_id, item.target_block_id) for item in existing
        }
        if target in existing_targets:
            # Same identity and target: keep the first binding.
            return
        # Same identity bound to a different target: permanently ambiguous.
        self._ambiguous.add(key)
        self._bindings.pop(key, None)

    def match(self, mention: SubjectKey) -> list[SubjectBinding]:
        core = mention.core
        if not core:
            return []
        direction = mention.direction or ""
        if not direction:
            if any(key.core == core for key in self._ambiguous):
                return []
            candidates = [
                binding
                for key, items in self._bindings.items()
                if key.core == core
                for binding in items
            ]
            if len(candidates) == 1:
                return [candidates[0]]
            return []

        exact_key = SubjectKey(core, direction)
        if exact_key in self._ambiguous:
            return []
        exact = self._bindings.get(exact_key) or []
        if exact:
            return [exact[0]]

        # No exact direction: only a single undirected binding is compatible,
        # and only when no opposite direction exists anywhere in the scope.
        undirected_key = SubjectKey(core, "")
        if undirected_key in self._ambiguous:
            return []
        opposite = ""
        if direction == DIRECTION_IN:
            opposite = DIRECTION_OUT
        elif direction == DIRECTION_OUT:
            opposite = DIRECTION_IN
        if opposite:
            opposite_key = SubjectKey(core, opposite)
            if opposite_key in self._ambiguous or self._bindings.get(opposite_key):
                return []
        undirected = self._bindings.get(undirected_key) or []
        if len(undirected) == 1:
            return [undirected[0]]
        return []


# ---------------------------------------------------------------------------
# Physical section slots
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SectionSlot:
    req_key: str
    hlr_id: str
    ordinal: int
    scope_id: str
    inheritable: bool
    opens_scope: bool
    inline_opener: bool


@dataclass(frozen=True)
class DeclarationTarget:
    ref_id: str
    role: str
    status: str
    target_doc_id: str
    target_block_id: str
    target_locator: dict[str, Any]
    concrete_table: bool


_LEADING_BULLETS = frozenset(
    "-*•·●○◦▪▫■□◆◇►▶➢✓—–"
)
_PAREN_PREFIX_RE = re.compile(
    r"^[（(]\s*(?:[0-9]+|[A-Za-z]+|[一二三四五六七八九十百千零〇]+)\s*[）)]\s*"
)
_MULTI_NUM_PREFIX_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)+(?:[.、)）])?\s*")
_NUM_PREFIX_RE = re.compile(r"^[0-9]+[.、)）]\s*")
_CJK_NUM_PREFIX_RE = re.compile(r"^[一二三四五六七八九十百千零〇]+[、.)）]\s*")
_CHAPTER_PREFIX_RE = re.compile(
    r"^第\s*(?:[0-9]+|[一二三四五六七八九十百千零〇]+)\s*[章节条款部分]\s*"
)
_OPENER_PREFIXES = ("本章节", "本节", "本章")
_SCOPE_PREFIX_PATTERNS = (
    _PAREN_PREFIX_RE,
    _MULTI_NUM_PREFIX_RE,
    _NUM_PREFIX_RE,
    _CJK_NUM_PREFIX_RE,
    _CHAPTER_PREFIX_RE,
)


def _strip_opening_markers(value: str) -> str:
    while value:
        old = value
        value = value.lstrip()
        if value and value[0] in _LEADING_BULLETS:
            value = value[1:]
            continue
        for pattern in _SCOPE_PREFIX_PATTERNS:
            match = pattern.match(value)
            if match and match.end() > 0:
                value = value[match.end() :]
                break
        if value == old:
            break
    return value


def is_inline_scope_opener(text: str) -> bool:
    """Only a sentence-initial scope word opens an inline scope.

    Leading whitespace, simple numbering and bullets are allowed before the
    scope word; anything else (including a preceding sentence) is rejected.
    """
    value = unicodedata.normalize("NFKC", text or "").lstrip()
    value = _strip_opening_markers(value)
    return value.startswith(_OPENER_PREFIXES)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _requirement_field(requirement: Any, name: str) -> Any:
    if isinstance(requirement, dict):
        return requirement.get(name)
    return getattr(requirement, name, None)


def _select_anchor(ordinal: int, anchors: Sequence[Any]) -> dict | None:
    by_key: dict[str, dict] = {}
    by_ordinal: dict[int, dict] = {}
    for anchor in anchors or ():
        if not isinstance(anchor, dict):
            continue
        key = anchor.get("req_key")
        if _nonempty_str(key) and key not in by_key:
            by_key[key] = anchor
        anchor_ordinal = anchor.get("ordinal")
        if _is_int(anchor_ordinal) and anchor_ordinal not in by_ordinal:
            by_ordinal[anchor_ordinal] = anchor
    key = f"main:{ordinal}"
    if key in by_key:
        return by_key[key]
    if ordinal in by_ordinal:
        return by_ordinal[ordinal]
    # Positional fallback only for an anchor list that does not identify
    # anchors at all; otherwise a missing req_key must stay unmatched.
    if ordinal < len(anchors):
        candidate = anchors[ordinal]
        if (
            isinstance(candidate, dict)
            and not _nonempty_str(candidate.get("req_key"))
            and not _is_int(candidate.get("ordinal"))
        ):
            return candidate
    return None


def _word_location(locator: Any) -> dict[str, Any] | None:
    if not isinstance(locator, dict) or locator.get("format") != "docx":
        return None
    order = locator.get("order")
    if not _is_int(order):
        return None
    path = locator.get("section_path")
    if (
        not isinstance(path, (list, tuple))
        or not path
        or not all(isinstance(part, str) for part in path)
    ):
        return None
    if not _nonempty_str(locator.get("block_id")):
        return None
    return {
        "kind": "word",
        "order": order,
        "section_path": tuple(path),
        "block_id": locator.get("block_id"),
    }


def _region_row_map(block: dict) -> dict[int, int] | None:
    """Return ``absolute physical row -> relative row index`` when the region
    itself proves its physical rows."""
    rows = block.get("rows")
    if not isinstance(rows, (list, tuple)) or not rows:
        return None
    row_numbers = block.get("row_numbers")
    absolute: list[int] = []
    if row_numbers not in (None, []):
        if not isinstance(row_numbers, (list, tuple)):
            return None
        if len(row_numbers) != len(rows):
            return None
        if not all(_is_int(number) for number in row_numbers):
            return None
        absolute = list(row_numbers)
    else:
        # No clipped row-number list: the extractor's row_start plus the
        # actual rows still prove each physical row position.
        row_start = block.get("row_start", 1)
        if not _is_int(row_start):
            return None
        absolute = [row_start + rel for rel in range(len(rows))]
    if len(set(absolute)) != len(absolute):
        return None
    return {number: rel for rel, number in enumerate(absolute)}


def _header_signature(block: dict, rows: Sequence[Any], row_map: dict[int, int]) -> tuple:
    header_rows = block.get("header_rows")
    if isinstance(header_rows, (list, tuple)):
        header_rows_key = tuple(
            (type(item).__name__, str(item)) for item in header_rows
        )
    else:
        header_rows_key = ()
    headers = block.get("headers")
    metadata: list[tuple[str, ...]] = []
    if isinstance(headers, (list, tuple)):
        for header in headers:
            if not isinstance(header, dict):
                continue
            metadata.append(
                (
                    str(header.get("col", "")),
                    str(header.get("header_text") or ""),
                    str(header.get("unit") or ""),
                    str(header.get("col_letter") or ""),
                )
            )
    content: list[tuple[int, tuple[str, ...]]] = []
    if isinstance(header_rows, (list, tuple)):
        for absolute_row in header_rows:
            if not _is_int(absolute_row) or absolute_row not in row_map:
                continue
            rel_index = row_map[absolute_row]
            cells = rows[rel_index]
            if isinstance(cells, (list, tuple)):
                content.append(
                    (
                        absolute_row,
                        tuple("" if cell is None else str(cell).strip() for cell in cells),
                    )
                )
    return (header_rows_key, tuple(metadata), tuple(content))


def _main_excel_region(bundle: dict, locator: Any) -> dict | None:
    if not isinstance(locator, dict) or locator.get("format") != "xlsx":
        return None
    sheet = locator.get("sheet")
    row = locator.get("row")
    block_id = locator.get("block_id")
    if not _nonempty_str(sheet) or not _is_int(row) or not _nonempty_str(block_id):
        return None
    blocks = bundle.get("blocks") if isinstance(bundle, dict) else None
    if not isinstance(blocks, (list, tuple)):
        return None
    for block in blocks:
        if not isinstance(block, dict) or block.get("kind") != "sheet_region":
            continue
        candidate_id = block.get("block_id")
        if not _nonempty_str(candidate_id) or candidate_id != block_id:
            continue
        doc_id = block.get("doc_id")
        if doc_id != "main" and not (
            doc_id in (None, "") and block_id.startswith("main:")
        ):
            continue
        if block.get("sheet") != sheet:
            continue
        return block
    return None


def _excel_location(bundle: dict, locator: Any) -> dict[str, Any] | None:
    if not isinstance(locator, dict) or locator.get("format") != "xlsx":
        return None
    sheet = locator.get("sheet")
    row = locator.get("row")
    block_id = locator.get("block_id")
    if not _nonempty_str(sheet) or not _nonempty_str(block_id):
        return None
    if not _is_int(row):
        return None
    block = _main_excel_region(bundle, locator)
    if block is None:
        return None
    rows = block.get("rows")
    row_map = _region_row_map(block)
    if row_map is None or row not in row_map:
        return None
    return {
        "kind": "excel",
        "sheet": sheet,
        "row": row,
        "block_id": block_id,
        "region": block,
        "rows": rows,
        "row_map": row_map,
        "signature": _header_signature(block, rows, row_map),
    }


def _word_continuous(previous: dict, current: dict, bundle: dict) -> bool:
    if previous.get("kind") != "word" or current.get("kind") != "word":
        return False
    if previous["section_path"] != current["section_path"]:
        return False
    previous_order = previous["order"]
    current_order = current["order"]
    if current_order < previous_order:
        return False
    if current_order == previous_order:
        return True
    blocks = bundle.get("blocks") if isinstance(bundle, dict) else None
    if not isinstance(blocks, (list, tuple)):
        return True
    for block in blocks:
        if not isinstance(block, dict) or block.get("kind") != "heading":
            continue
        if block.get("doc_id") != "main":
            continue
        heading_order = block.get("order")
        if not _is_int(heading_order):
            continue
        if previous_order < heading_order <= current_order:
            return False
    return True


def _excel_continuous(
    previous: dict, current: dict, anchored_rows: set[int]
) -> bool:
    if previous.get("kind") != "excel" or current.get("kind") != "excel":
        return False
    if previous["sheet"] != current["sheet"]:
        return False
    if previous["block_id"] != current["block_id"]:
        return False
    if previous["signature"] != current["signature"]:
        return False
    previous_row = previous["row"]
    current_row = current["row"]
    if current_row < previous_row:
        return False
    if current_row == previous_row:
        return True
    row_map = current["row_map"]
    rows = current["rows"]
    interior = sorted(
        number for number in row_map if previous_row < number < current_row
    )
    # Every physical row between the anchors must be parsed/provable.
    if len(interior) != current_row - previous_row - 1:
        return False
    for number in interior:
        if number in anchored_rows:
            continue
        cells = rows[row_map[number]]
        if not isinstance(cells, (list, tuple)):
            return False
        if any(
            cell is not None and str(cell).strip() != "" for cell in cells
        ):
            return False
    return True


def build_section_slots(
    requirements: Sequence[Any], anchors: Sequence[dict], bundle: dict
) -> list[SectionSlot]:
    """Compute physical/logical scope slots in requirement ordinal order.

    Only existing anchor/block fields are read.  No reference role or target
    resolution happens here.
    """
    requirements = list(requirements or ())
    anchors = list(anchors or ())
    if not isinstance(bundle, dict):
        bundle = {}
    selected = [_select_anchor(index, anchors) for index in range(len(requirements))]

    # Rows belonging to any reliably placed Excel requirement are never
    # treated as unanchored separators, regardless of that requirement's
    # inline-opener status.
    anchored_by_block: dict[str, set[int]] = {}
    for anchor in selected:
        if anchor is None:
            continue
        locator = anchor.get("locator")
        location = _excel_location(bundle, locator)
        if location is None:
            continue
        anchored_by_block.setdefault(location["block_id"], set()).add(
            location["row"]
        )

    slots: list[SectionSlot] = []
    previous: dict[str, Any] | None = None
    for index, requirement in enumerate(requirements):
        anchor = selected[index]
        if anchor is not None:
            req_key = anchor.get("req_key")
            if not _nonempty_str(req_key):
                req_key = f"main:{index}"
            hlr_raw = anchor.get("hlr_id")
            if hlr_raw is None or hlr_raw == "":
                hlr_raw = _requirement_field(requirement, "requirement_id")
            if "raw_content" in anchor and anchor.get("raw_content") is not None:
                content_raw = anchor.get("raw_content")
            else:
                content_raw = _requirement_field(requirement, "content")
            locator = anchor.get("locator")
        else:
            req_key = f"main:{index}"
            hlr_raw = _requirement_field(requirement, "requirement_id")
            content_raw = _requirement_field(requirement, "content")
            locator = None
        text = "" if content_raw is None else str(content_raw)
        inline_opener = is_inline_scope_opener(text)

        location: dict[str, Any] | None = None
        if isinstance(locator, dict):
            word = _word_location(locator)
            if word is not None:
                location = word
            else:
                location = _excel_location(bundle, locator)

        if inline_opener:
            scope_id = f"inline:{req_key}"
            slot = SectionSlot(
                req_key=req_key,
                hlr_id="" if hlr_raw is None else str(hlr_raw),
                ordinal=index,
                scope_id=scope_id,
                inheritable=True,
                opens_scope=True,
                inline_opener=True,
            )
            if location is not None:
                previous = dict(location)
                previous["scope_id"] = scope_id
            else:
                previous = None
            slots.append(slot)
            continue

        if location is None:
            slots.append(
                SectionSlot(
                    req_key=req_key,
                    hlr_id="" if hlr_raw is None else str(hlr_raw),
                    ordinal=index,
                    scope_id=f"unplaced:{index}",
                    inheritable=False,
                    opens_scope=True,
                    inline_opener=False,
                )
            )
            previous = None
            continue

        continuous = False
        if previous is not None:
            if location["kind"] == "word":
                continuous = _word_continuous(previous, location, bundle)
            else:
                continuous = _excel_continuous(
                    previous,
                    location,
                    anchored_by_block.get(location["block_id"], set()),
                )
        if continuous:
            scope_id = previous["scope_id"]
            opens_scope = False
        else:
            scope_id = f"physical:{location['kind']}:{req_key}"
            opens_scope = True
        slots.append(
            SectionSlot(
                req_key=req_key,
                hlr_id="" if hlr_raw is None else str(hlr_raw),
                ordinal=index,
                scope_id=scope_id,
                inheritable=True,
                opens_scope=opens_scope,
                inline_opener=False,
            )
        )
        previous = dict(location)
        previous["scope_id"] = scope_id
    return slots


# ---------------------------------------------------------------------------
# Declaration gating
# ---------------------------------------------------------------------------

_DECLARATION_ROLES = frozenset({"explanatory", "referential"})
_DECLARATION_STATUSES = frozenset({"resolved", "partial"})


def collect_declaration_bindings(
    *,
    slot: SectionSlot,
    text: str,
    detections: Sequence[DetectedReference],
    declarations: Sequence[DeclarationTarget],
    readable_doc_ids: set[str],
) -> list[SubjectBinding]:
    """Collect only strict, normative declaration bindings for an inline
    scope opener.  Non-normative declarations never create bindings."""
    if not slot.inline_opener or not slot.inheritable:
        return []
    detections = list(detections or ())
    declarations = list(declarations or ())
    paired = pair_references_to_subjects(text or "", detections)

    detection_order: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, detection in enumerate(detections):
        ref_id = getattr(detection, "ref_id", None)
        if ref_id in paired and ref_id not in detection_order:
            detection_order[ref_id] = (index, detection)

    readable = readable_doc_ids if readable_doc_ids is not None else set()
    entries: list[tuple[int, int, SubjectBinding]] = []
    for decl_index, declaration in enumerate(declarations):
        ref_id = getattr(declaration, "ref_id", None)
        if not _nonempty_str(ref_id) or ref_id not in paired:
            continue
        role = getattr(declaration, "role", None)
        status = getattr(declaration, "status", None)
        if role not in _DECLARATION_ROLES or status not in _DECLARATION_STATUSES:
            continue
        if getattr(declaration, "concrete_table", None) is not True:
            continue
        target_doc_id = getattr(declaration, "target_doc_id", None)
        target_block_id = getattr(declaration, "target_block_id", None)
        if not _nonempty_str(target_doc_id) or not _nonempty_str(target_block_id):
            continue
        if target_doc_id == "main" or target_doc_id not in readable:
            continue
        target_locator = getattr(declaration, "target_locator", None)
        if not isinstance(target_locator, dict):
            continue
        mention = paired[ref_id]
        detection_index = detection_order[ref_id][0]
        binding = SubjectBinding(
            subject=mention.subject,
            subject_display=mention.raw,
            source_req_key=slot.req_key,
            source_hlr_id=slot.hlr_id,
            source_ref_id=ref_id,
            role=role,
            target_doc_id=target_doc_id,
            target_block_id=target_block_id,
            target_locator=dict(target_locator),
            scope_id=slot.scope_id,
        )
        entries.append((detection_index, decl_index, binding))

    grouped: dict[SubjectKey, list[tuple[int, int, SubjectBinding]]] = {}
    for entry in entries:
        grouped.setdefault(entry[2].subject, []).append(entry)

    chosen: list[tuple[int, int, SubjectBinding]] = []
    for group in grouped.values():
        targets = {
            (binding.target_doc_id, binding.target_block_id)
            for _, _, binding in group
        }
        if len(targets) != 1:
            # Conflicting concrete targets reject the whole subject group.
            continue
        chosen.append(min(group, key=lambda entry: (entry[0], entry[1])))
    chosen.sort(key=lambda entry: (entry[0], entry[1]))
    return [binding for _, _, binding in chosen]

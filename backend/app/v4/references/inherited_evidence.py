# -*- coding: utf-8 -*-
"""Single-table inherited evidence strategy (ADR-014 step 1, Task 3).

This module is the inheritance policy layered on top of the pure table kernel
(``table_kernel``) and the generic text candidate extractor
(``inherited_demands``).  It replaces the unique-row restriction of the legacy
strict extractor (``inherited_scope``) for *inherited evidence* only; the
legacy extractor stays untouched as the matching baseline projection.

Pipeline
--------
1. ``snapshot_table(block)`` builds columns, logical business rows and the
   table-level governance diagnostics (placeholders, merged continuations,
   repeated headers and exact adjacent duplicates are already resolved).
2. Structural preconditions: the subject must map to the table (caption,
   sheet, section path or an identity label) and rows must agree with the
   subject direction and with qualifier values (device / channel) that the
   requirement text explicitly mentions.  A row that conflicts is filtered,
   never reported as "absent".
3. Identity anchors are united (no unique-identity requirement):
   * table anchored - an identity label of the row (other than the subject
     itself) is mentioned in the requirement text;
   * text anchored - a generic demand candidate extracted from the text is
     mentioned as a table identity label.
4. All usable columns of every selected row are projected by ``row_fields``.
5. Candidates that hit no label at all become ``unmatched_items`` unless they
   are structural words (the subject, table title / number, qualifier values
   or the narrative qualifier mentions preceding the subject).
6. Safety caps: rows 100, assertions per row 64, total assertions 200,
   unmatched items 50, diagnostics 50.

Reason codes are restricted to ``INHERITED_ROWS``, ``INHERITED_PARTIAL`` and
``INHERITED_POINTER_ONLY``.  Folding exact duplicate physical rows and
skipping placeholder rows are successful governance and never downgrade the
reason on their own; their diagnostic (``INHERITED_DUPLICATE_ROWS_COLLAPSED``)
is non-degrading.  Any unmatched item, missing requested attribute, unmapped
attribute, ambiguity, identity conflict or truncation yields
``INHERITED_PARTIAL`` when trusted rows exist.  Without trusted rows the
result is ``INHERITED_POINTER_ONLY`` with no rows/assertions, but it may still
carry unmatched items and diagnostics.

No header, signal, message, system, table or business term is hard-coded here.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Sequence

from .inherited_demands import DemandCandidate, extract_demand_candidates
from .inherited_scope import (
    INHERITED_PARTIAL,
    INHERITED_POINTER_ONLY,
    INHERITED_ROWS,
    _NUMERIC_QUALIFIER_RE,
    _QUALIFIER_ROLES,
    InheritedEvidence,
    _collect_mentioned,
    _direction_ok,
    _distinguishing_label,
    _has_cjk,
    _label_mentioned,
    _norm_plain,
    _qualifier_matches,
    _requested_attributes,
    _subject_mapped_to_table_or_row,
)
from .scope import ATTR_KEYWORDS, ATTRIBUTE_CN_NAMES
from .section_inheritance import (
    _BARE_IDENTIFIER_RE,
    _DIRECTION_SUFFIXES,
    _extend_bare_end,
    extract_subject_mentions,
    normalize_subject,
)
from .table_kernel import (
    DUPLICATE_ROWS_COLLAPSED,
    LogicalRow,
    TableSnapshot,
    row_fields,
    snapshot_table,
)

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

MAX_ROWS = 100
MAX_ASSERTIONS_PER_ROW = 64
MAX_ASSERTIONS_TOTAL = 200
MAX_UNMATCHED = 50
MAX_DIAGNOSTICS = 50

IDENTITY_CONFLICT = "INHERITED_IDENTITY_CONFLICT"
AMBIGUOUS_MATCH = "INHERITED_AMBIGUOUS_MATCH"
TRUNCATED_ROWS = "INHERITED_TRUNCATED_ROWS"
TRUNCATED_FIELDS = "INHERITED_TRUNCATED_FIELDS"

#: Diagnostics that report successful governance and never downgrade alone.
NON_DEGRADING_DIAGNOSTICS = frozenset({DUPLICATE_ROWS_COLLAPSED})

_WHITESPACE_RE = re.compile(r"\s+")
# Generic table label prefix used only to peel a table number off a caption so
# the remaining title phrase can be recognised as a structural word.  It names
# no business entity; the block's own ``table_number`` is honoured as well.
_TABLE_LABEL_RE = re.compile(
    r"^\s*(?:(?:续|附)\s*)?(?:表|table|tab\.?|tbl)\s*"
    r"[0-9]+[A-Za-z]?(?:\s*[\-－—_.．]\s*[0-9]+[A-Za-z]?)*",
    re.IGNORECASE,
)
_ASCII_RUN_RE = re.compile(r"[a-z0-9_-]+")
# Generic caption decorations (continuation markers and edge punctuation) are
# layout, not business content.  They are stripped from both captions and
# references so that ``表12-1 温度状态表（续）``, ``表12-1 温度状态表。`` and the
# short form ``温度状态表`` name the same title concept.
_CAPTION_EDGE_PUNCT = "。．.，,；;：:、!！?？"
_CONTINUATION_PAREN_RE = re.compile(
    r"\(\s*(?:续(?:表)?\s*[0-9０-９一二三四五六七八九十零〇]*"
    r"|continued|cont\.?)\s*\)",
    re.IGNORECASE,
)
_CONTINUATION_WORD_RE = re.compile(
    r"续表\s*[0-9０-９一二三四五六七八九十零〇]*",
    re.IGNORECASE,
)
_TABLE_CONTINUED_PREFIX_RE = re.compile(
    r"^(?:续|附)(?=(?:表|table|tab|tbl))", re.IGNORECASE
)
_TABLE_HEAD_RE = re.compile(r"^(?:表|table|tab|tbl)", re.IGNORECASE)
# A numbered outline prefix in front of a table label (``4.1 表12-1 ...``).
_SECTION_PREFIX_RE = re.compile(
    r"^(?:第[0-9一二三四五六七八九十百零〇]+[章节篇部条][.、]?"
    r"|[0-9]+(?:[.．_-][0-9]+)*[.．、)]?)"
    r"(?=(?:续|附)?(?:表|table|tab\.?|tbl))",
    re.IGNORECASE,
)
# Arbitrary bracketed annotations are layout / editorial decoration of a
# caption or citation.  NFKC folds full-width ASCII brackets to their ASCII
# forms; the remaining pairs are CJK / typographic brackets.  Balanced
# groups are stripped generically (any content, nested or repeated).
_BRACKET_PAIRS = {
    "(": ")",
    "[": "]",
    "{": "}",
    "<": ">",
    "（": "）",
    "［": "］",
    "｛": "｝",
    "＜": "＞",
    "【": "】",
    "〔": "〕",
    "〖": "〗",
    "〘": "〙",
    "〚": "〛",
    "「": "」",
    "『": "』",
    "《": "》",
    "〈": "〉",
    "«": "»",
    "‹": "›",
    "⟦": "⟧",
    "⦅": "⦆",
    "⦇": "⦈",
    "⦉": "⦊",
    "⦋": "⦌",
    "⦍": "⦎",
    "⦏": "⦐",
    "⦑": "⦒",
    "⦓": "⦔",
    "⦕": "⦖",
    "⦗": "⦘",
}
_BRACKET_CLOSERS = frozenset(_BRACKET_PAIRS.values())


def _strip_balanced_brackets(text: str) -> str:
    """Remove every balanced bracket group, tolerating nesting and repeats."""
    if not text:
        return text
    stack: list[tuple[int, str]] = []
    removed = bytearray(len(text))
    for index, char in enumerate(text):
        if char in _BRACKET_PAIRS:
            stack.append((index, char))
        elif char in _BRACKET_CLOSERS:
            if stack and _BRACKET_PAIRS[stack[-1][1]] == char:
                opened, _opener = stack.pop()
                removed[opened : index + 1] = b"\x01" * (index + 1 - opened)
    if not any(removed):
        return text
    return "".join(
        char for index, char in enumerate(text) if not removed[index]
    )


def _balanced_group_end(text: str, position: int) -> int:
    """End index of a balanced bracket group starting at ``position``.

    Returns ``position`` itself when the opener is not closed, so an unmatched
    bracket is never treated as decoration.
    """
    if position >= len(text) or text[position] not in _BRACKET_PAIRS:
        return position
    stack = [_BRACKET_PAIRS[text[position]]]
    index = position + 1
    while index < len(text) and stack:
        char = text[index]
        if char in _BRACKET_PAIRS:
            stack.append(_BRACKET_PAIRS[char])
        elif char == stack[-1]:
            stack.pop()
        elif char in _BRACKET_CLOSERS:
            # A mismatched closer cannot belong to the group we opened.
            return position
        index += 1
    return index if not stack else position


def _canonical_title_compact(compact: str) -> str:
    """Strip generic caption decorations from a whitespace-free folded title."""
    text = _SECTION_PREFIX_RE.sub("", compact)
    text = _TABLE_CONTINUED_PREFIX_RE.sub("", text)
    text = _strip_balanced_brackets(text)
    text = _CONTINUATION_PAREN_RE.sub("", text)
    changed = True
    while changed and text:
        changed = False
        trimmed = text.strip(_CAPTION_EDGE_PUNCT)
        if trimmed != text:
            text = trimmed
            changed = True
        match = _CONTINUATION_WORD_RE.search(text)
        if (
            match is not None
            and match.start() > 0
            and match.end() == len(text)
        ):
            text = text[: match.start()]
            changed = True
    return text


def _title_decoration_end(compact: str, end: int) -> int:
    """Extend a title phrase over adjacent generic caption decorations."""
    position = end
    while position < len(compact):
        match = _CONTINUATION_PAREN_RE.match(compact, position)
        if match is not None and match.end() > position:
            position = match.end()
            continue
        match = _CONTINUATION_WORD_RE.match(compact, position)
        if match is not None and match.end() > position:
            position = match.end()
            continue
        group_end = _balanced_group_end(compact, position)
        if group_end > position:
            position = group_end
            continue
        if compact[position] in _CAPTION_EDGE_PUNCT:
            position += 1
            continue
        break
    return position


def _title_span_start(compact: str, start: int, phrase: str) -> int:
    """Include a generic ``续``/``附`` table prefix adjacent to the label."""
    if not _TABLE_HEAD_RE.match(phrase):
        return start
    position = start
    while position > 0 and compact[position - 1] in "续附":
        position -= 1
    return position

__all__ = [
    "AMBIGUOUS_MATCH",
    "IDENTITY_CONFLICT",
    "MAX_ASSERTIONS_PER_ROW",
    "MAX_ASSERTIONS_TOTAL",
    "MAX_DIAGNOSTICS",
    "MAX_ROWS",
    "MAX_UNMATCHED",
    "TRUNCATED_FIELDS",
    "TRUNCATED_ROWS",
    "extract_inherited_evidence",
]


def _pointer(
    unmatched_items: Sequence[dict[str, Any]] = (),
    diagnostics: Sequence[dict[str, Any]] = (),
) -> InheritedEvidence:
    return InheritedEvidence(
        INHERITED_POINTER_ONLY,
        [],
        list(unmatched_items),
        list(diagnostics),
    )


def _compact(value: Any) -> str:
    """NFKC, case-fold, whitespace removed."""
    folded = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return _WHITESPACE_RE.sub("", folded)


def _fold_with_origin(text: str) -> tuple[str, list[int]]:
    """Fold text like the shared matchers and map each folded char to its
    original character index, so occurrences can be located in the source."""
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        for out in unicodedata.normalize("NFKC", char).casefold():
            chars.append(out)
            origin.append(index)
    return "".join(chars), origin


def _compact_with_origin(text: str) -> tuple[str, list[int]]:
    """Compact-fold text while keeping an original-character origin map."""
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        for out in unicodedata.normalize("NFKC", char).casefold():
            if _WHITESPACE_RE.fullmatch(out):
                continue
            chars.append(out)
            origin.append(index)
    return "".join(chars), origin


def _is_ascii_word_char(char: str) -> bool:
    return char.isascii() and (char.isalnum() or char == "_")


def _span_fully_covered(start: int, end: int, coverage: bytearray) -> bool:
    if end <= start or start < 0 or end > len(coverage):
        return False
    return all(coverage[index] for index in range(start, end))


def _folded_spans(
    folded: str, origin: Sequence[int], needle: str
) -> list[tuple[int, int]]:
    """Original-coordinate spans where ``needle`` occurs in ``folded``.

    Matching mirrors the shared CJK / technical-token rules: a CJK needle is
    an exact substring of at least two characters; any other needle must be
    alphanumeric and sit on ASCII word boundaries.
    """
    if not folded or not needle or not origin:
        return []
    spans: list[tuple[int, int]] = []
    if _has_cjk(needle):
        if len(needle) < 2:
            return []
        start = folded.find(needle)
        while start != -1:
            spans.append((origin[start], origin[start + len(needle) - 1] + 1))
            start = folded.find(needle, start + 1)
        return spans
    if not any(char.isalnum() for char in needle):
        return []
    pattern = r"(?<![a-z0-9_])" + re.escape(needle) + r"(?![a-z0-9_])"
    for match in re.finditer(pattern, folded):
        spans.append((origin[match.start()], origin[match.end() - 1] + 1))
    return spans


def _identity_key(row: LogicalRow) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((str(k), str(v)) for k, v in row.identity.items()))


# ---------------------------------------------------------------------------
# Structural words: subject, table title / number, qualifiers
# ---------------------------------------------------------------------------


class _TitleProfile:
    """Recognises table titles and table numbers derived from block metadata."""

    def __init__(self, block: dict[str, Any]) -> None:
        self.compact_forms: set[str] = set()
        # Caption / title / sheet phrases derived from this block's metadata
        # whose textual occurrences are structural noise for label anchoring.
        self.noise_phrases: set[str] = set()
        self.ascii_tokens: set[str] = set()
        texts: list[str] = []
        for key in ("caption", "title", "table_title"):
            value = block.get(key)
            if isinstance(value, str) and value.strip():
                texts.append(value)
        sheet = block.get("sheet")
        if isinstance(sheet, str) and sheet.strip():
            texts.append(sheet)
        number = block.get("table_number")
        if isinstance(number, (str, int)) and not isinstance(number, bool):
            number_compact = _compact(number)
            if number_compact:
                self.compact_forms.add(number_compact)
                self.noise_phrases.add(number_compact)
                for prefix in ("表", "table", "tab", "tbl"):
                    self.compact_forms.add(prefix + number_compact)
                    self.noise_phrases.add(prefix + number_compact)
        for text in texts:
            folded = unicodedata.normalize("NFKC", text).casefold()
            compact = _WHITESPACE_RE.sub("", folded)
            if not compact:
                continue
            self._add_phrase(compact)
            canonical = _canonical_title_compact(compact)
            if canonical:
                self._add_phrase(canonical)
                canonical_match = _TABLE_LABEL_RE.match(canonical)
                if canonical_match is not None:
                    canonical_label = canonical[: canonical_match.end()]
                    if canonical_label:
                        self._add_phrase(canonical_label)
                    canonical_tail = canonical[canonical_match.end() :]
                    if canonical_tail:
                        self._add_phrase(canonical_tail)
            for token in _ASCII_RUN_RE.findall(folded):
                if any(char.isalpha() for char in token):
                    self.ascii_tokens.add(token)
            stripped = folded.strip()
            match = _TABLE_LABEL_RE.match(stripped)
            if match is not None:
                label_compact = _WHITESPACE_RE.sub("", match.group(0))
                if label_compact:
                    self._add_phrase(label_compact)
                    label_canonical = _canonical_title_compact(label_compact)
                    if label_canonical:
                        self._add_phrase(label_canonical)
                tail_compact = _WHITESPACE_RE.sub("", stripped[match.end():].strip())
                if tail_compact:
                    self._add_phrase(tail_compact)
                    tail_canonical = _canonical_title_compact(tail_compact)
                    if tail_canonical:
                        self._add_phrase(tail_canonical)

    def _add_phrase(self, phrase: str) -> None:
        if phrase:
            self.compact_forms.add(phrase)
            self.noise_phrases.add(phrase)

    def is_structural(self, candidate: DemandCandidate) -> bool:
        compact = _compact(candidate.normalized)
        if not compact:
            return True
        if compact in self.compact_forms:
            return True
        canonical = _canonical_title_compact(compact)
        if canonical and canonical in self.compact_forms:
            return True
        if (
            compact.isascii()
            and any(char.isalpha() for char in compact)
            and compact in self.ascii_tokens
        ):
            return True
        return False

    def noise_spans(self, text: str) -> list[tuple[int, int]]:
        """Original-coordinate spans of title / table-number occurrences."""
        compact, origin = _compact_with_origin(text)
        if not compact:
            return []
        spans: list[tuple[int, int]] = []
        for phrase in self.noise_phrases:
            if len(phrase) < 2:
                continue
            start = compact.find(phrase)
            while start != -1:
                end = start + len(phrase)
                # ASCII letters/digits at a phrase edge must sit on token
                # boundaries, so a title word never masks part of a longer
                # technical identifier that merely contains it.
                inside_left = (
                    _is_ascii_word_char(phrase[0])
                    and start > 0
                    and _is_ascii_word_char(compact[start - 1])
                )
                inside_right = (
                    _is_ascii_word_char(phrase[-1])
                    and end < len(compact)
                    and _is_ascii_word_char(compact[end])
                )
                if not (inside_left or inside_right):
                    span_start = _title_span_start(compact, start, phrase)
                    span_end = _title_decoration_end(compact, end)
                    spans.append(
                        (origin[span_start], origin[span_end - 1] + 1)
                    )
                start = compact.find(phrase, start + 1)
        return spans


def _qualifier_forms(rows: Sequence[LogicalRow]) -> set[str]:
    """Normalised values carried by qualifier / direction role columns."""
    forms: set[str] = set()
    roles = (*_QUALIFIER_ROLES, "direction")
    for row in rows:
        role_values = row.role_values or {}
        for role in roles:
            for raw in role_values.get(role, ()) or ():
                norm = _norm_plain(raw)
                if norm:
                    forms.add(norm)
                core = _norm_plain(normalize_subject(raw).core)
                if core:
                    forms.add(core)
    return forms


def _qualifier_values(rows: Sequence[LogicalRow]) -> set[str]:
    """Normalised raw values carried by qualifier / direction role columns."""
    values: set[str] = set()
    roles = (*_QUALIFIER_ROLES, "direction")
    for row in rows:
        role_values = row.role_values or {}
        for role in roles:
            for raw in role_values.get(role, ()) or ():
                norm = _norm_plain(raw)
                if norm:
                    values.add(norm)
    return values


def _qualifier_value_spans(
    text: str,
    folded: str,
    origin: Sequence[int],
    qualifier_values: set[str],
) -> list[tuple[int, int]]:
    """Spans where a usable qualifier value is mentioned in the text.

    Mirrors ``inherited_scope._qualifier_mentioned``: numeric-only values and
    single-character values are never inferred as qualifiers; CJK values are
    substring matches on whitespace-free text, technical values tolerate
    whitespace between characters but keep token boundaries.
    """
    spans: list[tuple[int, int]] = []
    if not folded or not origin or not qualifier_values:
        return spans
    compact, compact_origin = _compact_with_origin(text)
    for value in qualifier_values:
        if len(value) < 2 or _NUMERIC_QUALIFIER_RE.fullmatch(value):
            continue
        if _has_cjk(value):
            spans.extend(_folded_spans(compact, compact_origin, value))
            continue
        if not any(char.isalnum() for char in value):
            continue
        body = r"\s*".join(re.escape(char) for char in value)
        pattern = r"(?<![a-z0-9_])" + body + r"(?![a-z0-9_])"
        for match in re.finditer(pattern, folded):
            spans.append((origin[match.start()], origin[match.end() - 1] + 1))
    return spans


def _mention_is_narrative(text: str, mention: Any, start: int, end: int) -> bool:
    """Whether the shared extractor actually gave a mention narrative shape.

    Bracketed mentions and bare identifiers to which the extractor appended a
    generic suffix / direction marker (``OTHER_Z9消息``) are topical narrative
    references.  A plain strong identifier is ordinary demand text even when
    shared normalization later peels a generic word that was part of the raw
    token itself (``TEMP_DATA`` -> ``temp_``); that suffix was never appended
    by the extractor.
    """
    if not (0 <= start < len(text)):
        return False
    if text[start] in "<＜（(":
        return True
    base = _BARE_IDENTIFIER_RE.match(text, start)
    if base is None:
        return False
    token_end = base.end()
    if _extend_bare_end(text, token_end) > token_end:
        return True
    return mention.raw != base.group(0)


# Sender / source attribution grammar around a bound subject mention.  These
# are closed sets of generic Chinese role nouns and function verbs, never
# business terms.  An adjacent identifier is structural only when the syntax
# between it and the bound subject actually says it is the sender or source
# (``X设备发送的<Y>`` / ``由X发送的Y`` / ``来自X的Y`` / ``X上报的Y``).
_ACTOR_ROLE_TOKENS = tuple(
    sorted(
        {
            "设备", "设备端", "系统", "子系统", "分系统", "模块", "单元",
            "节点", "计算机", "控制器", "处理器", "终端", "装置", "组件",
            "部件", "器件", "传感器", "仪表", "电台", "板卡", "平台",
            "站点", "基站", "主机", "从机", "服务器", "客户端", "发送方",
            "发送端", "发送设备", "信号源", "数据源", "信息源", "消息源",
            "源", "端", "机",
        },
        key=len,
        reverse=True,
    )
)
_ACTOR_SOURCE_VERBS = tuple(
    sorted(
        {
            "发送", "发出", "发来", "发回", "发往", "发给", "发送给",
            "上报", "报送", "报出", "报来", "报告", "汇报", "上报给",
            "输出", "输入", "提供", "供给", "供应", "产生", "生成", "发布",
            "推送", "传输", "传送", "传递", "转发来", "转发", "回传",
            "反馈", "给出", "传给", "交给", "广播", "播发", "下发",
            "传来", "传回", "送来", "采集", "获取", "测量", "检测",
            "感测", "投递", "提交", "呈报",
        },
        key=len,
        reverse=True,
    )
)
_ACTOR_SOURCE_PREPOSITIONS = (
    "来自于", "来源于", "来自", "发自", "经由", "通过", "由", "从",
)
_ACTOR_ORIGIN_ONLY_PREPOSITIONS = frozenset({"来自于", "来源于", "来自", "发自"})


def _actor_gap_compact(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value)
    return _WHITESPACE_RE.sub("", folded)


def _actor_only_roles(text: str) -> bool:
    if not text:
        return True
    remaining = text
    count = 0
    while remaining:
        for role in _ACTOR_ROLE_TOKENS:
            if remaining.startswith(role):
                remaining = remaining[len(role) :]
                count += 1
                break
        else:
            return False
        if count > 4:
            return False
    return True


def _actor_body_is_attribution(body: str, *, verb_required: bool) -> bool:
    """Whether a gap body (without trailing ``的``) is ``roles + verb``."""
    if not body:
        return not verb_required
    for verb in _ACTOR_SOURCE_VERBS:
        if not body.endswith(verb):
            continue
        head = body[: -len(verb)]
        if head.endswith("所"):
            head = head[:-1]
        if _actor_only_roles(head):
            return True
    if not verb_required and _actor_only_roles(body):
        return True
    return False


def _actor_preposition_before(text: str, start: int) -> str | None:
    prefix = _actor_gap_compact(text[:start])
    for marker in _ACTOR_SOURCE_PREPOSITIONS:
        if prefix.endswith(marker):
            return marker
    return None


def _mention_is_bound_sender(
    text: str,
    start: int,
    end: int,
    subject_starts: Sequence[int],
) -> bool:
    """Whether the mention at ``[start, end)`` is the sender/source of the
    nearest bound subject mention that follows it.

    Post-posed attribution (``X设备发送的<Y>``) requires an explicit generic
    source verb and the attributive ``的``.  Pre-posed attribution additionally
    admits a source preposition (``由X发送的Y`` / ``来自X的Y``).  A plain
    strong identifier before or after the subject, or a possessive without a
    source marker, never satisfies this grammar and stays reportable.
    """
    following = [value for value in subject_starts if value >= end]
    if not following:
        return False
    gap = _actor_gap_compact(text[end : min(following)])
    if not gap.endswith("的"):
        return False
    body = gap[:-1]
    marker = _actor_preposition_before(text, start)
    if marker is None:
        return bool(body) and _actor_body_is_attribution(
            body, verb_required=True
        )
    if _actor_body_is_attribution(body, verb_required=True):
        return True
    if marker in _ACTOR_ORIGIN_ONLY_PREPOSITIONS:
        return _actor_only_roles(body)
    return False


def _mention_noise_spans(
    text: str, subject_core: str, qualifier_forms: set[str]
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Return ``(structural noise spans, pre-subject structural spans)``.

    Subject mentions and qualifier mentions are structural wherever they
    occur.  Any other mention is a narrative / topical reference only when it
    carries subject-like morphology (it is bracketed, or the shared extractor
    expanded a generic suffix / direction marker) and strictly precedes the
    bound subject mention.  A strong identifier used as the sender / source
    of that bound subject (``X设备发送的<Y>`` / ``来自X的Y`` ...) is likewise
    attribution grammar, not a demand item.  Any other bare strong technical
    identifier is ordinary demand text regardless of position and stays
    reportable.
    """
    if not subject_core:
        return [], []
    try:
        mentions = extract_subject_mentions(text)
    except (AttributeError, TypeError, ValueError):
        return [], []
    subject_start_values = [
        mention.span[0]
        for mention in mentions
        if _norm_plain(mention.subject.core) == subject_core
        and mention.span[0] < mention.span[1]
    ]
    subject_start = min(subject_start_values) if subject_start_values else None
    noise: list[tuple[int, int]] = []
    pre_subject: list[tuple[int, int]] = []
    for mention in mentions:
        start, end = mention.span
        if start >= end:
            continue
        core = _norm_plain(mention.subject.core)
        raw_norm = _norm_plain(mention.raw)
        if core == subject_core:
            noise.append((start, end))
            continue
        if core in qualifier_forms or raw_norm in qualifier_forms:
            noise.append((start, end))
            if subject_start is not None and end <= subject_start:
                pre_subject.append((start, end))
            continue
        if subject_start is not None and end <= subject_start:
            if _mention_is_narrative(text, mention, start, end):
                noise.append((start, end))
                pre_subject.append((start, end))
                continue
            if _mention_is_bound_sender(
                text, start, end, subject_start_values
            ):
                noise.append((start, end))
                pre_subject.append((start, end))
    return noise, pre_subject


def _noise_coverage(
    text: str,
    *,
    folded: str,
    origin: Sequence[int],
    title_profile: _TitleProfile,
    qualifier_values: set[str],
    mention_spans: Sequence[tuple[int, int]],
    subject_core: str,
) -> bytearray:
    """Mark original characters that belong to structural noise spans."""
    coverage = bytearray(len(text))
    spans: list[tuple[int, int]] = list(mention_spans)
    # Subject names are compared whitespace-insensitively on compact text so
    # a spaced display of the same subject is still structural noise.
    compact, compact_origin = _compact_with_origin(text)
    spans.extend(_folded_spans(compact, compact_origin, subject_core))
    spans.extend(_qualifier_value_spans(text, folded, origin, qualifier_values))
    spans.extend(title_profile.noise_spans(text))
    for start, end in spans:
        left = max(0, start)
        right = min(len(text), end)
        if left < right:
            coverage[left:right] = b"\x01" * (right - left)
    return coverage


def _column_schema_terms(column: Any) -> set[str]:
    """Normalised header / attribute / shared aliases carried by one column."""
    terms: set[str] = set()

    def _add(value: Any) -> None:
        norm = _norm_plain(value)
        if norm:
            terms.add(norm)

    _add(column.header_text)
    _add(column.attribute)
    canonical = str(column.canonical or "")
    if canonical:
        _add(canonical)
        _add(ATTRIBUTE_CN_NAMES.get(canonical, ""))
        for alias in ATTR_KEYWORDS.get(canonical, ()):
            _add(alias)
    return terms


def _schema_terms(
    snapshot: TableSnapshot, requested: Sequence[str]
) -> set[str]:
    """Column headers / attributes / shared aliases that name the schema."""
    terms: set[str] = set()
    for column in snapshot.columns:
        terms.update(_column_schema_terms(column))
    for attribute in requested:
        norm = _norm_plain(attribute)
        if norm:
            terms.add(norm)
        cn_name = _norm_plain(ATTRIBUTE_CN_NAMES.get(attribute, ""))
        if cn_name:
            terms.add(cn_name)
        for alias in ATTR_KEYWORDS.get(attribute, ()):
            norm_alias = _norm_plain(alias)
            if norm_alias:
                terms.add(norm_alias)
    return terms


def _header_related_to_requested(value: Any, requested: Sequence[str]) -> bool:
    """Whether an uncanonicalised header is a generic head noun of a shared
    requested attribute synonym (``类型`` inside ``数据类型``).

    A synonym that merely extends the attribute's primary name (``周期`` ->
    ``周期时间``) is a compound specialisation: its trailing noun is not by
    itself a name for the requested attribute, so it does not make every
    column ending in that noun requested.
    """
    header = _norm_plain(value)
    if len(header) < 2:
        return False
    for attribute in requested:
        primary = _norm_plain(ATTRIBUTE_CN_NAMES.get(attribute, ""))
        for alias in ATTR_KEYWORDS.get(attribute, ()):
            norm = _norm_plain(alias)
            if len(norm) <= len(header) or not norm.endswith(header):
                continue
            if primary and norm.startswith(primary):
                continue
            return True
    return False


def _header_is_canonical_shorthand(value: Any) -> bool:
    """Whether a raw header is a specific head noun of a shared attribute
    synonym, without being a mere trailing word of that attribute's primary
    name.

    ``类型`` is the specific head of ``数据类型`` (DataFormatType); ``状态`` is
    only the generic tail already contained in the primary name ``一状态`` and
    therefore is not a shorthand for that attribute.  ``时间`` is likewise not
    promoted from the compound specialisation ``周期时间`` of ``周期``.
    """
    header = _norm_plain(value)
    if len(header) < 2:
        return False
    for canonical in ATTR_KEYWORDS:
        primary = _norm_plain(ATTRIBUTE_CN_NAMES.get(canonical, ""))
        if primary and primary.endswith(header):
            continue
        for alias in ATTR_KEYWORDS.get(canonical, ()):
            norm = _norm_plain(alias)
            if len(norm) <= len(header) or not norm.endswith(header):
                continue
            if primary and norm.startswith(primary):
                continue
            return True
    return False


def _requested_schema_terms(
    snapshot: TableSnapshot, requested: Sequence[str]
) -> set[str]:
    """Schema terms that may carry a bare (no ``等``) generic tail.

    Only concepts tied to the requested attribute scope qualify: direct
    requested attributes / shared names; canonical columns resolving them; raw
    headers whose head noun is a specific synonym of a requested attribute; and
    raw headers that are a specific known canonical shorthand (the raw ``类型``
    column in an uncanonicalised schema).  With an empty or unrelated scope no
    arbitrary header label is promoted to a schema-only tail.
    """
    if not requested:
        return set()
    terms: set[str] = set()
    for attribute in requested:
        norm = _norm_plain(attribute)
        if norm:
            terms.add(norm)
        cn_name = _norm_plain(ATTRIBUTE_CN_NAMES.get(attribute, ""))
        if cn_name:
            terms.add(cn_name)
        for alias in ATTR_KEYWORDS.get(attribute, ()):
            norm_alias = _norm_plain(alias)
            if norm_alias:
                terms.add(norm_alias)
    requested_norms = {_norm_plain(attribute) for attribute in requested}
    for column in snapshot.columns:
        canonical = str(column.canonical or "")
        related = bool(
            canonical and _norm_plain(canonical) in requested_norms
        )
        if not related and not canonical:
            attribute_norm = _norm_plain(column.attribute)
            related = bool(attribute_norm and attribute_norm in requested_norms)
        if not related:
            related = _header_related_to_requested(
                column.header_text, requested
            ) or _header_related_to_requested(column.attribute, requested)
        if not related and not canonical:
            related = _header_is_canonical_shorthand(
                column.header_text
            ) or _header_is_canonical_shorthand(column.attribute)
        if related:
            terms.update(_column_schema_terms(column))
    return terms


# Generic requirement grammar around an inline schema enumeration.  These are
# closed sets of Chinese function words / generalized category nouns, never
# business vocabulary.
_SCHEMA_CONNECTOR_MODAL_TOKENS = tuple(
    sorted(
        {
            "并且", "而且", "以及", "同时", "另外", "此外", "进而", "从而",
            "应当", "应该", "必须", "必需", "需要", "须要", "能够", "可以",
            "应能够", "应可以", "应能", "应可", "并", "且", "还", "也", "均", "都", "则", "又",
            "再", "应", "需", "须", "要", "可", "能",
        },
        key=len,
        reverse=True,
    )
)
_SCHEMA_DEGREE_ADVERBS = tuple(
    sorted(
        {
            "严格", "完全", "充分", "全面", "全部", "逐项", "逐一", "逐个",
            "切实", "尽量", "尽可能", "确保", "保证", "保障", "认真",
            "有效", "彻底", "准确", "正确", "完整", "规范", "统一", "一致",
            "一律", "始终", "一直", "持续", "着力", "着重", "重点", "优先",
            "强制", "自觉", "主动", "积极", "及时", "按时", "按期", "按需",
            "基本", "大体", "真正", "确实", "一一",
        },
        key=len,
        reverse=True,
    )
)
_SCHEMA_PREFIX_TOKENS = tuple(
    sorted(
        set(_SCHEMA_CONNECTOR_MODAL_TOKENS)
        | set(_SCHEMA_DEGREE_ADVERBS)
        | {"地"},
        key=len,
        reverse=True,
    )
)
_SCHEMA_PREDICATE_VERBS = tuple(
    sorted(
        {
            "包含", "包括", "含有", "满足", "符合", "具备", "具有", "达到",
            "遵守", "遵循", "执行", "施行", "实行", "落实", "做到", "确保",
            "保证", "保障", "支持", "响应", "适应", "服从", "依照", "按照",
            "依据", "参照", "采用", "使用", "应用", "坚持",
        },
        key=len,
        reverse=True,
    )
)
_GENERIC_SCHEMA_TAIL_NOUNS = tuple(
    sorted(
        {
            "要求", "参数", "属性", "指标", "特性", "特征", "要素", "条件",
            "内容", "信息", "项目", "规定", "规范", "方面", "需求", "说明",
            "定义", "项", "字段", "规格", "规则", "标准", "准则", "条款",
            "清单", "列表", "能力", "范围",
            # Generic requirement-taxonomy compounds.  Specific-sounding
            # combinations (e.g. ``配置信息`` / ``状态信息``) are deliberately
            # absent so real gaps after a requested attribute stay reportable.
            "技术要求", "技术指标", "技术参数", "技术条件", "技术规范",
            "技术标准", "技术特性", "技术能力",
            "性能指标", "性能要求", "性能参数", "性能特性", "性能标准",
            "功能要求", "功能指标", "功能参数", "功能特性", "功能规范",
            "业务要求", "业务指标", "业务规则", "业务参数", "业务规范",
            "接口要求", "接口指标", "接口参数", "接口规范", "接口定义",
            "格式要求", "格式指标", "格式参数", "格式规范", "格式定义",
            "数据项", "数据要求", "数据内容", "数据参数", "数据规格",
            "配置项", "配置要求", "配置参数", "配置规格",
            "约束条件", "约束要求", "约束规则", "约束指标",
            "限定条件", "限定要求", "限定参数",
            "前提条件", "前提要求", "边界条件", "边界要求", "边界参数",
            "规格要求", "规格指标", "规格参数", "标准要求", "规则要求",
            "设计指标", "设计参数", "设计约束", "设计条件", "设计规范",
            "质量指标", "质量要求", "质量特性", "可靠性要求", "可靠性指标",
            "安全性要求", "安全要求", "安全指标", "测试要求", "验证要求",
            "检验要求", "验收要求", "使用要求", "操作要求", "维护要求",
            "管理要求", "环境要求",
        },
        key=len,
        reverse=True,
    )
)
_GENERIC_SCHEMA_TAIL_MODIFIERS = (
    "相关", "相应", "有关", "其他", "其它", "各项", "各类", "各个",
    "关键", "主要", "基本", "通用", "具体", "详细", "各",
)


def _is_generic_schema_prefix(prefix: str) -> bool:
    """Whether ``prefix`` is connectors/modals + optional degree or scope
    adverbs (optionally ``地``) + a generic predicate verb."""
    if not prefix:
        return False
    for verb in _SCHEMA_PREDICATE_VERBS:
        if not prefix.endswith(verb):
            continue
        head = prefix[: -len(verb)]
        while head:
            for token in _SCHEMA_PREFIX_TOKENS:
                if head.startswith(token):
                    head = head[len(token):]
                    break
            else:
                return False
        return True
    return False


def _is_generic_schema_tail(remainder: str) -> bool:
    """Whether an attached suffix is a closed generic category wrapper.

    Empty suffix, explicit ``等``/``等等``, optional ``的``, a generic modifier
    and one or two generic category nouns (``要求`` / ``相关技术要求`` /
    ``方面`` / ``参数`` / ``字段`` ...) are accepted.  Real names that merely
    begin with ``等`` leave a non-generic remainder (for example ``等价物`` /
    ``等待时间`` / ``等同性`` / ``等级`` / ``校准``) and are never swallowed.
    """
    if not remainder:
        return True
    rest = remainder
    had_etc = False
    for token in ("等等", "等"):
        if rest.startswith(token):
            rest = rest[len(token):]
            had_etc = True
            break
    if not rest:
        return had_etc
    nouns = 0
    while rest:
        if rest.startswith("的"):
            rest = rest[1:]
            if not rest:
                return False
        for modifier in _GENERIC_SCHEMA_TAIL_MODIFIERS:
            if rest.startswith(modifier):
                rest = rest[len(modifier):]
                if rest.startswith("的"):
                    rest = rest[1:]
                break
        matched = ""
        for noun in _GENERIC_SCHEMA_TAIL_NOUNS:
            if rest.startswith(noun):
                matched = noun
                break
        if not matched:
            return False
        rest = rest[len(matched):]
        nouns += 1
        if nouns > 2:
            return False
    return nouns >= 1


def _is_schema_term(
    surface: str,
    schema_terms: set[str],
    requested_terms: set[str] | None = None,
) -> bool:
    """Whether a candidate names an existing/requested schema concept.

    Exact matches cover raw headers, canonical attributes and their shared
    aliases.  Inline unquoted enumerations may attach generic requirement
    grammar to the same concept: connectors / modals + degree or scope adverbs
    + predicate (``应严格满足`` / ``并完全符合`` / ``需要逐项遵守`` ...) before
    the term, and a closed generic category tail (``要求`` / ``等参数`` /
    ``等方面的技术要求`` ...) after it.

    A bare tail without explicit ``等`` is schema-only grammar only when the
    base term is actually tied to the requested attribute scope; an explicit
    ``等...`` enumeration summary is structural regardless of scope.  Real
    names that merely share a header prefix are never swallowed.
    """
    norm = _norm_plain(surface)
    if not norm:
        return False
    if norm in schema_terms:
        return True
    requested = requested_terms or set()
    terms = sorted(
        (term for term in schema_terms if len(term) >= 2),
        key=len,
        reverse=True,
    )
    for term in terms:
        start = norm.find(term)
        while start != -1:
            prefix = norm[:start]
            remainder = norm[start + len(term):]
            if (
                (prefix or remainder)
                and (not prefix or _is_generic_schema_prefix(prefix))
                and _is_generic_schema_tail(remainder)
            ):
                if (
                    not remainder
                    or remainder.startswith("等")
                    or term in requested
                ):
                    return True
            start = norm.find(term, start + 1)
    return False


def _is_subject_candidate(candidate: DemandCandidate, subject_core: str) -> bool:
    if not subject_core:
        return False
    if _norm_plain(candidate.surface) == subject_core:
        return True
    core = _norm_plain(normalize_subject(candidate.surface).core)
    return bool(core) and core == subject_core


def _is_noise_candidate(
    candidate: DemandCandidate,
    *,
    title_profile: _TitleProfile,
    qualifier_forms: set[str],
    mention_spans: Sequence[tuple[int, int]],
    schema_terms: set[str],
    requested_terms: set[str],
) -> bool:
    """Whether a candidate that hits no label is a structural word or schema term.

    Only called for candidates that matched no table identity label, so a
    genuine label hit is never discarded because its surface also happens to
    look like a title word, qualifier value or attribute concept.  Schema
    terms affect this unmatched determination only, never row matching.
    """
    norm = _norm_plain(candidate.surface)
    if norm and norm in qualifier_forms:
        return True
    core = _norm_plain(normalize_subject(candidate.surface).core)
    if core and core in qualifier_forms:
        return True
    if title_profile.is_structural(candidate):
        return True
    if _is_schema_term(candidate.surface, schema_terms, requested_terms):
        return True
    start, end = candidate.span
    for span_start, span_end in mention_spans:
        if start < span_end and span_start < end:
            return True
    return False


# ---------------------------------------------------------------------------
# Row-level matching helpers
# ---------------------------------------------------------------------------


def _label_hits_outside_noise(
    label: Any,
    folded: str,
    origin: Sequence[int],
    coverage: bytearray,
    offset: int = 0,
) -> bool:
    """Whether any occurrence of ``label`` lies outside structural noise.

    An occurrence fully covered by noise spans is not an identity mention.  A
    genuine longer label that only partially overlaps noise keeps an uncovered
    part and still anchors.  ``offset`` maps local folded coordinates (for a
    candidate surface) back into the full requirement text.
    """
    needle = unicodedata.normalize("NFKC", str(label or "")).strip().casefold()
    return any(
        not _span_fully_covered(offset + start, offset + end, coverage)
        for start, end in _folded_spans(folded, origin, needle)
    )


def _anchored_label_surfaces(
    row: LogicalRow,
    folded: str,
    origin: Sequence[int],
    coverage: bytearray,
    subject_core: str,
) -> list[str]:
    """Identity labels of ``row`` mentioned outside structural noise."""
    surfaces: list[str] = []
    for label in row.labels or ():
        if label in surfaces:
            continue
        if _distinguishing_label(
            label, subject_core
        ) and _label_hits_outside_noise(label, folded, origin, coverage):
            surfaces.append(label)
    return surfaces


def _candidate_hits_row(
    candidate: DemandCandidate,
    row: LogicalRow,
    subject_core: str,
    coverage: bytearray,
) -> bool:
    local_folded, local_origin = _fold_with_origin(candidate.surface)
    offset = candidate.span[0] if candidate.span else 0
    for label in row.labels or ():
        if _distinguishing_label(
            label, subject_core
        ) and _label_hits_outside_noise(
            label, local_folded, local_origin, coverage, offset
        ):
            return True
    return False


def _row_admissible(
    row: LogicalRow,
    *,
    subject_direction: str,
    has_direction: bool,
    mentioned_devices: set[str],
    mentioned_channels: set[str],
) -> bool:
    if not _direction_ok(row, subject_direction, has_direction):
        return False
    if not _qualifier_matches(row, "device", mentioned_devices):
        return False
    if not _qualifier_matches(row, "channel", mentioned_channels):
        return False
    return True


def _snapshot_diagnostics(snapshot: TableSnapshot) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for diagnostic in snapshot.diagnostics or ():
        if not isinstance(diagnostic, dict):
            continue
        code = diagnostic.get("code")
        if code != DUPLICATE_ROWS_COLLAPSED:
            continue
        raw_keys = diagnostic.get("row_keys")
        if not isinstance(raw_keys, (list, tuple)):
            continue
        row_keys = [key for key in raw_keys if isinstance(key, str) and key]
        out.append({"code": DUPLICATE_ROWS_COLLAPSED, "row_keys": row_keys})
    return out


def _capped_diagnostics(diagnostics: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bound diagnostics to the quota, keeping degrading signals first.

    Non-degrading governance entries (duplicate-row folding) may fill only the
    slots left after every degrading diagnostic, so they can never displace
    truncation / ambiguity / conflict signals.  Retained entries keep their
    original deterministic order.
    """
    items = [
        {"code": diagnostic["code"], "row_keys": list(diagnostic["row_keys"])}
        for diagnostic in diagnostics
    ]
    if len(items) <= MAX_DIAGNOSTICS:
        return items
    degrading = [
        index
        for index, item in enumerate(items)
        if item["code"] not in NON_DEGRADING_DIAGNOSTICS
    ]
    non_degrading = [
        index
        for index, item in enumerate(items)
        if item["code"] in NON_DEGRADING_DIAGNOSTICS
    ]
    if len(degrading) >= MAX_DIAGNOSTICS:
        kept = set(degrading[:MAX_DIAGNOSTICS])
    else:
        kept = set(degrading)
        kept.update(non_degrading[: MAX_DIAGNOSTICS - len(degrading)])
    return [item for index, item in enumerate(items) if index in kept]


def _fallback_requested_attribute_ready(
    snapshot: TableSnapshot, row: LogicalRow, requested: Sequence[str]
) -> bool:
    """Legacy single-row premise: a requested attribute must resolve to a
    unique column and yield a non-empty usable assertion for this row."""
    resolved_keys: set[str] = set()
    for attribute in requested:
        matches = [
            column
            for column in snapshot.columns
            if str(column.header_text or "").strip()
            and column.canonical == attribute
        ]
        if len(matches) == 1:
            resolved_keys.add(matches[0].column_key)
    if not resolved_keys:
        return False
    return any(
        field.get("column_key") in resolved_keys
        for field in row_fields(snapshot, row)
    )


def _unmatched_output(
    candidates: Sequence[DemandCandidate],
) -> list[dict[str, Any]]:
    return [
        {"surface": candidate.surface, "kind": candidate.kind}
        for candidate in candidates[:MAX_UNMATCHED]
    ]


# ---------------------------------------------------------------------------
# Strategy
# ---------------------------------------------------------------------------


def _table_context_text(block: dict[str, Any]) -> str:
    """Caption / sheet / section path text describing the target table."""
    parts: list[str] = []
    for key in ("caption", "sheet"):
        value = block.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    section_path = block.get("section_path")
    if isinstance(section_path, str) and section_path.strip():
        parts.append(section_path)
    elif isinstance(section_path, (list, tuple)):
        parts.extend(
            part for part in section_path if isinstance(part, str) and part.strip()
        )
    return " ".join(parts)


def _subject_maps_to_table(
    block: dict[str, Any], rows: Sequence[LogicalRow], subject_core: str
) -> bool:
    """Whether the subject names this table or one of its identity rows.

    The legacy rule (caption / sheet / section path mention or an identity
    label equal to the subject core) is reused as-is.  ``normalize_subject``
    peels generic trailing suffixes from a display subject (for example an
    object name ending in a generic message/signal/data word), which can leave
    a core that is only a prefix of the identifier spelled in the caption.  A
    core followed by one of those shared generic suffixes is therefore also
    accepted as naming the same table.
    """
    if any(
        _subject_mapped_to_table_or_row(block, row, subject_core) for row in rows
    ):
        return True
    context = _table_context_text(block)
    if not context:
        return False
    if _label_mentioned(context, subject_core):
        return True
    for suffix in _DIRECTION_SUFFIXES:
        if suffix and _label_mentioned(context, subject_core + suffix):
            return True
    return False


def _subject_parts(subject: Any) -> tuple[str, str]:
    if isinstance(subject, str):
        parsed = normalize_subject(subject)
        return _norm_plain(parsed.core), _norm_plain(parsed.direction)
    core = getattr(subject, "core", "")
    direction = getattr(subject, "direction", "")
    return _norm_plain(core), _norm_plain(direction)


def _extract(
    *,
    block: dict[str, Any],
    text: str,
    subject: Any,
    attribute_scope: Sequence[str],
    unmapped_attributes: Sequence[str],
) -> InheritedEvidence:
    snapshot = snapshot_table(block)
    if snapshot is None:
        return _pointer()
    rows = snapshot.rows
    if not rows:
        return _pointer()

    subject_core, subject_direction = _subject_parts(subject)
    if not subject_core:
        return _pointer()
    # Structural premise: the subject maps to the table (caption / sheet /
    # section path) or to one of its identity rows.  Otherwise the table is
    # not the subject's table and nothing from it is trusted.
    if not _subject_maps_to_table(block, rows, subject_core):
        return _pointer()

    text_value = "" if text is None else str(text)
    text_folded, folded_origin = _fold_with_origin(text_value)
    requested = _requested_attributes(attribute_scope)
    has_direction = any(column.role == "direction" for column in snapshot.columns)

    mentioned_devices = _collect_mentioned(rows, "device", text_folded)
    mentioned_channels = _collect_mentioned(rows, "channel", text_folded)
    admissible: dict[str, bool] = {}
    for row in rows:
        admissible[row.row_key] = _row_admissible(
            row,
            subject_direction=subject_direction,
            has_direction=has_direction,
            mentioned_devices=mentioned_devices,
            mentioned_channels=mentioned_channels,
        )

    title_profile = _TitleProfile(block)
    qualifier_forms = _qualifier_forms(rows)
    qualifier_values = _qualifier_values(rows)
    mention_noise_spans, mention_spans = _mention_noise_spans(
        text_value, subject_core, qualifier_forms
    )
    # Characters inside structural noise (subject mentions, table titles /
    # numbers, qualifier values, narrative qualifier mentions) cannot anchor
    # a row by themselves.  Genuine mentions elsewhere in the same text can.
    noise_coverage = _noise_coverage(
        text_value,
        folded=text_folded,
        origin=folded_origin,
        title_profile=title_profile,
        qualifier_values=qualifier_values,
        mention_spans=mention_noise_spans,
        subject_core=subject_core,
    )

    # --- table-anchored identity hits --------------------------------------
    anchored_hits: dict[str, list[str]] = {}
    for row in rows:
        if not admissible[row.row_key]:
            continue
        anchored_hits[row.row_key] = _anchored_label_surfaces(
            row, text_folded, folded_origin, noise_coverage, subject_core
        )

    # --- text-anchored identity hits / unmatched candidates ----------------
    schema_terms = _schema_terms(snapshot, requested)
    requested_terms = _requested_schema_terms(snapshot, requested)
    candidates = extract_demand_candidates(text_value)
    candidate_hits: dict[str, list[DemandCandidate]] = {}
    admitted_candidate_hits: list[tuple[DemandCandidate, list[LogicalRow]]] = []
    unmatched_candidates: list[DemandCandidate] = []
    for candidate in candidates:
        if _is_subject_candidate(candidate, subject_core):
            continue
        all_hits = [
            row
            for row in rows
            if _candidate_hits_row(
                candidate, row, subject_core, noise_coverage
            )
        ]
        if all_hits:
            # A label hit filtered by direction / qualifier is still a hit: it
            # never becomes an unmatched gap and never pulls the row in.
            admitted = [row for row in all_hits if admissible[row.row_key]]
            if admitted:
                admitted_candidate_hits.append((candidate, admitted))
                for row in admitted:
                    candidate_hits.setdefault(row.row_key, []).append(candidate)
            continue
        if _is_noise_candidate(
            candidate,
            title_profile=title_profile,
            qualifier_forms=qualifier_forms,
            mention_spans=mention_spans,
            schema_terms=schema_terms,
            requested_terms=requested_terms,
        ):
            continue
        unmatched_candidates.append(candidate)

    unmatched_out = _unmatched_output(unmatched_candidates)

    # --- union of all matched admissible rows ------------------------------
    selected_keys: set[str] = set()
    for row in rows:
        if not admissible[row.row_key]:
            continue
        if anchored_hits.get(row.row_key) or candidate_hits.get(row.row_key):
            selected_keys.add(row.row_key)

    # --- legacy single-row fallback ---------------------------------------
    # Only when nothing was explicitly hit and the table has exactly one
    # logical business row, under the same structural preconditions as the
    # legacy strict extractor: a requested attribute must resolve to a unique
    # column that actually yields a usable assertion for this row.
    if not selected_keys and len(rows) == 1:
        row = rows[0]
        if (
            requested
            and admissible[row.row_key]
            and _direction_ok(row, subject_direction, has_direction)
            and _qualifier_matches(row, "device", mentioned_devices)
            and _qualifier_matches(row, "channel", mentioned_channels)
            and _fallback_requested_attribute_ready(snapshot, row, requested)
        ):
            selected_keys.add(row.row_key)

    base_diagnostics = _snapshot_diagnostics(snapshot)
    selected_rows = [row for row in rows if row.row_key in selected_keys]
    if not selected_rows:
        return _pointer(
            unmatched_items=unmatched_out,
            diagnostics=_capped_diagnostics(base_diagnostics),
        )

    # --- row cap and field projection --------------------------------------
    row_capped = selected_rows[:MAX_ROWS]
    rows_over_cap = selected_rows[MAX_ROWS:]
    full_fields_by_key: dict[str, list[dict[str, Any]]] = {}
    emitted: list[tuple[LogicalRow, list[dict[str, Any]]]] = []
    affected_field_rows: list[str] = []
    total_taken = 0
    for row in row_capped:
        full_fields = row_fields(snapshot, row)
        if not full_fields:
            # Nothing valid to assert for this row; it is not evidence.
            continue
        full_fields_by_key[row.row_key] = full_fields
        per_row = full_fields[:MAX_ASSERTIONS_PER_ROW]
        per_row_truncated = len(full_fields) > MAX_ASSERTIONS_PER_ROW
        remaining = MAX_ASSERTIONS_TOTAL - total_taken
        if remaining <= 0:
            affected_field_rows.append(row.row_key)
            continue
        taken = per_row[:remaining]
        cut_by_total = len(taken) < len(per_row)
        if (per_row_truncated or cut_by_total) and row.row_key not in affected_field_rows:
            affected_field_rows.append(row.row_key)
        if not taken:
            continue
        total_taken += len(taken)
        emitted.append((row, taken))

    if not emitted:
        return _pointer(
            unmatched_items=unmatched_out,
            diagnostics=_capped_diagnostics(base_diagnostics),
        )

    emitted_rows = [row for row, _taken in emitted]
    emitted_keys = {row.row_key for row in emitted_rows}

    # --- matched surfaces per emitted row ----------------------------------
    matched_by_key: dict[str, list[str]] = {}
    for row in emitted_rows:
        surfaces: list[str] = []
        seen_norms: set[str] = set()
        for source in (
            [candidate.surface for candidate in candidate_hits.get(row.row_key, ())],
            anchored_hits.get(row.row_key, []),
        ):
            for surface in source:
                norm = _norm_plain(surface)
                if not norm or norm in seen_norms:
                    continue
                seen_norms.add(norm)
                surfaces.append(surface)
        matched_by_key[row.row_key] = surfaces

    # --- matching diagnostics ----------------------------------------------
    diagnostics: list[dict[str, Any]] = list(base_diagnostics)
    seen_diagnostics: set[tuple[str, tuple[str, ...]]] = set()

    def _add_diagnostic(code: str, row_keys: Sequence[str]) -> None:
        ordered: list[str] = []
        for key in row_keys:
            if key not in ordered:
                ordered.append(key)
        marker = (code, tuple(ordered))
        if marker in seen_diagnostics:
            return
        seen_diagnostics.add(marker)
        diagnostics.append({"code": code, "row_keys": ordered})

    # One item / candidate hitting several distinct identities: keep every
    # row and flag the ambiguity.
    for candidate, admitted in admitted_candidate_hits:
        relevant = [row for row in admitted if row.row_key in emitted_keys]
        if len(relevant) < 2:
            continue
        if len({_identity_key(row) for row in relevant}) > 1:
            _add_diagnostic(AMBIGUOUS_MATCH, [row.row_key for row in relevant])

    # The same applies to a table-anchored label surface shared by several
    # distinct identities.
    anchored_by_label: dict[str, list[LogicalRow]] = {}
    for row in emitted_rows:
        for label in anchored_hits.get(row.row_key, []):
            anchored_by_label.setdefault(label, []).append(row)
    for hit_rows in anchored_by_label.values():
        if len(hit_rows) < 2:
            continue
        if len({_identity_key(row) for row in hit_rows}) > 1:
            _add_diagnostic(AMBIGUOUS_MATCH, [row.row_key for row in hit_rows])

    # Same identity with different projected values: keep every conflicting
    # row, never pick the first one.
    groups: dict[tuple[tuple[str, str], ...], list[LogicalRow]] = {}
    group_order: list[tuple[tuple[str, str], ...]] = []
    for row in emitted_rows:
        key = _identity_key(row)
        if not key:
            continue
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(row)
    for key in group_order:
        group = groups[key]
        if len(group) < 2:
            continue
        signatures = {
            tuple(
                (field["column_key"], field["raw_value"])
                for field in full_fields_by_key[row.row_key]
            )
            for row in group
        }
        if len(signatures) > 1:
            _add_diagnostic(IDENTITY_CONFLICT, [row.row_key for row in group])

    # --- truncation diagnostics --------------------------------------------
    if rows_over_cap:
        _add_diagnostic(TRUNCATED_ROWS, [row.row_key for row in rows_over_cap])
    if affected_field_rows:
        _add_diagnostic(TRUNCATED_FIELDS, affected_field_rows)

    # Reason and diagnostics must agree on the retained (post-quota) result.
    final_diagnostics = _capped_diagnostics(diagnostics)
    had_degrading_diagnostic = any(
        diagnostic["code"] not in NON_DEGRADING_DIAGNOSTICS
        for diagnostic in final_diagnostics
    )

    # --- build rows ---------------------------------------------------------
    out_rows: list[dict[str, Any]] = []
    for row, taken in emitted:
        item: dict[str, Any] = {
            "row_key": row.row_key,
            "identity": dict(row.identity),
            "assertions": [dict(field) for field in taken],
        }
        surfaces = matched_by_key.get(row.row_key) or []
        if surfaces:
            item["matched_items"] = list(surfaces)
        if len(row.row_keys) > 1:
            item["source_row_keys"] = list(row.row_keys)
        out_rows.append(item)

    # --- reason code --------------------------------------------------------
    missing_requested = False
    if requested:
        verified = {
            field["attribute"]
            for row_out in out_rows
            for field in row_out["assertions"]
        }
        missing_requested = any(
            attribute not in verified for attribute in requested
        )
    has_unmapped = any(bool(item) for item in (unmapped_attributes or ()))
    degraded = (
        bool(unmatched_candidates)
        or missing_requested
        or has_unmapped
        or had_degrading_diagnostic
    )
    reason_code = INHERITED_PARTIAL if degraded else INHERITED_ROWS
    return InheritedEvidence(
        reason_code,
        out_rows,
        unmatched_out,
        final_diagnostics,
    )


def extract_inherited_evidence(
    *,
    block: dict[str, Any],
    text: str,
    subject: Any,
    attribute_scope: Sequence[str],
    unmapped_attributes: Sequence[str] = (),
) -> InheritedEvidence:
    """Extract multi-row / all-column inherited evidence from one table block.

    Returns one of ``INHERITED_ROWS``, ``INHERITED_PARTIAL`` or
    ``INHERITED_POINTER_ONLY``.  Pointer-only results never contain rows or
    assertions.  Malformed input degrades to a bare pointer instead of
    raising.
    """
    try:
        return _extract(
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
        RecursionError,
        TypeError,
        ValueError,
        ZeroDivisionError,
        OverflowError,
    ):
        return _pointer()

# -*- coding: utf-8 -*-
"""Generic text candidate extraction for inherited demand evidence.

This module is a pure lexical / structural helper.  It contains no I/O, no
business vocabulary and no knowledge about tables, documents or matching.
It only answers: *which items does a requirement text explicitly name?*

Three generic candidate kinds are produced:

``technical_token``
    ASCII identifier shapes carrying an identifier signal: an underscore
    (including a leading underscore such as ``_FLAG``), a digit, an internal
    case change (camel / mixed case) or a hyphenated all-uppercase code
    (``UTF-8``, ``VALVE-CTRL``).  Full-width Latin letters / digits /
    underscore / hyphen are matched directly and normalised by NFKC while
    surface and span stay on the original text.  Units such as ``20ms`` or
    ``5V`` start with a digit and are never tokens; ordinary prose words
    (``the``, ``Alpha``, ``PCI``) and title-case hyphenated narrative words
    (``Real-time``, ``User-friendly``) carry no identifier signal.

``quoted_literal``
    Content of common quotation forms: straight / curly single and double
    quotes, backticks, corner brackets ``「」``/``『』``, book-title marks
    ``《》``/``〈〉`` and square brackets ``[]``/``［］``.  The literal content
    is atomic: list punctuation or identifiers inside it are not split out.

``enumerated_item``
    Items of an explicit enumeration: runs separated by ``、`` or ``;``/``；``
    (the final pair may be joined by a generic conjunction such as ``和`` /
    ``以及``), and bulleted / numbered list lines (``- ``, ``* ``, ``• ``
    ``1.``, ``1)``, ``(1)``, ``①``, ``一、`` ...).  At most one leading
    structural predicate (``包含``, ``来自`` ...) is trimmed from the first
    item; item-word prefixes such as ``使用状态`` / ``支持率`` are never
    treated as introducers.  Closing particles (``等`` / ``等等``) and
    *explicit* aggregate summaries (``这三项`` / ``共三项`` / ``上述3类``)
    are trimmed; a digit or numeral plus classifier-like suffix inside a name
    (``通道1路`` / ``节点2级`` / ``接口1组``) is kept.  Plain narrative noun
    phrases and comma-separated clauses are not treated as enumerations.

Normalisation: ``normalized`` is NFKC, trimmed, whitespace-collapsed and
case-folded; ``surface`` and ``span`` always refer to the original text and
``text[span[0]:span[1]] == surface`` holds for every candidate.

Selection: candidates must be 2..64 characters (normalised) and contain at
least one letter (ASCII or any Unicode letter, including CJK); pure numbers
and letterless symbols are rejected.  ``quoted_literal`` and
``technical_token`` candidates are atomic and take precedence over any
overlapping ``enumerated_item`` draft (so narrative prefixes such as
``检查A1`` or ``检查 `ALPHA` `` cannot shadow the token/literal).  Within a
tier, longer spans win and equal lengths prefer ``quoted_literal`` over
``technical_token``.  Equal normalised surfaces are deduplicated, keeping
the preferred / earliest occurrence.  The result is deterministic and
ordered by original text position.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

TECHNICAL_TOKEN = "technical_token"
QUOTED_LITERAL = "quoted_literal"
ENUMERATED_ITEM = "enumerated_item"

MIN_CANDIDATE_LENGTH = 2
MAX_CANDIDATE_LENGTH = 64

_KIND_PRIORITY = {
    QUOTED_LITERAL: 0,
    TECHNICAL_TOKEN: 1,
    ENUMERATED_ITEM: 2,
}


@dataclass(frozen=True)
class DemandCandidate:
    """One explicitly named item candidate found in requirement text."""

    surface: str
    normalized: str
    kind: str
    span: tuple[int, int]


# ---------------------------------------------------------------------------
# Normalisation and candidate validation
# ---------------------------------------------------------------------------

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_surface(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value or "")
    return _WHITESPACE_RE.sub(" ", folded.strip()).casefold()


def _make_candidate(
    surface: str, kind: str, span: tuple[int, int]
) -> DemandCandidate | None:
    if not surface or len(surface) != span[1] - span[0]:
        return None
    normalized = _normalize_surface(surface)
    if not (MIN_CANDIDATE_LENGTH <= len(normalized) <= MAX_CANDIDATE_LENGTH):
        return None
    # At least one letter (ASCII or any Unicode letter, CJK included).  This
    # also rejects pure numbers and letterless symbol strings.
    if not any(char.isalpha() for char in normalized):
        return None
    return DemandCandidate(
        surface=surface, normalized=normalized, kind=kind, span=(span[0], span[1])
    )


def _build_protected_mask(length: int, spans: list[tuple[int, int]]) -> bytearray:
    mask = bytearray(length)
    for start, end in spans:
        start = max(0, start)
        end = min(length, end)
        if end > start:
            mask[start:end] = b"\x01" * (end - start)
    return mask


# ---------------------------------------------------------------------------
# Quoted / bracketed literals
# ---------------------------------------------------------------------------

_SYMMETRIC_QUOTES = frozenset({'"', "'", "`", "＂", "＇", "｀"})
_DIRECTED_QUOTES = {
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    "《": "》",
    "〈": "〉",
    "[": "]",
    "［": "］",
}


def _is_ascii_alnum(char: str) -> bool:
    return ("a" <= char <= "z") or ("A" <= char <= "Z") or ("0" <= char <= "9")


def _can_open_symmetric(text: str, index: int, char: str) -> bool:
    if char in ('"', "'", "＂", "＇"):
        # An apostrophe (don't) or an inch mark after a digit is not an opener.
        if index > 0 and _is_ascii_alnum(text[index - 1]):
            return False
    return True


def _find_symmetric_close(text: str, open_index: int, char: str) -> int:
    start = open_index + 1
    if char in ("'", "＇"):
        cursor = start
        while True:
            found = text.find(char, cursor)
            if found < 0:
                return -1
            previous = text[found - 1] if found > 0 else ""
            following = text[found + 1] if found + 1 < len(text) else ""
            if _is_ascii_alnum(previous) and _is_ascii_alnum(following):
                # Internal apostrophe inside an English word: keep looking.
                cursor = found + 1
                continue
            return found
    return text.find(char, start)


def _draft_quoted(
    text: str, inner_start: int, inner_end: int
) -> DemandCandidate | None:
    start = inner_start
    end = inner_end
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start >= end:
        return None
    return _make_candidate(text[start:end], QUOTED_LITERAL, (start, end))


def _scan_quoted_literals(
    text: str,
) -> tuple[list[DemandCandidate], list[tuple[int, int]]]:
    """Return quoted-literal drafts and protected *raw* spans (delimiters included)."""
    drafts: list[DemandCandidate] = []
    protected: list[tuple[int, int]] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in _SYMMETRIC_QUOTES:
            if not _can_open_symmetric(text, index, char):
                index += 1
                continue
            close = _find_symmetric_close(text, index, char)
            if close < 0:
                index += 1
                continue
            protected.append((index, close + 1))
            draft = _draft_quoted(text, index + 1, close)
            if draft is not None:
                drafts.append(draft)
            index = close + 1
            continue
        closer = _DIRECTED_QUOTES.get(char)
        if closer is not None:
            close = text.find(closer, index + 1)
            if close < 0:
                index += 1
                continue
            protected.append((index, close + 1))
            draft = _draft_quoted(text, index + 1, close)
            if draft is not None:
                drafts.append(draft)
            index = close + 1
            continue
        index += 1
    return drafts, protected


# ---------------------------------------------------------------------------
# Technical identifiers
# ---------------------------------------------------------------------------

# ASCII identifier shape with optional hyphenated segments.  Full-width
# Latin letters / digits / underscore / hyphen are covered directly so that
# spans stay one-to-one with the original text (NFKC maps each of them to a
# single ASCII character).  Leading underscores are valid identifier starts.
# The lookbehind keeps the engine from starting inside a quantity or unit
# (``20ms`` / ``5V``) or inside a longer identifier.
_TECH_ALPHA = "A-Za-zＡ-Ｚａ-ｚ"
_TECH_WORD = "A-Za-z0-9_Ａ-Ｚａ-ｚ０-９＿"
_TECHNICAL_TOKEN_RE = re.compile(
    rf"(?<![{_TECH_WORD}])"
    rf"(?:[＿_]+[{_TECH_WORD}]+|[{_TECH_ALPHA}][{_TECH_WORD}]*)"
    rf"(?:[-－][{_TECH_WORD}]+)*"
    rf"(?![{_TECH_WORD}])"
)


def _is_ordinary_titlecase_word(segment: str) -> bool:
    """``Alpha`` / ``Timeout``: one leading capital followed by lowercase."""
    return bool(segment) and segment[0].isupper() and segment[1:].islower()


def _is_mixed_case_identifier(segment: str) -> bool:
    """An internal capital change such as ``ModeA``, ``OutputData``, ``fooBar``."""
    if not any(char.isupper() for char in segment):
        return False
    if not any(char.islower() for char in segment):
        return False
    return not _is_ordinary_titlecase_word(segment)


def _has_technical_signal(token: str) -> bool:
    """Whether an ASCII word shape is identifier-like rather than plain prose.

    ``token`` is expected to be NFKC-folded already (full-width forms mapped
    to ASCII, original letter case preserved).
    """
    if "_" in token:
        return True
    if any("0" <= char <= "9" for char in token):
        return True
    segments = [segment for segment in token.split("-") if segment]
    if not segments:
        return False
    if any(_is_mixed_case_identifier(segment) for segment in segments):
        return True
    if "-" in token:
        # Hyphenated identifiers need a positive structural signal: an
        # all-uppercase code segment (``VALVE-CTRL``, ``ABC-Output``) or a
        # mixed-case segment above.  Ordinary title-case compounds such as
        # ``Real-time`` / ``User-friendly``, lowercase compounds
        # (``real-time``, ``e-mail``) and plain words stay prose.
        return any(
            len(segment) >= 2
            and segment.isalpha()
            and segment.isupper()
            for segment in segments
        )
    return False


def _extract_technical_tokens(
    text: str, mask: bytearray
) -> list[DemandCandidate]:
    drafts: list[DemandCandidate] = []
    for match in _TECHNICAL_TOKEN_RE.finditer(text):
        start, end = match.span()
        if mask[start]:
            continue
        raw = match.group(0)
        folded = unicodedata.normalize("NFKC", raw)
        if not _has_technical_signal(folded):
            continue
        draft = _make_candidate(raw, TECHNICAL_TOKEN, (start, end))
        if draft is not None:
            drafts.append(draft)
    return drafts


# ---------------------------------------------------------------------------
# Enumeration helpers
# ---------------------------------------------------------------------------

_SENTENCE_BOUNDARIES = frozenset("。！？!?．\n\r")
_CLAUSE_BOUNDARIES = _SENTENCE_BOUNDARIES | frozenset("，,：:")
_LIST_SEPARATORS = frozenset("、；;")

_HORIZONTAL_SPACE = " \t\u3000\u00a0"
_EDGE_PUNCTUATION = frozenset("，,、；;：:。.．！？!?")


def _trim_span(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and (
        text[start] in _HORIZONTAL_SPACE
        or text[start].isspace()
        or text[start] in _EDGE_PUNCTUATION
    ):
        start += 1
    while end > start and (
        text[end - 1] in _HORIZONTAL_SPACE
        or text[end - 1].isspace()
        or text[end - 1] in _EDGE_PUNCTUATION
    ):
        end -= 1
    return start, end


# Generic list-introducing predicates / phrases.  They are structural
# function words, not business vocabulary.  Verbs that commonly also open a
# noun name (使用/支持/采用/提供/具有/涉及/覆盖 ...) are deliberately absent:
# ``使用状态`` / ``支持率`` are items, not an introduction plus an item.
_LEAD_IN_RE = re.compile(
    "分别是|分别为|可分为|依次为|依次是|指的是|包含|包括|含有|来自"
    "|如下|以下|分为|分成|是指"
)
_LEAD_IN_WINDOW = 24


def _is_wordlike_char(char: str) -> bool:
    """ASCII (or NFKC-folded full-width) alphanumeric / underscore."""
    folded = unicodedata.normalize("NFKC", char)
    return len(folded) == 1 and folded.isascii() and (
        folded.isalnum() or folded == "_"
    )


def _plausible_intro_remainder(
    text: str,
    start: int,
    end: int,
    mask: bytearray,
    siblings: tuple[str, ...],
) -> bool:
    """Conservative guard against cutting a verb out of a short compound name.

    A two-character remainder (``关系`` in ``包含关系``) is accepted after a
    clear introducer unless the sibling items suggest that it is the shared
    head of a compound name: another item ends with the same two characters
    (``从属关系``) or itself starts with an introducer-like verb string
    (``包含范围``).
    """
    if end - start >= 3:
        return True
    if mask[start]:
        return True
    if _is_wordlike_char(text[start]):
        return True
    if end - start != 2:
        return False
    candidate = text[start:end]
    for sibling in siblings:
        if sibling.endswith(candidate):
            return False
        if _LEAD_IN_RE.match(sibling) is not None:
            return False
    return True


def _trim_leading_intro(
    text: str,
    start: int,
    end: int,
    mask: bytearray,
    siblings: tuple[str, ...] = (),
) -> tuple[int, int]:
    """Drop one leading list-introducing predicate from the first item.

    Only a single, right-most introducer is removed; matches inside a name
    prefix (``使用`` in ``使用状态``) are not introducers at all because such
    verbs are not in the introducer pattern.  If nothing can be removed
    conservatively the complete first item is kept.
    """
    best_start: int | None = None
    for match in _LEAD_IN_RE.finditer(text, start, end):
        if match.start() - start > _LEAD_IN_WINDOW:
            break
        if mask[match.start()]:
            continue
        remainder_start, remainder_end = _trim_span(text, match.end(), end)
        if remainder_start >= remainder_end:
            continue
        if not _plausible_intro_remainder(
            text,
            remainder_start,
            remainder_end,
            mask,
            siblings,
        ):
            continue
        best_start = remainder_start
    if best_start is not None:
        return best_start, end
    return start, end


_CONJUNCTION_RE = re.compile(
    r"以及|或者|还有|并且|和|与|及|或|跟|(?<=\s)and(?=\s)|(?<=\s)or(?=\s)",
    re.IGNORECASE,
)


def _split_conjunctions(
    text: str, start: int, end: int, mask: bytearray
) -> list[tuple[int, int]]:
    """Split the last item of a ``、``-anchored run at generic coordinators.

    A conjunction character can also live inside a word (``求和结果``).  A
    split is only accepted when the text on its left is a plausible item
    (at least two characters).  A single ASCII alphanumeric immediately after
    the list boundary counts as a short item delimiter; anything else leaves
    the whole segment intact rather than cutting through a word.
    """
    pieces: list[tuple[int, int]] = []
    cursor = start
    for match in _CONJUNCTION_RE.finditer(text, start, end):
        if mask[match.start()]:
            continue
        left_start, left_end = _trim_span(text, cursor, match.start())
        right_start, right_end = _trim_span(text, match.end(), end)
        if right_start >= right_end:
            continue
        if left_end - left_start < MIN_CANDIDATE_LENGTH:
            if not pieces and cursor == start:
                if (
                    left_end - left_start == 1
                    and _is_ascii_alnum(text[left_start])
                ):
                    # A short leading item such as ``X和项``: skip the item
                    # itself (below the minimum length) but keep the right side.
                    cursor = match.end()
                    continue
                # The coordinator is part of the first word (``求和结果``).
                return [(start, end)]
            continue
        if not any(char.isalpha() for char in text[left_start:left_end]):
            continue
        pieces.append((left_start, left_end))
        cursor = match.end()
    tail_start, tail_end = _trim_span(text, cursor, end)
    if tail_start < tail_end:
        pieces.append((tail_start, tail_end))
    return pieces


_LEADING_COORDINATOR_RE = re.compile(r"(?:以及|或者|还有|并且)")


def _strip_leading_coordinators(
    text: str, start: int, end: int, mask: bytearray
) -> tuple[int, int]:
    """Drop multi-character coordinators that open a list item.

    Used for every item after the first and for a clause-initial item after
    a comma / sentence boundary (``，以及C3、D4``).
    """
    start, end = _trim_span(text, start, end)
    while start < end and not mask[start]:
        match = _LEADING_COORDINATOR_RE.match(text, start, end)
        if match is None:
            break
        remainder_start, remainder_end = _trim_span(text, match.end(), end)
        if remainder_start >= remainder_end:
            break
        start, end = remainder_start, remainder_end
    return start, end


_CLASSIFIER_CHARS = "个项种类条份台套组款件路级层位名次行列章节点段节步张只双对批"
_NUMERAL_PATTERN = r"(?:[0-9０-９]+|[零〇一二两三四五六七八九十百千万亿]+)"
# Explicit aggregate / demonstrative summary only: “这三项”, “上述3类”,
# “共三项指标”, “等两项”.  A bare digit/numeral followed by a classifier-like
# suffix is part of a legitimate name (通道1路 / 节点2级 / 接口1组) and is
# never trimmed.
_SUMMARY_MARKER_PATTERN = (
    r"(?:上述|以上|前述|总共|共计|合计|总计|一共|这|那|该|此|共|等)"
)
_SUMMARY_TAIL_RE = re.compile(
    rf"{_SUMMARY_MARKER_PATTERN}\s*{_NUMERAL_PATTERN}\s*"
    rf"[{_CLASSIFIER_CHARS}][^\s]*$"
)


def _clean_item_tail(
    text: str, start: int, end: int, mask: bytearray
) -> tuple[int, int]:
    """Strip closing enumeration particles and explicit aggregate summaries."""
    start, end = _trim_span(text, start, end)
    while start < end:
        changed = False
        if (
            end - start >= 3
            and text[end - 2 : end] == "等等"
            and not mask[end - 1]
        ):
            trimmed_start, trimmed_end = _trim_span(text, start, end - 2)
            if trimmed_end > trimmed_start:
                start, end = trimmed_start, trimmed_end
                changed = True
                continue
        if text[end - 1] == "等" and not mask[end - 1]:
            trimmed_start, trimmed_end = _trim_span(text, start, end - 1)
            if trimmed_end - trimmed_start >= MIN_CANDIDATE_LENGTH and any(
                char.isalpha() for char in text[trimmed_start:trimmed_end]
            ):
                start, end = trimmed_start, trimmed_end
                changed = True
                continue
        for match in _SUMMARY_TAIL_RE.finditer(text, start, end):
            if mask[match.start()]:
                continue
            prefix_start, prefix_end = _trim_span(text, start, match.start())
            if prefix_end - prefix_start < MIN_CANDIDATE_LENGTH:
                continue
            if not any(char.isalpha() for char in text[prefix_start:prefix_end]):
                continue
            start, end = prefix_start, prefix_end
            changed = True
            break
        if changed:
            continue
        break
    return start, end


# ---------------------------------------------------------------------------
# Bulleted / numbered list lines
# ---------------------------------------------------------------------------

_SYMBOL_BULLETS = frozenset("-*+•·▪▫■□◆◇►▶➤✓✔–—‣⁃")
_CIRCLED_NUMERALS = (
    "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
    "⑴⑵⑶⑷⑸⑹⑺⑻⑼⑽⑾⑿⒀⒁⒂⒃⒄⒅⒆⒇"
    "⒈⒉⒊⒋⒌⒍⒎⒏⒐⒑⒒⒓⒔⒕⒖⒗⒘⒙⒚⒛"
    "❶❷❸❹❺❻❼❽❾❿"
)
_NUMBERED_MARKER_RE = re.compile(
    r"(?:"
    r"[0-9]{1,3}(?:\.[0-9]{1,3})*[.．、)）](?![0-9])"
    r"|[（(](?:[0-9]{1,3}|[A-Za-z]|[一二三四五六七八九十百千零〇]{1,3})[)）]"
    r"|[A-Za-z][.)）](?=[ \t\u3000])"
    r"|[一二三四五六七八九十百千零〇]{1,4}、"
    r"|[\[［【]\s*(?:[0-9]{1,3}|[A-Za-z]|[一二三四五六七八九十百千零〇]{1,3})\s*[\]］】]"
    r")"
)
_LINE_BREAK_CHARS = "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"


def _match_list_marker(text: str, pos: int, end: int) -> int | None:
    char = text[pos]
    if char in _SYMBOL_BULLETS:
        nxt = pos + 1
        if nxt >= end or text[nxt] not in _HORIZONTAL_SPACE:
            return None
        while nxt < end and text[nxt] in _HORIZONTAL_SPACE:
            nxt += 1
        return nxt
    if char in _CIRCLED_NUMERALS:
        nxt = pos + 1
        while nxt < end and text[nxt] in _HORIZONTAL_SPACE:
            nxt += 1
        return nxt
    match = _NUMBERED_MARKER_RE.match(text, pos, end)
    if match is None:
        return None
    nxt = match.end()
    while nxt < end and text[nxt] in _HORIZONTAL_SPACE:
        nxt += 1
    return nxt


def _draft_enumerated(
    text: str,
    start: int,
    end: int,
    protected_full: frozenset[tuple[int, int]],
) -> DemandCandidate | None:
    start, end = _trim_span(text, start, end)
    if start >= end:
        return None
    if (start, end) in protected_full:
        # The piece is exactly one quoted literal; the quoted extractor owns it.
        return None
    return _make_candidate(text[start:end], ENUMERATED_ITEM, (start, end))


def _extract_list_lines(
    text: str,
    mask: bytearray,
    protected_full: frozenset[tuple[int, int]],
) -> list[DemandCandidate]:
    drafts: list[DemandCandidate] = []
    offset = 0
    for raw_line in text.splitlines(keepends=True):
        line_start = offset
        offset += len(raw_line)
        body = raw_line.rstrip(_LINE_BREAK_CHARS)
        content_end = line_start + len(body)
        pos = line_start
        while pos < content_end and text[pos] in _HORIZONTAL_SPACE:
            pos += 1
        if pos >= content_end or mask[pos]:
            continue
        marker_end = _match_list_marker(text, pos, content_end)
        if marker_end is None or marker_end >= content_end:
            continue
        content_start = marker_end
        probe_end = content_end
        while probe_end > content_start and text[probe_end - 1].isspace():
            probe_end -= 1
        if probe_end <= content_start:
            continue
        if text[probe_end - 1] in "：:":
            # A trailing colon introduces a nested block; it is a heading.
            continue
        start, end = _clean_item_tail(text, content_start, content_end, mask)
        draft = _draft_enumerated(text, start, end, protected_full)
        if draft is not None:
            drafts.append(draft)
    return drafts


# ---------------------------------------------------------------------------
# Inline enumerations (顿号 / semicolons / conjunction before the last item)
# ---------------------------------------------------------------------------


def _extract_inline_clause(
    text: str,
    start: int,
    end: int,
    mask: bytearray,
    protected_full: frozenset[tuple[int, int]],
) -> list[DemandCandidate]:
    separators = [
        index
        for index in range(start, end)
        if not mask[index] and text[index] in _LIST_SEPARATORS
    ]
    if not separators:
        return []
    raw_segments: list[tuple[int, int]] = []
    cursor = start
    for separator in separators:
        raw_segments.append((cursor, separator))
        cursor = separator + 1
    raw_segments.append((cursor, end))

    anchored_by_enum_comma = any(text[index] == "、" for index in separators)
    last_index = len(raw_segments) - 1
    siblings = tuple(
        text[trimmed_start:trimmed_end]
        for trimmed_start, trimmed_end in (
            _trim_span(text, raw_start, raw_end)
            for raw_start, raw_end in raw_segments[1:]
        )
        if trimmed_start < trimmed_end
    )
    drafts: list[DemandCandidate] = []
    for index, (seg_start, seg_end) in enumerate(raw_segments):
        seg_start, seg_end = _trim_span(text, seg_start, seg_end)
        if seg_start >= seg_end:
            continue
        if (seg_start, seg_end) in protected_full:
            continue
        seg_start, seg_end = _strip_leading_coordinators(
            text, seg_start, seg_end, mask
        )
        if seg_start >= seg_end:
            continue
        if index == 0:
            seg_start, seg_end = _trim_leading_intro(
                text, seg_start, seg_end, mask, siblings
            )
        if index == last_index and anchored_by_enum_comma:
            pieces = _split_conjunctions(text, seg_start, seg_end, mask)
        else:
            pieces = [(seg_start, seg_end)]
        for piece_start, piece_end in pieces:
            cleaned_start, cleaned_end = _clean_item_tail(
                text, piece_start, piece_end, mask
            )
            draft = _draft_enumerated(
                text, cleaned_start, cleaned_end, protected_full
            )
            if draft is not None:
                drafts.append(draft)
    return drafts


def _extract_inline_lists(
    text: str,
    mask: bytearray,
    protected_full: frozenset[tuple[int, int]],
) -> list[DemandCandidate]:
    drafts: list[DemandCandidate] = []
    length = len(text)
    clause_start = 0
    index = 0
    while index <= length:
        at_boundary = index == length or (
            not mask[index] and text[index] in _CLAUSE_BOUNDARIES
        )
        if at_boundary:
            if index > clause_start:
                drafts.extend(
                    _extract_inline_clause(
                        text, clause_start, index, mask, protected_full
                    )
                )
            index += 1
            clause_start = index
        else:
            index += 1
    return drafts


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _select_candidates(drafts: list[DemandCandidate]) -> list[DemandCandidate]:
    def _order(candidate: DemandCandidate) -> tuple[int, int, int, int, int]:
        return (
            -(candidate.span[1] - candidate.span[0]),
            -len(candidate.surface),
            _KIND_PRIORITY.get(candidate.kind, 99),
            candidate.span[0],
            candidate.span[1],
        )

    # Quoted literals and technical identifiers are atomic: an enumerated
    # draft that merely wraps one in narrative text (``检查A1`` /
    # ``检查 `ALPHA` ``) must never shadow the independent atomic candidate.
    atomic = [draft for draft in drafts if draft.kind != ENUMERATED_ITEM]
    enumerated = [draft for draft in drafts if draft.kind == ENUMERATED_ITEM]
    ordered = sorted(atomic, key=_order) + sorted(enumerated, key=_order)

    accepted: list[DemandCandidate] = []
    seen_normalized: set[str] = set()
    for candidate in ordered:
        if candidate.normalized in seen_normalized:
            continue
        start, end = candidate.span
        if any(
            start < other.span[1] and other.span[0] < end for other in accepted
        ):
            continue
        accepted.append(candidate)
        seen_normalized.add(candidate.normalized)
    accepted.sort(key=lambda candidate: (candidate.span[0], candidate.span[1]))
    return accepted


def extract_demand_candidates(text: str) -> list[DemandCandidate]:
    """Extract generic demand-item candidates from requirement text.

    Returns a deterministic, non-overlapping, deduplicated list ordered by
    position in the original text.  Empty or malformed input yields ``[]``.
    """
    if not isinstance(text, str) or not text:
        return []
    quoted, protected_spans = _scan_quoted_literals(text)
    mask = _build_protected_mask(len(text), protected_spans)
    protected_full = frozenset(protected_spans)

    drafts: list[DemandCandidate] = list(quoted)
    drafts.extend(_extract_technical_tokens(text, mask))
    drafts.extend(_extract_list_lines(text, mask, protected_full))
    drafts.extend(_extract_inline_lists(text, mask, protected_full))
    return _select_candidates(drafts)


__all__ = [
    "ENUMERATED_ITEM",
    "MAX_CANDIDATE_LENGTH",
    "MIN_CANDIDATE_LENGTH",
    "QUOTED_LITERAL",
    "TECHNICAL_TOKEN",
    "DemandCandidate",
    "extract_demand_candidates",
]

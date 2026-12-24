# -*- coding: utf-8 -*-
"""Deterministic rule-based reference detection (P0)."""
from __future__ import annotations

import re
from typing import Any

from .models import DetectedReference
from .options import ReferenceOptions, normalize_options

_SENT_RE = re.compile(r"[^。；;！？!?\n]+[。；;！？!?\n]?|[。；;！？!?\n]")
_RELATIVE_RE = re.compile(r"(上表|下表|上述表|如下表|下一表|上一表|前表)")
_TABLE_NO_RE = re.compile(r"(?<![代发列模样])表\s*(\d+(?:[-.．]\d+)*)")
_SECTION_RE = re.compile(r"第\s*(\d+(?:\.\d+)*)\s*节")
_APPENDIX_RE = re.compile(r"附录\s*([A-Za-z0-9一二三四五六七八九十]+)")
_LITERATURE_RE = re.compile(r"(?:参考文献|文献)\s*[\[【(（]?\s*(\d+)\s*[\]】)）]?")
_REQ_ID_RE = re.compile(
    r"\b((?:HLR|SWHLR|REQ|FSF\d*)[-_]?[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*)\b",
    re.IGNORECASE,
)
_BOOKMARK_RE = re.compile(r"书签\s*[:：]?\s*([A-Za-z_][A-Za-z0-9_\-]*)")
_SHEET_RE = re.compile(
    r"(?:工作表|Sheet|sheet)\s*(?:[:：]\s*([^\s，。；、,;:：]+)|\s+([^\s，。；、,;:：]+))"
)
_SHEET_BEFORE_RE = re.compile(r"([^\s，。；、,;:：]+?)\s*(?:工作表|Sheet)")
_CELL_RE = re.compile(
    r"(?<![A-Za-z0-9_.])([A-Z]{1,3}\d+)(?::([A-Z]{1,3}\d+))?(?![A-Za-z0-9_.])"
)
_DOC_TITLE_RE = re.compile(r"《([^》]{1,100})》")
_TABLE_TITLE_BOOK_RE = re.compile(r"表\s*《([^》]{1,100})》")
_TABLE_TITLE_BARE_RE = re.compile(
    r"表\s*(?!\d)([A-Za-z0-9_一-鿿][A-Za-z0-9_一-鿿]{0,60}?(?:接口定义表|结构表|参数表|定义表))"
)
_ANGLE_TOKEN_RE = re.compile(r"<[^>\n]{1,160}>|＜[^＞\n]{1,160}＞")
_FILE_EXT_RE = re.compile(
    r"([A-Za-z0-9_\-一-鿿][A-Za-z0-9_\-一-鿿.]*\.(?:docx|xlsx))", re.I
)
_VERSION_RE = re.compile(r"(?<![A-Za-z0-9])[Vv](\d+(?:\.\d+)*)")

_NORMATIVE_RE = re.compile(
    r"(?:应当|(?<![响反对供适相])应|必须|须|不得|严禁|按照|依据|遵照|符合|满足|执行|遵守|按(?!钮|键))"
)
_FILE_CONTEXT_RE = re.compile(r"(?:文件|字典|表|文档|说明|规范|标准|手册|指南|清单)")
_EXPLANATORY_RE = re.compile(
    r"(?:参见|详见|定义见|见|说明|定义|术语|背景|介绍|含义|解释)"
)
_REFERENTIAL_RE = re.compile(r"(?:参考|可参考|推荐|了解|有关)")


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    if not text:
        return []
    out: list[tuple[int, int, str]] = []
    for m in _SENT_RE.finditer(text):
        raw = m.group(0)
        stripped = raw.strip()
        if not stripped:
            continue
        leading = len(raw) - len(raw.lstrip())
        start = m.start() + leading
        end = start + len(stripped)
        out.append((start, end, stripped))
    return out


def classify_role(sentence: str, match_start: int | None = None, match_end: int | None = None) -> str:
    """Classify a reference as normative / explanatory / referential."""
    if _NORMATIVE_RE.search(sentence):
        return "normative"
    if _REFERENTIAL_RE.search(sentence):
        return "referential"
    if _EXPLANATORY_RE.search(sentence):
        return "explanatory"
    return "referential"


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


_SHEET_PREFIX_MARKERS = (
    "软件应", "软件", "按照", "依据", "根据", "参照", "详见", "参见",
    "参考", "查阅", "应", "见", "在", "按", "的", "中",
)
_CELL_TOKEN_RE = re.compile(r"^[A-Z]{1,3}\d+$")


def clean_sheet_hint(value: str) -> str:
    v = (value or "").strip()
    changed = True
    while changed and v:
        changed = False
        for marker in _SHEET_PREFIX_MARKERS:
            if v.startswith(marker):
                v = v[len(marker):].strip()
                changed = True
                break
    return v


def clean_doc_hint(value: str) -> str:
    v = (value or "").strip()
    changed = True
    while changed and v:
        changed = False
        for marker in _SHEET_PREFIX_MARKERS:
            if v.startswith(marker):
                v = v[len(marker):].strip()
                changed = True
                break
    return v


def _sentence_for(sentences: list[tuple[int, int, str]], start: int, end: int) -> tuple[int, int, str]:
    for s_start, s_end, text in sentences:
        if s_start <= start < s_end or start <= s_start < end:
            return s_start, s_end, text
    if sentences:
        return sentences[0]
    return 0, max(end, 0), ""


def _add(
    found: list[dict],
    *,
    kind: str,
    start: int,
    end: int,
    role: str,
    hints: dict[str, Any],
    quote: str,
) -> None:
    key = (kind, start, end, tuple(sorted((k, str(v)) for k, v in hints.items())))
    if any(
        (f["kind"], f["start"], f["end"]) == (kind, start, end) for f in found
    ):
        return
    found.append(
        {
            "kind": kind,
            "start": start,
            "end": end,
            "role": role,
            "hints": hints,
            "quote": quote,
        }
    )


def detect_references(
    requirement_text: str,
    glossary: list | None,
    options: ReferenceOptions | dict | None,
    *,
    context: Any = None,
) -> list[DetectedReference]:
    """Detect explicit references using deterministic patterns (no model)."""
    opts = options if isinstance(options, ReferenceOptions) else normalize_options(options)
    if not opts.enable_rule_detection or not requirement_text:
        return []

    sentences = split_sentences(requirement_text)
    found: list[dict] = []
    version_hint = ""
    vm = _VERSION_RE.search(requirement_text)
    if vm:
        version_hint = vm.group(1)

    # Named table titles: `表《TMP接口定义表》` / `表FCS_...接口定义表`.
    # They are table targets, never document aliases; the hint is attached to a
    # document-title reference in the same sentence, or emitted standalone.
    book_spans = [(m.start(), m.end()) for m in _DOC_TITLE_RE.finditer(requirement_text)]
    table_entries: list[dict] = []
    for m in _TABLE_TITLE_BOOK_RE.finditer(requirement_text):
        title = m.group(1).strip()
        if not title:
            continue
        s = _sentence_for(sentences, m.start(), m.end())
        table_entries.append(
            {"title": title, "start": m.start(), "end": m.end(), "sentence": s, "attached": False}
        )
    for m in _TABLE_TITLE_BARE_RE.finditer(requirement_text):
        if any(a <= m.start() and m.end() <= b for a, b in book_spans):
            continue
        if any(e["start"] <= m.start() < e["end"] or e["start"] <= m.end() <= e["end"] for e in table_entries):
            continue
        title = m.group(1).strip()
        if not title:
            continue
        s = _sentence_for(sentences, m.start(), m.end())
        table_entries.append(
            {"title": title, "start": m.start(), "end": m.end(), "sentence": s, "attached": False}
        )
    table_title_spans = [(e["start"], e["end"]) for e in table_entries]

    def _table_titles_in_sentence(sentence: tuple[int, int, str]) -> list[str]:
        titles: list[str] = []
        for entry in table_entries:
            if entry["sentence"][0] == sentence[0] and entry["title"] not in titles:
                titles.append(entry["title"])
        return titles

    def _mark_table_attached(sentence: tuple[int, int, str], title: str) -> None:
        for entry in table_entries:
            if entry["sentence"][0] == sentence[0] and entry["title"] == title:
                entry["attached"] = True

    def _attach_table_hint(hints: dict[str, Any], sentence: tuple[int, int, str]) -> None:
        titles = _table_titles_in_sentence(sentence)
        if len(titles) == 1:
            hints["table_title"] = titles[0]
            _mark_table_attached(sentence, titles[0])

    req_id_spans: list[tuple[int, int]] = []
    for m in _REQ_ID_RE.finditer(requirement_text):
        token = m.group(1)
        if token.upper().startswith("FSF") and token[3:].isdigit():
            # FSF29... could be an ID; keep it.
            pass
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="requirement_id",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"requirement_id": token},
            quote=s[2],
        )
        req_id_spans.append((m.start(), m.end()))

    for m in _RELATIVE_RE.finditer(requirement_text):
        direction = "above" if ("上" in m.group(1) or "前" in m.group(1)) else "below"
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="relative_table",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"direction": direction},
            quote=s[2],
        )

    for m in _TABLE_NO_RE.finditer(requirement_text):
        number = re.sub(r"[.．]", "-", m.group(1))
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="table_number",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"table_number": number},
            quote=s[2],
        )

    for m in _SECTION_RE.finditer(requirement_text):
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="section",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"section": m.group(1)},
            quote=s[2],
        )

    for m in _APPENDIX_RE.finditer(requirement_text):
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="appendix",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"appendix": m.group(1)},
            quote=s[2],
        )

    for m in _LITERATURE_RE.finditer(requirement_text):
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="literature",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"literature": m.group(1)},
            quote=s[2],
        )

    for m in _BOOKMARK_RE.finditer(requirement_text):
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="bookmark",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"bookmark": m.group(1)},
            quote=s[2],
        )

    sheet_spans: list[tuple[int, int]] = []
    for m in _SHEET_RE.finditer(requirement_text):
        sheet_name = clean_sheet_hint(m.group(1) or m.group(2) or "")
        if not sheet_name or _CELL_TOKEN_RE.match(sheet_name):
            continue
        s = _sentence_for(sentences, m.start(), m.end())
        sheet_spans.append((m.start(), m.end()))
        _add(
            found,
            kind="sheet_ref",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"sheet": sheet_name},
            quote=s[2],
        )
    for m in _SHEET_BEFORE_RE.finditer(requirement_text):
        sheet_name = clean_sheet_hint(m.group(1))
        if not sheet_name:
            continue
        s = _sentence_for(sentences, m.start(), m.end())
        sheet_spans.append((m.start(), m.end()))
        _add(
            found,
            kind="sheet_ref",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"sheet": sheet_name},
            quote=s[2],
        )

    bracket_spans = (
        [(m.start(), m.end()) for m in _ANGLE_TOKEN_RE.finditer(requirement_text)]
        + book_spans
        + table_title_spans
    )
    for m in _CELL_RE.finditer(requirement_text):
        if any(a <= m.start() and m.end() <= b for a, b in req_id_spans):
            continue
        if any(a <= m.start() and m.end() <= b for a, b in sheet_spans):
            continue
        if any(a <= m.start() and m.end() <= b for a, b in bracket_spans):
            continue
        coord = m.group(1)
        if m.group(2):
            coord = f"{coord}:{m.group(2)}"
        s = _sentence_for(sentences, m.start(), m.end())
        _add(
            found,
            kind="cell_range",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints={"cell_range": coord},
            quote=s[2],
        )

    for m in _DOC_TITLE_RE.finditer(requirement_text):
        if any(a <= m.start() and m.end() <= b for a, b in table_title_spans):
            continue
        s = _sentence_for(sentences, m.start(), m.end())
        hints = {"doc_hint": m.group(1).strip()}
        if version_hint:
            hints["version"] = version_hint
        _attach_table_hint(hints, s)
        _add(
            found,
            kind="file_alias",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints=hints,
            quote=s[2],
        )

    for m in _FILE_EXT_RE.finditer(requirement_text):
        s = _sentence_for(sentences, m.start(), m.end())
        doc_hint = clean_doc_hint(m.group(1))
        hints = {"doc_hint": doc_hint}
        if version_hint:
            hints["version"] = version_hint
        _attach_table_hint(hints, s)
        _add(
            found,
            kind="file_alias",
            start=m.start(),
            end=m.end(),
            role=classify_role(s[2], m.start(), m.end()),
            hints=hints,
            quote=s[2],
        )

    for entry in glossary or []:
        abbr, eng, chn = _entry_fields(entry)
        if not abbr:
            continue
        if re.fullmatch(r"[A-Za-z0-9_\-]+", abbr):
            pat = re.compile(
                rf"(?<![A-Za-z0-9]){re.escape(abbr)}(?![A-Za-z0-9])",
                re.IGNORECASE,
            )
            matches = list(pat.finditer(requirement_text))
        else:
            matches = [
                m
                for m in re.finditer(re.escape(abbr), requirement_text)
            ]
        if not matches:
            continue
        hint = chn or eng or abbr
        for m in matches:
            window = requirement_text[max(0, m.start() - 8): min(len(requirement_text), m.end() + 12)]
            if not _FILE_CONTEXT_RE.search(window):
                continue
            s = _sentence_for(sentences, m.start(), m.end())
            hints = {"doc_hint": hint, "abbreviation": abbr}
            if version_hint:
                hints["version"] = version_hint
            _attach_table_hint(hints, s)
            _add(
                found,
                kind="file_alias",
                start=m.start(),
                end=m.end(),
                role=classify_role(s[2], m.start(), m.end()),
                hints=hints,
                quote=s[2],
            )

    # Partial/bare document name from the approved bundle documents.
    if isinstance(context, list):
        for doc in context:
            if not isinstance(doc, dict) or doc.get("role") == "main":
                continue
            name = str(doc.get("name") or "")
            stem = name.rsplit(".", 1)[0] if "." in name else name
            base = re.sub(r"[_\-\s]*[Vv]?\d+(?:\.\d+)*$", "", stem).strip()
            for hint_text in (base, stem):
                if len(hint_text) < 2 or hint_text not in requirement_text:
                    continue
                mstart = requirement_text.find(hint_text)
                mend = mstart + len(hint_text)
                s = _sentence_for(sentences, mstart, mend)
                hints = {"doc_hint": hint_text}
                if version_hint:
                    hints["version"] = version_hint
                # The document title / file extension may already have emitted
                # the same alias in this sentence; do not duplicate it.
                if any(
                    f["kind"] == "file_alias"
                    and str(f["hints"].get("doc_hint", "")).casefold()
                    == hint_text.casefold()
                    for f in found
                ):
                    break
                _attach_table_hint(hints, s)
                _add(
                    found,
                    kind="file_alias",
                    start=mstart,
                    end=mend,
                    role=classify_role(s[2], mstart, mend),
                    hints=hints,
                    quote=s[2],
                )
                break

    for entry in table_entries:
        if entry["attached"]:
            continue
        s = entry["sentence"]
        _add(
            found,
            kind="table_title",
            start=entry["start"],
            end=entry["end"],
            role=classify_role(s[2], entry["start"], entry["end"]),
            hints={"table_title": entry["title"]},
            quote=s[2],
        )

    found.sort(key=lambda f: (f["start"], f["end"], f["kind"]))
    out: list[DetectedReference] = []
    for idx, item in enumerate(found, start=1):
        out.append(
            DetectedReference(
                ref_id=f"R{idx}",
                quote=item["quote"],
                kind=item["kind"],
                role=item["role"],
                target_hints=dict(item["hints"]),
                span=(item["start"], item["end"]),
                raw_text=requirement_text,
            )
        )
    return out

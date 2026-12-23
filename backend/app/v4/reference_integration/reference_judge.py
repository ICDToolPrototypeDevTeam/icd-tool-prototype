# -*- coding: utf-8 -*-
"""Judge-only explicit reference assertion channel (ADR-015 A1).

Explicit parent references classified as explanatory are presented to the
model judge as requirement-side technical assertions.  This module contains
pure structural helpers only: it validates fixed role/status enums, keeps
caller-provided attribute/value/unit strings verbatim, deduplicates by stable
JSON and never reads business vocabulary or mutates inputs.

The channel lives only under ``context["judge"]["explicit"]``; it does not
touch ``context["model"]``, ``match_content`` or matching clues.
"""
from __future__ import annotations

import copy
import json
from typing import Any

EXPLICIT_ROLES = ("explanatory",)
EXPLICIT_REF_STATUSES = ("resolved", "partial")

_JUDGE_CHANNELS = ("explicit", "inherited")


def _clean_line(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def _indent_value(value: str) -> str:
    if "\n" not in value and "\r" not in value:
        return value
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return ("\n      ").join(normalized.split("\n"))


def build_explicit_judge_entries(raw_entries: list[dict]) -> list[dict]:
    """Return sanitised, deep-copied explicit judge entries.

    Only ``role == "explanatory"`` and ``ref_status`` in
    ``("resolved", "partial")`` are accepted.  Assertions with empty
    attribute/value (and unit) are dropped.  Entries are deduplicated by
    stable JSON while preserving first-seen order.  Inputs are never mutated.
    """
    if not isinstance(raw_entries, (list, tuple)):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for raw in raw_entries:
        if not isinstance(raw, dict):
            continue
        role = raw.get("role")
        status = raw.get("ref_status")
        subject = raw.get("subject")
        raw_assertions = raw.get("assertions")
        if role not in EXPLICIT_ROLES or status not in EXPLICIT_REF_STATUSES:
            continue
        if not isinstance(subject, str):
            continue
        if not isinstance(raw_assertions, list) or not raw_assertions:
            continue
        assertions: list[dict] = []
        for assertion in raw_assertions:
            if not isinstance(assertion, dict):
                continue
            attribute = assertion.get("attribute")
            value = assertion.get("value")
            unit = assertion.get("unit")
            attribute = attribute if isinstance(attribute, str) else ""
            value = value if isinstance(value, str) else ""
            unit = unit if isinstance(unit, str) else ""
            if not (attribute.strip() or value.strip() or unit.strip()):
                continue
            assertions.append(
                {"attribute": attribute, "value": value, "unit": unit}
            )
        if not assertions:
            continue
        entry = {
            "role": "explanatory",
            "ref_status": status,
            "subject": subject,
            "assertions": assertions,
        }
        key = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(copy.deepcopy(entry))
    return out


def render_explicit_judge_lines(entries: list[dict]) -> list[str]:
    """Render explicit judge entries as deterministic plain-text lines."""
    sanitized = build_explicit_judge_entries(entries)
    lines: list[str] = []
    for entry in sanitized:
        subject = _clean_line(entry.get("subject")) or "未命名引用条目"
        status = entry.get("ref_status", "")
        lines.append(
            f"- 显式引用（role={entry['role']}；状态={status}）：{subject}"
        )
        for assertion in entry.get("assertions") or []:
            attribute = _clean_line(assertion.get("attribute"))
            value = assertion.get("value")
            unit = _clean_line(assertion.get("unit"))
            if attribute and value:
                piece = f"{attribute}={value}"
            elif attribute:
                piece = attribute
            else:
                piece = value
            if unit:
                piece = f"{piece} {unit}" if piece else unit
            if piece:
                lines.append(f"  - {_indent_value(piece)}")
    return lines


def merge_judge_entries(contexts: list[dict]) -> dict | None:
    """Merge explicit and inherited judge channels across contexts.

    Only dict entries are kept, in first-seen order, deduplicated per channel
    by stable JSON.  Returned entries are deep copies; inputs are never
    mutated.  Empty channels are omitted and ``None`` is returned if both
    channels are empty.
    """
    if not isinstance(contexts, (list, tuple)):
        return None
    merged: dict[str, list[dict]] = {channel: [] for channel in _JUDGE_CHANNELS}
    seen: dict[str, set[str]] = {channel: set() for channel in _JUDGE_CHANNELS}
    for context in contexts:
        if not isinstance(context, dict):
            continue
        judge = context.get("judge")
        if not isinstance(judge, dict):
            continue
        for channel in _JUDGE_CHANNELS:
            entries = judge.get(channel)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                key = json.dumps(
                    entry, ensure_ascii=False, sort_keys=True, default=str
                )
                if key in seen[channel]:
                    continue
                seen[channel].add(key)
                merged[channel].append(copy.deepcopy(entry))
    payload = {channel: entries for channel, entries in merged.items() if entries}
    return payload or None

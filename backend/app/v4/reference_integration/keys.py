# -*- coding: utf-8 -*-
"""Runtime-only accessors for hidden internal keys and analysis text.

The fields lives on ``HLRRequirement`` as ``exclude=True`` runtime fields, so
legacy serialization stays byte-identical.  All mapping keys in Steps 2-5 use
``req_internal_key`` instead of the display ``requirement_id`` (duplicate HLR
ids are common in real documents).
"""
from __future__ import annotations

from typing import Any


def req_internal_key(hlr: Any) -> str:
    """Return the runtime unit key, falling back to the original requirement id."""
    internal = getattr(hlr, "internal_key", "")
    if isinstance(internal, str) and internal:
        return internal
    rid = getattr(hlr, "requirement_id", "")
    return rid if isinstance(rid, str) else str(rid or "")


def display_text(hlr: Any) -> str:
    """Original requirement content; never altered by reference evidence."""
    content = getattr(hlr, "content", "")
    return content if isinstance(content, str) else str(content or "")


def analysis_text(hlr: Any) -> str:
    """Matching/labeling copy when present, otherwise the original content."""
    match_content = getattr(hlr, "match_content", "")
    if isinstance(match_content, str) and match_content:
        return match_content
    return display_text(hlr)


def get_runtime_context(hlr: Any) -> dict:
    """Return the runtime reference context dict (empty when absent)."""
    context = getattr(hlr, "reference_context", None)
    if isinstance(context, dict):
        return dict(context)
    return {}

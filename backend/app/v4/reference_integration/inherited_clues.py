# -*- coding: utf-8 -*-
"""Extract inherited name clues for reverse matching.

Only structured identity/assertion name columns are projected.  Routing
fields (label/bus/direction), data attributes and free text are never
inferred here.
"""
from __future__ import annotations

from typing import Any

from app.v4.references.inherited_scope import strict_header_role

_IDENTITY_NAME_ROLES = ("signal", "parameter", "label")
_NAME_ROLES = frozenset(_IDENTITY_NAME_ROLES)


def extract_inherited_match_clues(rows: Any) -> list[str]:
    """Return deduplicated name values from inherited rows, preserving order."""
    clues: list[str] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if not isinstance(value, str):
            return
        text = value.strip()
        if not text or text in seen:
            return
        seen.add(text)
        clues.append(text)

    if not isinstance(rows, (list, tuple)):
        return clues
    for row in rows:
        if not isinstance(row, dict):
            continue
        identity = row.get("identity")
        if isinstance(identity, dict):
            for role in _IDENTITY_NAME_ROLES:
                add(identity.get(role))
        assertions = row.get("assertions")
        if not isinstance(assertions, (list, tuple)):
            continue
        for assertion in assertions:
            if not isinstance(assertion, dict):
                continue
            attribute = assertion.get("attribute")
            if not isinstance(attribute, str):
                continue
            if strict_header_role(attribute) in _NAME_ROLES:
                add(assertion.get("raw_value"))
    return clues

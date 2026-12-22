# -*- coding: utf-8 -*-
"""Reverse reference resolution & evidence enrichment (role A).

Public entrypoints live in :mod:`app.v4.references.service`.
This package deliberately has no import-time side effects so the feature can
stay completely dormant while disabled.
"""
from __future__ import annotations

SCHEMA_VERSION = "1"
PARSE_VERSION = "1"
RESOLVE_VERSION = "2"
PROMPT_VERSION = "1"

__all__ = [
    "SCHEMA_VERSION",
    "PARSE_VERSION",
    "RESOLVE_VERSION",
    "PROMPT_VERSION",
]

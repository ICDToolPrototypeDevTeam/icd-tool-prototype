# -*- coding: utf-8 -*-
"""Reference resolution options (schema v1)."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any

DEFAULT_OPTIONS: dict[str, Any] = {
    "enabled": False,
    "same_document": True,
    "cross_document": True,
    "enable_rule_detection": True,
    "enable_llm_detection": True,
    "enable_semantic_search": False,
    "max_reference_depth": 3,
    "max_candidate_blocks": 10,
    "enable_evidence_validation": True,
    "preserve_original_content": True,
}

_BOOL_FIELDS = {
    "enabled",
    "same_document",
    "cross_document",
    "enable_rule_detection",
    "enable_llm_detection",
    "enable_semantic_search",
    "enable_evidence_validation",
    "preserve_original_content",
}
_INT_FIELDS = {"max_reference_depth", "max_candidate_blocks"}


@dataclass(frozen=True)
class ReferenceOptions:
    enabled: bool = False
    same_document: bool = True
    cross_document: bool = True
    enable_rule_detection: bool = True
    enable_llm_detection: bool = True
    enable_semantic_search: bool = False
    max_reference_depth: int = 3
    max_candidate_blocks: int = 10
    enable_evidence_validation: bool = True
    preserve_original_content: bool = True

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def normalize_options(raw: dict[str, Any] | None) -> ReferenceOptions:
    """Validate and normalize a reference option dict.

    Unknown keys are rejected.  ``preserve_original_content`` and
    ``enable_evidence_validation`` are invariants and cannot be disabled.
    Vector search is not implemented in this round, so enabling it is
    rejected rather than silently ignored.
    """
    if raw is None:
        return ReferenceOptions(**DEFAULT_OPTIONS)
    if not isinstance(raw, dict):
        raise ValueError("reference options must be a mapping")

    if any(not isinstance(key, str) for key in raw):
        raise ValueError("reference option keys must be strings")
    unknown = sorted(set(raw) - set(DEFAULT_OPTIONS))
    if unknown:
        raise ValueError(f"unknown reference option(s): {', '.join(unknown)}")

    merged: dict[str, Any] = dict(DEFAULT_OPTIONS)
    merged.update(raw)

    for key in _BOOL_FIELDS:
        value = merged[key]
        if not isinstance(value, bool):
            raise ValueError(f"option {key!r} must be a boolean")
    for key in _INT_FIELDS:
        value = merged[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"option {key!r} must be an integer")
        if value < 1:
            raise ValueError(f"option {key!r} must be >= 1")

    if not merged["preserve_original_content"]:
        raise ValueError("preserve_original_content is an invariant in this round")
    if not merged["enable_evidence_validation"]:
        raise ValueError("enable_evidence_validation is an invariant in this round")
    if merged["enable_semantic_search"]:
        raise ValueError(
            "enable_semantic_search is not supported: vector search is not implemented"
        )

    return ReferenceOptions(**merged)


def options_to_dict(opts: ReferenceOptions) -> dict[str, Any]:
    return opts.to_dict()

# -*- coding: utf-8 -*-
"""Reverse reference-resolution option contract (B-owned).

These options are additive to the existing reverse upload form.  Old clients
and old manifests have no ``reference_options`` field and therefore stay
disabled without going through the strict validation below.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Mapping


class ReferenceValidationError(ValueError):
    """Strict option validation error carrying a stable, non-sensitive code."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = str(code)
        self.message = str(message or code)
        super().__init__(f"{self.code}: {self.message}" if message else self.code)


_BOOL_KEYS = (
    "enabled",
    "same_document",
    "cross_document",
    "enable_rule_detection",
    "enable_llm_detection",
    "enable_semantic_search",
    "enable_evidence_validation",
    "preserve_original_content",
)
_INT_RANGES: dict[str, tuple[int, int]] = {
    "max_reference_depth": (1, 10),
    "max_candidate_blocks": (1, 100),
}

# Fixed key order / defaults.  The public default is always disabled.
DEFAULT_REFERENCE_OPTIONS: dict = {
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

_KNOWN_KEYS = frozenset(DEFAULT_REFERENCE_OPTIONS)


def _validate_one(key: str, value: object) -> object:
    if key in _BOOL_KEYS:
        # bool is a subclass of int in Python; reject 0/1 and strings strictly.
        if type(value) is not bool:
            raise ReferenceValidationError(
                "invalid_option_type", f"{key} must be a boolean"
            )
        return value
    if key in _INT_RANGES:
        if type(value) is not int:
            raise ReferenceValidationError(
                "invalid_option_type", f"{key} must be an integer"
            )
        low, high = _INT_RANGES[key]
        if value < low or value > high:
            raise ReferenceValidationError(
                "invalid_option_range",
                f"{key} must be between {low} and {high}",
            )
        return value
    raise ReferenceValidationError("unknown_option_key", f"unknown option: {key}")


def normalize_reference_options(options: dict | None) -> dict:
    """Fill defaults and validate the strict reference_options contract.

    - unknown keys are rejected (only for the new reference_options field);
    - bool/int types are strictly distinguished and int ranges are checked;
    - ``preserve_original_content=false`` and
      ``enable_evidence_validation=false`` are unsupported;
    - ``enable_semantic_search=true`` has no vector backend and is rejected.
    """
    if options is None:
        return dict(DEFAULT_REFERENCE_OPTIONS)
    if not isinstance(options, dict):
        raise ReferenceValidationError(
            "invalid_options_object", "reference_options must be a JSON object"
        )
    for key in options:
        if not isinstance(key, str) or key not in _KNOWN_KEYS:
            raise ReferenceValidationError(
                "unknown_option_key", f"unknown option: {key!r}"
            )

    normalized = dict(DEFAULT_REFERENCE_OPTIONS)
    for key, value in options.items():
        normalized[key] = _validate_one(key, value)

    if normalized["enable_semantic_search"] is True:
        # No vector backend is implemented in this round; never silently ignore.
        raise ReferenceValidationError(
            "semantic_search_unsupported",
            "enable_semantic_search is not supported without a vector backend",
        )
    if normalized["preserve_original_content"] is not True:
        raise ReferenceValidationError(
            "unsupported_option_value",
            "preserve_original_content must be true",
        )
    if normalized["enable_evidence_validation"] is not True:
        raise ReferenceValidationError(
            "unsupported_option_value",
            "enable_evidence_validation must be true",
        )
    return normalized


def parse_reference_options_form(raw: str | None) -> dict:
    """Parse the multipart ``reference_options`` JSON string.

    Missing/empty input keeps the legacy disabled defaults.  Malformed JSON,
    non-object JSON, unknown keys, strict type/range errors, and unsupported
    option values all raise :class:`ReferenceValidationError`.
    """
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return dict(DEFAULT_REFERENCE_OPTIONS)
    if not isinstance(raw, str):
        raise ReferenceValidationError(
            "invalid_options_payload", "reference_options must be a JSON string"
        )
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ReferenceValidationError(
            "invalid_options_json", "reference_options is not valid JSON"
        ) from exc
    if not isinstance(parsed, dict):
        raise ReferenceValidationError(
            "invalid_options_object", "reference_options must be a JSON object"
        )
    return normalize_reference_options(parsed)


def reference_options_digest(options: dict) -> str:
    """SHA-256 of canonical JSON (sorted keys, UTF-8, no spaces)."""
    normalized = normalize_reference_options(options)
    canonical = json.dumps(
        normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ReferenceRuntimeLimits:
    """Hard runtime limits owned by B (P1 invoke / large group sharding)."""

    reference_max_unit_rows: int = 200
    reference_max_units_per_requirement: int = 1000
    reference_invoke_concurrency: int = 2
    reference_invoke_timeout_s: float = 30.0
    reference_invoke_retries: int = 2


def _env_int(env: Mapping[str, str], key: str, default: int, *, minimum: int = 1) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ReferenceValidationError(
            "invalid_runtime_limit", f"{key} must be an integer"
        ) from exc
    if value < minimum:
        raise ReferenceValidationError(
            "invalid_runtime_limit", f"{key} must be >= {minimum}"
        )
    return value


def _env_float(
    env: Mapping[str, str], key: str, default: float, *, minimum: float = 0.1
) -> float:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ReferenceValidationError(
            "invalid_runtime_limit", f"{key} must be a number"
        ) from exc
    if value < minimum:
        raise ReferenceValidationError(
            "invalid_runtime_limit", f"{key} must be >= {minimum}"
        )
    return value


def runtime_limits_from_env(env: Mapping[str, str] | None = None) -> ReferenceRuntimeLimits:
    """Read runtime limits from environment (explicit mapping for tests)."""
    source = os.environ if env is None else env
    defaults = ReferenceRuntimeLimits()
    return ReferenceRuntimeLimits(
        reference_max_unit_rows=_env_int(
            source, "REFERENCE_MAX_UNIT_ROWS", defaults.reference_max_unit_rows
        ),
        reference_max_units_per_requirement=_env_int(
            source,
            "REFERENCE_MAX_UNITS_PER_REQUIREMENT",
            defaults.reference_max_units_per_requirement,
        ),
        reference_invoke_concurrency=_env_int(
            source,
            "REFERENCE_INVOKE_CONCURRENCY",
            defaults.reference_invoke_concurrency,
        ),
        reference_invoke_timeout_s=_env_float(
            source,
            "REFERENCE_INVOKE_TIMEOUT_S",
            defaults.reference_invoke_timeout_s,
        ),
        reference_invoke_retries=_env_int(
            source,
            "REFERENCE_INVOKE_RETRIES",
            defaults.reference_invoke_retries,
            minimum=0,
        ),
    )

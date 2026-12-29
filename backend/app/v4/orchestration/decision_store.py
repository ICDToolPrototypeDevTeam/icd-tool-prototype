# -*- coding: utf-8 -*-
"""Attempt-isolated judgment cache, commit markers and case restore (F3-04 W2).

Pure standard library (plus the stdlib-only orchestration ``contracts`` and
``ledger`` modules).  No FastAPI / Pydantic / provider client / ``llm_cache`` /
runtime module is imported here, and nothing reads environment variables or a
real model configuration.

Design summary
--------------

* Every :meth:`CaseDecisionStore.begin_attempt` allocates a unique ``attempt_id``
  and a brand-new empty :class:`JudgeLedger`.  The initial ledger is archived
  at ``<decision dir>/judge_attempt_ledgers/<attempt_id>.json`` and a small
  non-authoritative attempt status sidecar (``<attempt_id>.status.json``) is
  written next to it.
* :meth:`CaseDecisionStore.commit` performs, in this exact order:

  1. durably ``cache.put(key, envelope)`` for every adopted judgment in
     ``result.adopted_order`` (only adopted successes);
  2. ``ledger.freeze_case(result, cache_refs=...)``;
  3. ``ledger.atomic_write(attempt.ledger_path)`` (the frozen ledger archive);
  4. append one complete decision entry and atomically replace the decision
     record file with ``os.replace`` -- this is the sole commit marker.

  Failures propagate.  A failure before step 4 leaves no marker: ``load``
  returns ``None`` and a new attempt recomputes the whole case with a new
  ledger.  Old archives / cache entries / decision entries are never deleted
  or rewritten.
* Cache keys are deterministic, versioned and content-addressed::

      adopted-v1:sha256(canonical_json({
          "namespace": "adopted-v1",
          "prompt_version": "fast3-judge-v1",
          "validity_version": "fast3-valid-1",
          "snapshot_revision": <snapshot.revision>,
          "case_id": <case id>,
          "instance_id": <candidate / model instance id>,
          "effective_model": <frozen selected.model>,
          "thinking": <frozen bool>,
          "judgment_sha256": sha256(canonical_json(judgment)),
      }))

  ``effective_model``/``thinking`` come only from the frozen public snapshot
  fields.  Provider environment, returned-model aliases and usage metadata are
  not identity inputs.  The payload digest makes the key content-addressed: a
  later attempt that adopts a *different* stochastic output for the same
  identity derives a different key, so it never collides with (or silently
  discards its payload in favour of) an orphan entry left by an interrupted
  attempt.  Identical output and identical identity produce the same key; the
  durable cache treats re-putting that identical entry as idempotent and
  refuses to overwrite it with anything else.
* ``FileJudgmentCache`` appends one checksummed JSON line per durable entry
  (canonical UTF-8 JSON, no pickle), flushes and ``fsync``s before returning.
  Torn halves, bad JSON, bad fields, checksum mismatches and error/placeholder
  payloads are never returned as valid entries.  A torn tail is preserved; a
  later put only separates it with a newline before appending.
* :meth:`CaseDecisionStore.load` restores only the latest committed entry of a
  case after validating schema, snapshot revision, versions, candidate set,
  frozen decision, exact adopted/judge order, one judgment per adopted
  provider (in order), failures, cache references and every referenced cache
  entry (structure, identity metadata, digest, content and injected/default
  substantive-judgment validator).  Any missing/bad/conflicting piece raises
  :class:`UnrestorableCase`; there is no partial restore and no fallback to an
  older decision.  Orphan cache entries without a marker are never consulted.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from app.v4.orchestration.contracts import (
    CaseDecision,
    CaseRaceResult,
    DecisionReason,
    ErrorCategory,
    Failure,
    is_secret_key_name,
    redact_text,
)
from app.v4.orchestration.ledger import JudgeLedger, LedgerError, load_ledger

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

DECISION_SCHEMA_VERSION = 1
CACHE_RECORD_SCHEMA_VERSION = 1
CACHE_ENTRY_SCHEMA_VERSION = 1
ATTEMPT_STATUS_SCHEMA_VERSION = 1

#: Namespaces / versions are part of every cache key and of every validation.
JUDGMENT_CACHE_NAMESPACE = "adopted-v1"
JUDGMENT_PROMPT_VERSION = "fast3-judge-v1"
JUDGMENT_VALIDITY_VERSION = "fast3-valid-1"

CACHE_ENTRY_KIND = "fast3.adopted-judgment"
CACHE_RECORD_KIND = "fast3.judgment-cache-record"

#: Suggested decision-record filename inside a task directory.
DECISION_RECORD_FILENAME = "judge_decisions.json"
#: Deterministic subdirectory (next to the decision record) holding archives.
ATTEMPT_LEDGER_DIRNAME = "judge_attempt_ledgers"
ATTEMPT_LEDGER_SUFFIX = ".json"
#: Non-authoritative per-attempt status sidecar suffix (same subdirectory).
ATTEMPT_STATUS_SUFFIX = ".status.json"

ATTEMPT_ID_PREFIX = "att-"
ATTEMPT_STATE_PENDING = "pending"
ATTEMPT_STATE_COMMITTED = "committed"
ATTEMPT_STATE_ABANDONED = "abandoned"
ATTEMPT_STATE_INTERRUPTED_UNKNOWN = "interrupted_unknown"

#: Bounds for model-controlled / attribution text sanitised by the shared redactor.
JUDGMENT_TEXT_LIMIT = 32768
ATTRIBUTION_TEXT_LIMIT = 256
#: Optional non-identity actual-usage / returned-model attribution fields.
ATTRIBUTION_FIELDS = ("frozen_instance_id", "configured_model", "returned_model", "model_source", "usage")
USAGE_VALUE_LIMIT = 10 ** 15

_ATTEMPT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,35}$")
_ATTRIBUTION_FIELD_SET = frozenset(ATTRIBUTION_FIELDS)
_MODEL_SOURCE_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_USAGE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_USAGE_MAX_ENTRIES = 64
_USAGE_MAX_DEPTH = 3
_USAGE_MAX_CHILDREN = 32
_ATTEMPT_FINAL_STATES = (ATTEMPT_STATE_ABANDONED, ATTEMPT_STATE_INTERRUPTED_UNKNOWN)
_STATUS_STATES = (ATTEMPT_STATE_PENDING,) + _ATTEMPT_FINAL_STATES
_SAFE_REASON_LIMIT = 160
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RECORD_TOP_FIELDS = frozenset({"schema_version", "decisions"})
_CACHE_RECORD_FIELDS = frozenset({"schema_version", "kind", "key", "entry", "entry_sha256"})
_CACHE_ENVELOPE_FIELDS = frozenset({"schema_version", "kind", "key", "identity", "judgment"})
_CACHE_IDENTITY_FIELDS = frozenset({
    "namespace",
    "prompt_version",
    "validity_version",
    "snapshot_revision",
    "case_id",
    "instance_id",
    "effective_model",
    "thinking",
    "judgment_sha256",
})
_STATUS_FIELDS = frozenset({
    "schema_version",
    "attempt_id",
    "case_id",
    "snapshot_revision",
    "state",
    "reason",
    "begun_at",
    "updated_at",
})
_ENTRY_FIELDS = (
    "schema_version",
    "case_id",
    "attempt_id",
    "snapshot_revision",
    "cache_namespace",
    "prompt_version",
    "validity_version",
    "candidates",
    "target",
    "adopted_order",
    "judge_order",
    "decision",
    "decided_at",
    "revision",
    "cache_refs",
    "judgments",
    "failures",
    "committed_at",
)
#: ``attributions`` is an optional additive field; entries written before it existed remain readable.
_ENTRY_FIELD_SET = frozenset(_ENTRY_FIELDS) | frozenset({"attributions"})


# ---------------------------------------------------------------------------
# Domain errors (messages never include judgment payloads or secrets)
# ---------------------------------------------------------------------------


class DecisionStoreError(Exception):
    """Base class for decision-store domain errors."""


class InvalidDecisionError(DecisionStoreError, ValueError):
    """The supplied result / arguments cannot be committed by this store."""


class InvalidAttributionError(InvalidDecisionError):
    """Optional actual-usage/returned-model attributions are invalid or out of contract."""


class InvalidSnapshotError(DecisionStoreError, ValueError):
    """The supplied snapshot does not expose the required public fields."""


class UnsafeAttemptIdError(DecisionStoreError, ValueError):
    """An attempt id is unsafe for filenames or is not unique."""


class InvalidAttemptError(DecisionStoreError, ValueError):
    """An attempt handle is misused or the attempt is no longer committable."""


class ForeignAttemptError(InvalidAttemptError):
    """The attempt handle was not issued by this store instance."""


class AttemptAlreadyCommittedError(InvalidAttemptError):
    """This attempt already has a committed decision; its order is immutable."""


class AttemptAbandonedError(InvalidAttemptError):
    """The attempt was abandoned or marked interrupted-unknown."""


class CommitConflictError(InvalidAttemptError):
    """A partially started commit of this attempt is bound to another result."""


class LedgerAlreadyFrozenError(InvalidAttemptError):
    """The attempt ledger already froze this case outside this commit attempt."""


class UnrestorableCase(DecisionStoreError):
    """A persisted decision exists for the case but cannot be restored safely."""

    def __init__(
        self,
        detail: str,
        *,
        code: str = "unrestorable",
        attempt_id: str | None = None,
        case_id: str | None = None,
    ) -> None:
        self.code = code
        self.detail = detail
        self.reason = detail
        self.attempt_id = attempt_id
        self.case_id = case_id
        message = f"case decision is not restorable ({code}): {detail}"
        if attempt_id is not None:
            message += f" [attempt {attempt_id}]"
        super().__init__(message)


class DecisionRecordError(DecisionStoreError):
    """The decision marker file cannot be read or merged safely."""

    def __init__(self, detail: str, *, code: str = "record_error") -> None:
        self.detail = detail
        self.code = code
        super().__init__(detail)


class DecisionRecordCorruptError(DecisionRecordError):
    """The decision marker file is not readable valid JSON."""


class DecisionRecordSchemaError(DecisionRecordError):
    """The decision marker file does not match the strict schema."""


class JudgmentCacheError(Exception):
    """Base class for durable judgment-cache errors."""


class InvalidJudgmentPayload(JudgmentCacheError, ValueError):
    """A cache put was refused because the payload is not a valid adopted entry."""


class JudgmentCacheConflictError(JudgmentCacheError):
    """An existing durable entry for the same key must not be overwritten."""


class _JsonValueError(ValueError):
    """Internal: value is outside the strict JSON data model."""


class _StrictJSONError(ValueError):
    """Internal: non-standard JSON token or duplicate object key."""


class _RestoreProblem(Exception):
    """Internal: a single safe reason why a persisted entry is unrestorable."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail)


# ---------------------------------------------------------------------------
# Strict JSON helpers
# ---------------------------------------------------------------------------


def _to_plain_json(value: Any, *, _seen: set[int] | None = None, _depth: int = 0) -> Any:
    """Deep-convert a JSON-like value to fresh plain dict/list/scalars.

    Accepts frozen mapping proxies and tuples (as JSON arrays).  Rejects
    non-string mapping keys, non-finite floats, cycles, unsupported objects
    and excessive depth.  Never consults pickle or ``__reduce__``.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = str(value)
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise _JsonValueError("non-encodable text") from None
        return text
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _JsonValueError("non-finite float")
        return value
    if isinstance(value, Mapping):
        if _depth > 128:
            raise _JsonValueError("too deep")
        seen = set() if _seen is None else _seen
        oid = id(value)
        if oid in seen:
            raise _JsonValueError("cycle")
        seen.add(oid)
        try:
            result: dict[str, Any] = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise _JsonValueError("non-string key")
                try:
                    key.encode("utf-8")
                except UnicodeEncodeError:
                    raise _JsonValueError("non-encodable key") from None
                result[str(key)] = _to_plain_json(item, _seen=seen, _depth=_depth + 1)
            return result
        finally:
            seen.discard(oid)
    if isinstance(value, (list, tuple)):
        if _depth > 128:
            raise _JsonValueError("too deep")
        seen = set() if _seen is None else _seen
        oid = id(value)
        if oid in seen:
            raise _JsonValueError("cycle")
        seen.add(oid)
        try:
            return [_to_plain_json(item, _seen=seen, _depth=_depth + 1) for item in value]
        finally:
            seen.discard(oid)
    raise _JsonValueError("unsupported type")


def _canonical_bytes(plain: Any) -> bytes:
    """Canonical UTF-8 JSON used for keys, digests and fingerprints."""
    return json.dumps(
        plain,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utf8_ok(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _require_case_id(case_id: Any) -> str:
    if not isinstance(case_id, str) or not case_id.strip() or not _utf8_ok(case_id):
        raise InvalidDecisionError("case_id must be a non-empty UTF-8 string")
    return case_id


def _text_digest(text: str) -> str:
    return "sha256:" + _sha256_hex(text.encode("utf-8"))


def _case_id_digest(case_id: str) -> str:
    return _text_digest(case_id)


def _valid_text_digest(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None:
        return value
    return None


def _reject_json_constant(_token: str) -> Any:
    raise _StrictJSONError("non-standard JSON constant")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _StrictJSONError("duplicate object key")
        result[key] = value
    return result


def _strict_json_loads(text: str) -> Any:
    return json.loads(
        text,
        parse_constant=_reject_json_constant,
        object_pairs_hook=_reject_duplicate_keys,
    )


def _finite_float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(number):
        return None
    return 0.0 if number == 0 else number


class _SanitizeError(ValueError):
    """Internal: model-controlled text/metadata cannot be normalised safely."""


def _sanitize_model_string(value: str, *, limit: int) -> str:
    """Redact one model-controlled / metadata string with the shared redactor.

    The string is always passed through :func:`contracts.redact_text` (shared
    credential/endpoint redactor).  If the redactor changed nothing, ordinary
    text is returned byte-for-byte unchanged (so normal Chinese analysis,
    punctuation and whitespace survive); text that needed redaction or was
    over ``limit`` is stored in the redactor's normalised/bounded form.
    """
    if value == "" or not value.strip():
        # Never turn empty/whitespace-only strings into the redactor's
        # "model call failed" fallback; structure validation decides validity.
        return value
    normalised = " ".join(value.split())
    cleaned = redact_text(value, limit=limit)
    if len(normalised) > limit:
        baseline = normalised[: max(1, limit - 3)].rstrip() + "..."
    else:
        baseline = normalised
    if cleaned == baseline:
        if len(value) <= limit:
            return value
        return cleaned
    return cleaned


def _sanitize_model_tree(value: Any, *, limit: int) -> Any:
    """Recursively sanitise every string (and sensitive mapping value) in plain JSON."""
    if isinstance(value, str):
        return _sanitize_model_string(value, limit=limit)
    if isinstance(value, list):
        return [_sanitize_model_tree(item, limit=limit) for item in value]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise _SanitizeError("mapping key is not a string")
            clean_key = _sanitize_model_string(key, limit=limit)
            if is_secret_key_name(key) or is_secret_key_name(clean_key):
                clean_item: Any = "***"
            else:
                clean_item = _sanitize_model_tree(item, limit=limit)
            if clean_key in cleaned:
                raise _SanitizeError("sanitised mapping key collision")
            cleaned[clean_key] = clean_item
        return cleaned
    return value


def _sanitize_judgment_mapping(plain: dict[str, Any]) -> dict[str, Any]:
    """Authoritative canonical form of one model-controlled adopted judgment.

    Applied before fingerprint/key/envelope derivation at commit; load and
    cache reads require already-sanitised data.  Raises :class:`_SanitizeError`.
    """
    if not isinstance(plain, dict):
        raise _SanitizeError("judgment is not a mapping")
    cleaned = _sanitize_model_tree(plain, limit=JUDGMENT_TEXT_LIMIT)
    if not isinstance(cleaned, dict):
        raise _SanitizeError("judgment is not a mapping")
    return cleaned


# ---------------------------------------------------------------------------
# Optional non-identity actual attribution channel (never enters cache keys)
# ---------------------------------------------------------------------------


def _normalize_usage_value(value: Any, *, depth: int = 0, counter: list[int] | None = None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InvalidAttributionError("usage must be a mapping of numeric accounting metrics")
    if depth > _USAGE_MAX_DEPTH or len(value) > _USAGE_MAX_CHILDREN:
        raise InvalidAttributionError("usage nesting or width exceeds the bounded limit")
    counts = counter if counter is not None else [0]
    result: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str) or _USAGE_KEY_RE.fullmatch(key) is None or is_secret_key_name(key):
            raise InvalidAttributionError("usage keys must be safe lowercase accounting metric names")
        counts[0] += 1
        if counts[0] > _USAGE_MAX_ENTRIES:
            raise InvalidAttributionError("usage has too many metrics")
        if isinstance(item, Mapping):
            result[key] = _normalize_usage_value(item, depth=depth + 1, counter=counts)
        elif item is None:
            result[key] = None
        elif isinstance(item, bool):
            raise InvalidAttributionError("usage values must be finite non-negative numbers, null or nested mappings")
        elif isinstance(item, int):
            if item < 0 or item > USAGE_VALUE_LIMIT:
                raise InvalidAttributionError("usage integer is outside the bounded non-negative range")
            result[key] = int(item)
        elif isinstance(item, float):
            if not math.isfinite(item) or item < 0 or item > USAGE_VALUE_LIMIT:
                raise InvalidAttributionError("usage number is outside the bounded finite non-negative range")
            result[key] = 0.0 if item == 0 else float(item)
        else:
            raise InvalidAttributionError("usage values must be finite non-negative numbers, null or nested mappings")
    return result


def _normalize_attributions(
    attributions: Mapping[str, Mapping[str, Any]] | None,
    decision: CaseDecision,
    identity: _SnapshotIdentity,
) -> dict[str, dict[str, Any]]:
    """Validate/sanitise optional attributions for adopted successes only.

    Output order follows ``decision.adopted_order`` for supplied providers.
    Each stored attribution always carries ``frozen_instance_id`` and
    ``configured_model`` (non-secret values frozen from the snapshot) plus
    whichever safe optional fields the caller supplied.  These values are
    never inputs to cache keys, envelopes, judgment digests or judgment content.
    """
    if attributions is None:
        return {}
    if not isinstance(attributions, Mapping):
        raise InvalidAttributionError("attributions must be a mapping keyed by adopted provider")
    adopted = tuple(decision.adopted_order)
    for key in attributions.keys():
        if not isinstance(key, str) or key not in adopted:
            raise InvalidAttributionError("attributions may only contain adopted provider keys")
    result: dict[str, dict[str, Any]] = {}
    for index, provider in enumerate(adopted):
        if provider not in attributions:
            continue
        raw = attributions[provider]
        if not isinstance(raw, Mapping):
            raise InvalidAttributionError(f"attribution for adopted provider at position {index} must be a mapping")
        for key in raw.keys():
            if not isinstance(key, str) or key not in _ATTRIBUTION_FIELD_SET:
                raise InvalidAttributionError(
                    f"attribution for adopted provider at position {index} has an unknown field"
                )
        try:
            effective_model, _thinking = identity.spec_for(provider)
        except InvalidSnapshotError:
            raise InvalidAttributionError("attributions refer to a provider outside the frozen snapshot") from None
        expected_configured = _sanitize_model_string(effective_model, limit=ATTRIBUTION_TEXT_LIMIT)
        if "frozen_instance_id" in raw:
            supplied_id = raw["frozen_instance_id"]
            if not isinstance(supplied_id, str) or supplied_id != provider:
                raise InvalidAttributionError(
                    f"attribution frozen_instance_id at position {index} must equal the adopted instance id"
                )
        if "configured_model" in raw:
            supplied_model = raw["configured_model"]
            if not isinstance(supplied_model, str) or supplied_model not in (effective_model, expected_configured):
                raise InvalidAttributionError(
                    f"attribution configured_model at position {index} does not match the frozen effective model"
                )
        normalised: dict[str, Any] = {
            "frozen_instance_id": provider,
            "configured_model": expected_configured,
        }
        if "returned_model" in raw:
            returned = raw["returned_model"]
            if returned is None:
                normalised["returned_model"] = None
            elif (
                not isinstance(returned, str)
                or not returned.strip()
                or not _utf8_ok(returned)
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in returned)
            ):
                raise InvalidAttributionError(f"attribution returned_model at position {index} must be a safe string or null")
            else:
                normalised["returned_model"] = _sanitize_model_string(returned, limit=ATTRIBUTION_TEXT_LIMIT)
        if "model_source" in raw:
            source = raw["model_source"]
            if not isinstance(source, str) or not _utf8_ok(source):
                raise InvalidAttributionError(f"attribution model_source at position {index} must be a safe token")
            cleaned_source = _sanitize_model_string(source, limit=64)
            if _MODEL_SOURCE_RE.fullmatch(cleaned_source) is None:
                raise InvalidAttributionError(f"attribution model_source at position {index} must match [a-z][a-z0-9_]*")
            normalised["model_source"] = cleaned_source
        if "usage" in raw:
            usage = raw["usage"]
            normalised["usage"] = None if usage is None else _normalize_usage_value(usage)
        result[provider] = normalised
    return result


# ---------------------------------------------------------------------------
# Conservative default substantive-judgment validator
# ---------------------------------------------------------------------------

_BAD_STATUS_VALUES = frozenset({
    "error",
    "errors",
    "errored",
    "failed",
    "fail",
    "failure",
    "skipped",
    "skip",
    "placeholder",
    "unavailable",
    "unhealthy",
    "cancelled",
    "canceled",
    "timeout",
    "timed_out",
    "aborted",
    "invalid",
    "invalid_output",
    "missing",
    "empty",
    "none",
    "null",
})
_BAD_DIFFERENCE_VALUES = frozenset({
    "error",
    "errors",
    "failed",
    "failure",
    "skipped",
    "placeholder",
    "timeout",
    "timed_out",
    "cancelled",
    "canceled",
    "aborted",
    "unavailable",
})
_TRUTHY_PLACEHOLDER_KEYS = frozenset({
    "error",
    "errors",
    "errorcode",
    "errormsg",
    "errormessage",
    "failure",
    "failures",
    "fallback",
    "iserror",
    "haserror",
    "iserrorplaceholder",
    "errorplaceholder",
    "isplaceholder",
    "placeholder",
    "skipped",
    "isskipped",
    "skip",
    "failed",
    "isfailed",
    "invalid",
    "isinvalid",
    "abandoned",
    "isabandoned",
    "ignored",
    "isignored",
})
_FALSE_SUCCESS_KEYS = frozenset({"ok", "success"})


def default_judgment_validator(judgment: Any) -> bool:
    """Conservative structural screen for an adopted judgment payload.

    A payload is accepted only when it is a non-empty, JSON-compatible mapping
    that does not carry top-level error / SKIPPED / placeholder markers.  The
    screen is intentionally structural (it knows the project's error
    placeholder shape ``coverage_status="error"`` / non-empty ``error_type`` /
    ``SKIPPED`` and common explicit failure flags) and does not attempt to
    re-implement the full judge output schema; callers may inject an extra
    validator to tighten it.  Any exception or doubt yields ``False``.
    """
    if not isinstance(judgment, Mapping):
        return False
    try:
        plain = _to_plain_json(judgment)
    except Exception:  # noqa: BLE001 - hostile mappings are simply invalid
        return False
    if not isinstance(plain, dict) or not plain:
        return False
    compact: dict[str, Any] = {}
    for key, value in plain.items():
        if not isinstance(key, str):
            return False
        alias = re.sub(r"[^a-z0-9]", "", key.lower())
        if not alias or alias in compact:
            # Ambiguous duplicate aliases (e.g. error_type + errorType) must not last-win.
            return False
        compact[alias] = value
    # error_type: absent/null/"" allowed; ANY non-empty text (even whitespace) is failure evidence
    if "errortype" in compact:
        value = compact["errortype"]
        if value is None or value == "":
            pass
        elif not isinstance(value, str):
            return False
        else:
            return False
    for status_key in ("coveragestatus", "status"):
        if status_key in compact:
            value = compact[status_key]
            if not isinstance(value, str) or not value.strip():
                return False
            if value.strip().casefold() in _BAD_STATUS_VALUES:
                return False
    if "differencetype" in compact:
        value = compact["differencetype"]
        if value is not None:
            if not isinstance(value, str):
                return False
            if value.strip().casefold() in _BAD_DIFFERENCE_VALUES:
                return False
    for marker in _TRUTHY_PLACEHOLDER_KEYS:
        if marker in compact and compact[marker]:
            return False
    for success_key in _FALSE_SUCCESS_KEYS:
        if success_key in compact and compact[success_key] is False:
            return False
    # Only the canonical sanitised form is a valid substantive payload: raw
    # credentials/endpoints in a judgment or sensitive-key value are rejected.
    try:
        canonical = _sanitize_judgment_mapping(plain)
        if _canonical_bytes(canonical) != _canonical_bytes(plain):
            return False
    except Exception:  # noqa: BLE001
        return False
    return True


# ---------------------------------------------------------------------------
# Versioned content-addressed cache envelope
# ---------------------------------------------------------------------------


def _build_cache_envelope(
    *,
    namespace: str,
    prompt_version: str,
    validity_version: str,
    snapshot_revision: str,
    case_id: str,
    instance_id: str,
    effective_model: str,
    thinking: bool,
    judgment_plain: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    judgment_digest = _sha256_hex(_canonical_bytes(judgment_plain))
    identity = {
        "namespace": namespace,
        "prompt_version": prompt_version,
        "validity_version": validity_version,
        "snapshot_revision": snapshot_revision,
        "case_id": case_id,
        "instance_id": instance_id,
        "effective_model": effective_model,
        "thinking": thinking,
        "judgment_sha256": judgment_digest,
    }
    key = f"{namespace}:{_sha256_hex(_canonical_bytes(identity))}"
    envelope = {
        "schema_version": CACHE_ENTRY_SCHEMA_VERSION,
        "kind": CACHE_ENTRY_KIND,
        "key": key,
        "identity": identity,
        "judgment": judgment_plain,
    }
    return key, envelope


def _inspect_cache_envelope(envelope: Any) -> tuple[bool, str]:
    """Validate one plain-JSON adopted-judgment envelope self-consistently."""
    if not isinstance(envelope, dict) or set(envelope.keys()) != _CACHE_ENVELOPE_FIELDS:
        return False, "envelope_fields"
    version = envelope["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != CACHE_ENTRY_SCHEMA_VERSION:
        return False, "envelope_schema_version"
    if envelope["kind"] != CACHE_ENTRY_KIND:
        return False, "envelope_kind"
    identity = envelope["identity"]
    if not isinstance(identity, dict) or set(identity.keys()) != _CACHE_IDENTITY_FIELDS:
        return False, "identity_fields"
    for name in (
        "namespace",
        "prompt_version",
        "validity_version",
        "snapshot_revision",
        "case_id",
        "instance_id",
        "effective_model",
    ):
        value = identity[name]
        if not isinstance(value, str) or not value.strip():
            return False, "identity_values"
    if not isinstance(identity["thinking"], bool):
        return False, "identity_thinking"
    digest = identity["judgment_sha256"]
    if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
        return False, "identity_digest"
    key = envelope["key"]
    if not isinstance(key, str) or not key:
        return False, "envelope_key"
    judgment = envelope["judgment"]
    if not isinstance(judgment, dict) or not default_judgment_validator(judgment):
        return False, "judgment_not_substantive"
    try:
        actual_digest = _sha256_hex(_canonical_bytes(judgment))
        expected_key = f"{identity['namespace']}:{_sha256_hex(_canonical_bytes(identity))}"
    except (TypeError, ValueError):
        return False, "envelope_not_canonical"
    if actual_digest != digest:
        return False, "judgment_digest_mismatch"
    if key != expected_key:
        return False, "envelope_key_mismatch"
    return True, "ok"


# ---------------------------------------------------------------------------
# Public key helper
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SnapshotIdentity:
    """Non-secret cache identity read only from frozen public snapshot fields."""

    revision: str
    candidates: tuple[str, ...]
    specs: tuple[tuple[str, str, bool], ...]  # (instance id, effective model, thinking)

    def spec_for(self, instance_id: str) -> tuple[str, bool]:
        for cid, effective_model, thinking in self.specs:
            if cid == instance_id:
                return effective_model, thinking
        raise InvalidSnapshotError("instance_id is not a judge candidate of the snapshot")


def _snapshot_identity(snapshot: Any) -> _SnapshotIdentity:
    if snapshot is None:
        raise InvalidSnapshotError("snapshot is required")
    revision = getattr(snapshot, "revision", None)
    if not isinstance(revision, str) or not revision.strip() or not _utf8_ok(revision):
        raise InvalidSnapshotError("snapshot.revision must be a non-empty UTF-8 string")
    raw_candidates = getattr(snapshot, "judge_candidates", None)
    if isinstance(raw_candidates, (str, bytes)) or not isinstance(raw_candidates, (tuple, list)):
        raise InvalidSnapshotError("snapshot.judge_candidates must be a non-empty sequence of instance ids")
    candidates: list[str] = []
    for item in raw_candidates:
        if not isinstance(item, str) or not item.strip() or not _utf8_ok(item):
            raise InvalidSnapshotError("snapshot.judge_candidates entries must be non-empty UTF-8 strings")
        candidates.append(item)
    if not candidates:
        raise InvalidSnapshotError("snapshot.judge_candidates must not be empty")
    if len(set(candidates)) != len(candidates):
        raise InvalidSnapshotError("snapshot.judge_candidates must not contain duplicates")
    models = getattr(snapshot, "models", None)
    if not isinstance(models, Mapping):
        raise InvalidSnapshotError("snapshot.models must be a mapping")
    thinking_by_id = getattr(snapshot, "thinking_by_id", None)
    if not isinstance(thinking_by_id, Mapping):
        raise InvalidSnapshotError("snapshot.thinking_by_id must be a mapping")
    specs: list[tuple[str, str, bool]] = []
    for cid in candidates:
        selected = models.get(cid)
        if selected is None:
            raise InvalidSnapshotError("snapshot.models is missing a judge candidate")
        selected_id = getattr(selected, "id", cid)
        if selected_id != cid:
            raise InvalidSnapshotError("snapshot model id does not match its mapping key")
        effective_model = getattr(selected, "model", None)
        if not isinstance(effective_model, str) or not effective_model.strip() or not _utf8_ok(effective_model):
            raise InvalidSnapshotError("snapshot model is missing a non-empty UTF-8 effective model name")
        thinking = thinking_by_id.get(cid)
        if not isinstance(thinking, bool):
            raise InvalidSnapshotError("snapshot.thinking_by_id must map every judge candidate to a bool")
        selected_thinking = getattr(selected, "thinking", thinking)
        if not isinstance(selected_thinking, bool) or selected_thinking != thinking:
            raise InvalidSnapshotError("snapshot thinking declaration is inconsistent")
        specs.append((cid, effective_model, thinking))
    return _SnapshotIdentity(revision=revision, candidates=tuple(candidates), specs=tuple(specs))


def _snapshot_public_plain(snapshot: Any) -> dict[str, Any]:
    public_method = getattr(snapshot, "public_dict", None)
    if not callable(public_method):
        raise InvalidSnapshotError("snapshot must expose public_dict()")
    try:
        projected = public_method()
    except Exception:  # noqa: BLE001 - do not chain/leak arbitrary snapshot internals
        raise InvalidSnapshotError("snapshot.public_dict() failed") from None
    if not isinstance(projected, Mapping):
        raise InvalidSnapshotError("snapshot.public_dict() must return a mapping")
    try:
        plain = _to_plain_json(projected)
        json.dumps(plain, allow_nan=False)
    except (ValueError, TypeError):
        raise InvalidSnapshotError("snapshot.public_dict() is not JSON-compatible") from None
    if not isinstance(plain, dict):
        raise InvalidSnapshotError("snapshot.public_dict() must return a mapping")
    return plain


def judgment_cache_key(
    snapshot: Any,
    case_id: str,
    instance_id: str,
    judgment: Mapping[str, Any],
) -> str:
    """Deterministic versioned content-addressed key for one adopted judgment.

    Reads only public snapshot fields (never bindings/credentials/environment).
    The same helper is used by :meth:`CaseDecisionStore.cache_key`; the store
    method uses the versions captured by that store instance while this module
    function uses the current module-level version constants.
    """
    identity = _snapshot_identity(snapshot)
    case_id = _require_case_id(case_id)
    if not isinstance(instance_id, str) or instance_id not in identity.candidates:
        raise InvalidSnapshotError("instance_id is not a judge candidate of the snapshot")
    effective_model, thinking = identity.spec_for(instance_id)
    try:
        plain = _to_plain_json(judgment)
        if not isinstance(plain, dict):
            raise InvalidJudgmentPayload("judgment must be a mapping")
        plain = _sanitize_judgment_mapping(plain)
        key, _ = _build_cache_envelope(
            namespace=JUDGMENT_CACHE_NAMESPACE,
            prompt_version=JUDGMENT_PROMPT_VERSION,
            validity_version=JUDGMENT_VALIDITY_VERSION,
            snapshot_revision=identity.revision,
            case_id=case_id,
            instance_id=instance_id,
            effective_model=effective_model,
            thinking=thinking,
            judgment_plain=plain,
        )
    except (_JsonValueError, _SanitizeError, ValueError, TypeError, OverflowError):
        raise InvalidJudgmentPayload("judgment cannot be represented as a canonical UTF-8 judgment payload") from None
    return key


# ---------------------------------------------------------------------------
# Cache port and durable file cache
# ---------------------------------------------------------------------------


@runtime_checkable
class JudgmentCachePort(Protocol):
    """Durable store for adopted-judgment envelopes keyed by ``adopted-v1:...``."""

    def get(self, key: str) -> Mapping[str, Any] | None:
        ...

    def put(self, key: str, payload: Mapping[str, Any]) -> Any:
        ...


def _parse_cache_record_line(line: str) -> tuple[str, dict[str, Any]] | None:
    try:
        data = _strict_json_loads(line)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(data, dict) or set(data.keys()) != _CACHE_RECORD_FIELDS:
        return None
    version = data["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != CACHE_RECORD_SCHEMA_VERSION:
        return None
    if data["kind"] != CACHE_RECORD_KIND:
        return None
    key = data["key"]
    checksum = data["entry_sha256"]
    if not isinstance(key, str) or not key:
        return None
    if not isinstance(checksum, str) or _SHA256_RE.fullmatch(checksum) is None:
        return None
    raw_entry = data["entry"]
    if not isinstance(raw_entry, dict):
        return None
    try:
        entry = _to_plain_json(raw_entry)
        actual_checksum = _sha256_hex(_canonical_bytes(entry))
    except (ValueError, TypeError):
        return None
    if actual_checksum != checksum:
        return None
    ok, _why = _inspect_cache_envelope(entry)
    if not ok:
        return None
    if entry["key"] != key:
        return None
    return key, entry


class FileJudgmentCache:
    """Append-only durable JSONL cache of adopted-judgment envelopes.

    Each line is one canonical JSON record containing only the envelope
    (judgment payload + non-secret version/identity metadata), its key and a
    SHA-256 checksum.  ``put`` returns only after the complete line has been
    flushed and ``fsync``-ed; it never stores bindings, credentials or
    endpoints and rejects error/SKIPPED/placeholder payloads.

    Same key + same payload is idempotent (no new line, existing durable entry
    untouched).  Same key + any different payload is refused with
    :class:`JudgmentCacheConflictError`; existing valid entries are never
    overwritten.  Malformed/half-written lines are ignored on read (treated as
    missing/corrupt, never as valid).  A torn tail is preserved on disk and a
    later successful ``put`` only inserts a newline separator before its own
    complete record.
    """

    def __init__(self, path: Path | str) -> None:
        if not isinstance(path, (str, Path)) or not str(path).strip():
            raise ValueError("path must be a non-empty filesystem path")
        self.path = Path(path)
        self._lock = threading.RLock()

    # -- reading -------------------------------------------------------
    def _read_valid_entries_locked(self) -> dict[str, dict[str, Any]]:
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        entries: dict[str, dict[str, Any]] = {}
        # Only newline-terminated records count as complete.  A final segment
        # without its terminating newline is a torn tail even if it happens to
        # parse as JSON; it is ignored (never returned as a valid entry).
        segments = data.split(b"\n")[:-1]
        for raw_line in segments:
            if not raw_line.strip():
                continue
            try:
                text = raw_line.decode("utf-8")
            except UnicodeDecodeError:
                continue
            parsed = _parse_cache_record_line(text)
            if parsed is None:
                continue
            key, entry = parsed
            entries[key] = entry
        return entries

    def get(self, key: str) -> Mapping[str, Any] | None:
        if not isinstance(key, str) or not key:
            return None
        with self._lock:
            entry = self._read_valid_entries_locked().get(key)
            if entry is None:
                return None
            return copy.deepcopy(entry)

    # -- writing -------------------------------------------------------
    def _append_line_durable_locked(self, line: bytes) -> None:
        parent = self.path.parent if str(self.path.parent) else Path(".")
        _ensure_directory(parent)
        needs_separator = False
        try:
            with open(self.path, "rb") as reader:
                reader.seek(0, os.SEEK_END)
                size = reader.tell()
                if size > 0:
                    reader.seek(-1, os.SEEK_END)
                    needs_separator = reader.read(1) != b"\n"
        except FileNotFoundError:
            needs_separator = False
        payload = (b"\n" if needs_separator else b"") + line
        with open(self.path, "ab") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        # POSIX: persist the directory entry (new file creation) after file data is durable.
        _fsync_directory(parent)

    def _sync_existing_locked(self) -> None:
        with open(self.path, "ab") as handle:
            os.fsync(handle.fileno())
        parent = self.path.parent if str(self.path.parent) else Path(".")
        _fsync_directory(parent)

    def put(self, key: str, payload: Mapping[str, Any]) -> Any:
        if not isinstance(key, str) or not key:
            raise InvalidJudgmentPayload("cache key must be a non-empty string")
        with self._lock:
            existing = self._read_valid_entries_locked().get(key)
            try:
                incoming_plain = _to_plain_json(payload)
            except _JsonValueError:
                incoming_plain = None
            if existing is not None:
                if incoming_plain is not None and _canonical_bytes(incoming_plain) == _canonical_bytes(existing):
                    # Already durable with identical content: idempotent; re-fsync so a retry
                    # after a previously failed fsync returns only once durability is ensured.
                    self._sync_existing_locked()
                    return None
                raise JudgmentCacheConflictError(
                    "refusing to overwrite an existing durable cache entry for this key"
                )
            if not isinstance(incoming_plain, dict):
                raise InvalidJudgmentPayload("cache payload must be a JSON-compatible mapping")
            ok, why = _inspect_cache_envelope(incoming_plain)
            if not ok:
                raise InvalidJudgmentPayload(f"payload is not a valid adopted-judgment cache entry ({why})")
            if incoming_plain["key"] != key:
                raise InvalidJudgmentPayload("cache entry key does not match the requested key")
            record = {
                "schema_version": CACHE_RECORD_SCHEMA_VERSION,
                "kind": CACHE_RECORD_KIND,
                "key": key,
                "entry": incoming_plain,
                "entry_sha256": _sha256_hex(_canonical_bytes(incoming_plain)),
            }
            line = _canonical_bytes(record) + b"\n"
            self._append_line_durable_locked(line)
            return None


# ---------------------------------------------------------------------------
# Public value objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AttemptHandle:
    """Capability for one attempt; public attributes are read-only.

    ``ledger`` is the brand-new mutable :class:`JudgeLedger` the caller binds
    to its scheduling scope for this attempt.  ``revision`` is the frozen
    ``snapshot.revision``.  Private ownership fields keep the handle bound to
    the issuing store and snapshot identity.
    """

    attempt_id: str
    case_id: str
    revision: str
    ledger: JudgeLedger
    ledger_path: Path
    _store_token: object = field(repr=False, compare=False)
    _identity: _SnapshotIdentity = field(repr=False, compare=False)
    _begun_at: float = field(repr=False, compare=False)


@dataclass(frozen=True)
class RestoredCase:
    """Fully validated frozen decision restored from durable artifacts.

    ``revision`` is the snapshot revision the decision was validated against;
    ``result.decision.revision`` is the scheduler/race revision stored in the
    frozen decision.  ``result.judgments`` are immutable mappings in the
    original ``adopted_order``; no model call or cache write is needed.
    """

    attempt_id: str
    case_id: str
    revision: str
    result: CaseRaceResult
    cache_refs: Mapping[str, str]
    committed_at: float
    #: Optional non-authoritative, non-identity actual attribution channel
    #: (frozen instance id / configured model / real returned model / source / usage).
    #: Never part of cache keys, envelopes or judgment content. Empty for old entries.
    attributions: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def snapshot_revision(self) -> str:
        return self.revision

    @property
    def decision_revision(self) -> str:
        return self.result.decision.revision


def _freeze_readonly(value: Any) -> Any:
    """Recursively freeze attribution metadata into read-only mappings/tuples."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_readonly(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_readonly(item) for item in value)
    return value


@dataclass(frozen=True)
class AttemptInfo:
    """Non-authoritative dispatch/audit state of one attempt archive."""

    attempt_id: str
    case_id: str
    snapshot_revision: str
    state: str
    ledger_path: Path
    reason: str = ""
    begun_at: float | None = None
    updated_at: float | None = None


@dataclass
class _PendingCommit:
    fingerprint: str
    entry: dict[str, Any]
    envelopes: dict[str, dict[str, Any]]
    refs: dict[str, str]
    expected_frozen: dict[str, Any]
    written_keys: set[str] = field(default_factory=set)


# ---------------------------------------------------------------------------
# Atomic JSON persistence helper
# ---------------------------------------------------------------------------


def _is_posix_platform() -> bool:
    return os.name == "posix"


def _open_directory_for_fsync(path_text: str) -> int:
    return os.open(path_text, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))


def _fsync_directory(directory: Path) -> None:
    """POSIX: fsync a directory so a create/rename entry is power-loss durable.

    No-op on Windows (directory handles cannot be fsynced there).  Any POSIX
    fsync error propagates: callers must not claim durability if it fails.
    """
    if not _is_posix_platform():
        return
    path_text = str(directory) if str(directory) else "."
    fd = _open_directory_for_fsync(path_text)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


#: POSIX only: directories created by this process whose directory fsync has not
#: yet been confirmed.  A failed fsync leaves the directories on disk; the next
#: _ensure_directory call (same or fresh store/cache instance in this process)
#: resumes from the failed entry so retries do not skip durability.
_DIR_SYNC_LOCK = threading.RLock()
_PENDING_DIR_FSYNCS: list[Path] = []


def _normalise_dir_path(path: Path) -> Path:
    return Path(os.path.abspath(str(path)))


def _missing_directory_chain(directory: Path) -> list[Path]:
    """Return missing directories from the top-most missing ancestor down to ``directory``."""
    missing: list[Path] = []
    current = directory
    while not current.exists():
        missing.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent
    missing.reverse()
    return missing


def _drain_pending_dir_fsyncs_locked() -> None:
    while _PENDING_DIR_FSYNCS:
        target = _PENDING_DIR_FSYNCS[0]
        _fsync_directory(target)
        _PENDING_DIR_FSYNCS.pop(0)


def _ensure_directory(directory: Path) -> None:
    directory = Path(directory)
    if not _is_posix_platform():
        directory.mkdir(parents=True, exist_ok=True)
        return
    with _DIR_SYNC_LOCK:
        missing = _missing_directory_chain(directory)
        if missing:
            # Create the whole chain, then fsync deepest -> top-most created -> the
            # pre-existing anchor parent.  Fsyncing each parent after its child entry
            # exists makes every newly created ancestor's directory entry durable.
            directory.mkdir(parents=True, exist_ok=True)
            plan = [_normalise_dir_path(item) for item in reversed(missing)]
            anchor = missing[0].parent if str(missing[0].parent) else Path(".")
            plan.append(_normalise_dir_path(anchor))
            for item in plan:
                if item not in _PENDING_DIR_FSYNCS:
                    _PENDING_DIR_FSYNCS.append(item)
        # Also drains a chain whose earlier fsync raised: the dirs now exist, but
        # their entries remain pending until every planned directory fsync succeeds.
        _drain_pending_dir_fsyncs_locked()


def _atomic_write_json(
    path: Path,
    payload: Any,
    *,
    before_replace: Callable[[], None] | None = None,
) -> None:
    """Deterministically serialise and atomically replace ``path``.

    Serialization completes in memory before any file is touched.  A unique
    temp file in the same directory is written, flushed and fsynced, then
    swapped with :func:`os.replace` (bounded retry for transient Windows
    sharing violations); on POSIX the parent directory is fsynced afterwards
    so the rename is durable before returning.  ``before_replace`` is an
    internal commit guard re-checked immediately before the rename.  Any
    failure leaves an existing valid file untouched and removes the temp file.
    """
    target = Path(path)
    text = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=False,
        allow_nan=False,
        separators=(",", ":"),
    ) + "\n"
    data = text.encode("utf-8")
    parent = target.parent if str(target.parent) else Path(".")
    _ensure_directory(parent)
    temp_name: str | None = None
    fd: int | None = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = None
            raise
        fd = None
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if before_replace is not None:
            before_replace()
        attempts = 200 if os.name == "nt" else 1
        for attempt_index in range(attempts):
            try:
                os.replace(temp_name, str(target))
                break
            except PermissionError:
                if attempt_index + 1 >= attempts:
                    raise
                time.sleep(0.002)
        temp_name = None
        # POSIX: the rename/new directory entry must be durable before success is reported.
        _fsync_directory(parent)
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# CaseDecisionStore
# ---------------------------------------------------------------------------


class CaseDecisionStore:
    """Attempt-isolated trial store with a single atomic commit marker.

    ``cache`` is any :class:`JudgmentCachePort`.  ``path`` is the task's
    decision record file (for example ``<task>/judge_decisions.json``);
    attempt ledgers live in the deterministic sibling directory
    ``<decision dir>/judge_attempt_ledgers`` and nothing else is touched.
    ``id_factory`` defaults to UUID4-based ``att-<32 hex>`` identifiers;
    ``clock`` defaults to :func:`time.time`.  Both must return finite values.
    ``judgment_validator`` (if given) can only tighten the default conservative
    placeholder screen.  ``prompt_version`` / ``validity_version`` default to
    the module constants captured at construction time.

    Thread safety: one re-entrant lock serialises ``begin_attempt``,
    ``commit``, ``load``, ``abandon_partial``, ``list_pending_attempts`` and
    ``mark_interrupted_running_unknown`` per store instance.  Only a single
    writer per task directory is promised; concurrent commits from multiple
    processes are outside this issue's scope.
    """

    def __init__(
        self,
        cache: JudgmentCachePort,
        path: Path | str,
        *,
        id_factory: Callable[[], str] | None = None,
        clock: Callable[[], float] | None = None,
        judgment_validator: Callable[[Mapping[str, Any]], Any] | None = None,
        prompt_version: str | None = None,
        validity_version: str | None = None,
    ) -> None:
        if not callable(getattr(cache, "get", None)) or not callable(getattr(cache, "put", None)):
            raise TypeError("cache must implement get(key) and put(key, payload)")
        if not isinstance(path, (str, Path)):
            raise TypeError("path must be a str or pathlib.Path")
        if not str(path).strip():
            raise ValueError("path must be a non-empty filesystem path")
        if id_factory is not None and not callable(id_factory):
            raise TypeError("id_factory must be callable or None")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable or None")
        if judgment_validator is not None and not callable(judgment_validator):
            raise TypeError("judgment_validator must be callable or None")
        self._cache = cache
        self._path = Path(path)
        self._ledger_dir = self._path.parent / ATTEMPT_LEDGER_DIRNAME
        self._injected_id_factory = id_factory is not None
        self._id_factory: Callable[[], str] = (
            id_factory if id_factory is not None else (lambda: ATTEMPT_ID_PREFIX + uuid.uuid4().hex)
        )
        self._clock: Callable[[], float] = clock if clock is not None else time.time
        self._judgment_validator = judgment_validator
        self._namespace = self._require_version(JUDGMENT_CACHE_NAMESPACE, "namespace")
        self._prompt_version = self._require_version(
            JUDGMENT_PROMPT_VERSION if prompt_version is None else prompt_version, "prompt_version"
        )
        self._validity_version = self._require_version(
            JUDGMENT_VALIDITY_VERSION if validity_version is None else validity_version, "validity_version"
        )
        self._lock = threading.RLock()
        self._token = object()
        self._handles: dict[str, AttemptHandle] = {}
        self._states: dict[str, str] = {}
        self._pending: dict[str, _PendingCommit] = {}
        self._frozen_done: dict[str, dict[str, Any]] = {}
        self._committed_fingerprints: dict[str, str] = {}

    # -- read-only properties -----------------------------------------
    @property
    def cache(self) -> JudgmentCachePort:
        return self._cache

    @property
    def path(self) -> Path:
        return self._path

    @property
    def ledger_dir(self) -> Path:
        return self._ledger_dir

    @property
    def namespace(self) -> str:
        return self._namespace

    @property
    def prompt_version(self) -> str:
        return self._prompt_version

    @property
    def validity_version(self) -> str:
        return self._validity_version

    @staticmethod
    def _require_version(value: Any, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string")
        return value

    # -- small utilities ----------------------------------------------
    def _now(self) -> float:
        raw = self._clock()
        number = _finite_float_or_none(raw)
        if number is None:
            raise DecisionStoreError("clock must return a finite number")
        return number

    @staticmethod
    def _safe_reason(reason: Any, *, default: str = "abandoned") -> str:
        raw: Any = reason
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = default
        return redact_text(raw, limit=_SAFE_REASON_LIMIT)

    @staticmethod
    def _same_json(left: Any, right: Any) -> bool:
        try:
            return _canonical_bytes(left) == _canonical_bytes(right)
        except (TypeError, ValueError):
            return False

    def _status_path_locked(self, attempt_id: str) -> Path:
        return self._ledger_dir / f"{attempt_id}{ATTEMPT_STATUS_SUFFIX}"

    def _ledger_archive_path(self, attempt_id: str) -> Path:
        return self._ledger_dir / f"{attempt_id}{ATTEMPT_LEDGER_SUFFIX}"

    # -- cache key helper ---------------------------------------------
    def cache_key(self, case_id: str, snapshot: Any, instance_id: str, judgment: Mapping[str, Any]) -> str:
        """Predict/read deterministic key; judgment text is normalised exactly as at commit."""
        identity = _snapshot_identity(snapshot)
        case_id = _require_case_id(case_id)
        if not isinstance(instance_id, str) or instance_id not in identity.candidates:
            raise InvalidSnapshotError("instance_id is not a judge candidate of the snapshot")
        effective_model, thinking = identity.spec_for(instance_id)
        try:
            plain = _to_plain_json(judgment)
            if not isinstance(plain, dict):
                raise InvalidJudgmentPayload("judgment must be a mapping")
            plain = _sanitize_judgment_mapping(plain)
            key, _ = _build_cache_envelope(
                namespace=self._namespace,
                prompt_version=self._prompt_version,
                validity_version=self._validity_version,
                snapshot_revision=identity.revision,
                case_id=case_id,
                instance_id=instance_id,
                effective_model=effective_model,
                thinking=thinking,
                judgment_plain=plain,
            )
        except (ValueError, TypeError, OverflowError):
            raise InvalidJudgmentPayload("judgment cannot be represented as a canonical UTF-8 judgment payload") from None
        return key

    # ------------------------------------------------------------------
    # begin_attempt
    # ------------------------------------------------------------------
    def _attempt_id_in_use_locked(self, attempt_id: str) -> bool:
        folded = attempt_id.casefold()
        if any(existing.casefold() == folded for existing in self._handles):
            return True
        if any(existing.casefold() == folded for existing in self._known_attempt_ids_locked()):
            return True
        if self._ledger_archive_path(attempt_id).exists() or self._status_path_locked(attempt_id).exists():
            return True
        try:
            record = self._read_record_top_level_locked()
        except DecisionRecordError:
            record = None
        if record is not None:
            for raw in record["decisions"]:
                if not isinstance(raw, dict):
                    continue
                existing = raw.get("attempt_id")
                if isinstance(existing, str) and existing.casefold() == folded:
                    return True
        return False

    def _allocate_attempt_id_locked(self) -> str:
        if self._injected_id_factory:
            raw = self._id_factory()
            if not isinstance(raw, str) or _ATTEMPT_ID_RE.fullmatch(raw) is None:
                raise UnsafeAttemptIdError(
                    "id_factory returned an unsafe attempt_id (expected [A-Za-z0-9][A-Za-z0-9_-]{0,35})"
                )
            if self._attempt_id_in_use_locked(raw):
                raise UnsafeAttemptIdError("id_factory returned an attempt_id that already exists")
            return raw
        for _ in range(16):
            raw = self._id_factory()
            if isinstance(raw, str) and _ATTEMPT_ID_RE.fullmatch(raw) is not None and not self._attempt_id_in_use_locked(raw):
                return raw
        raise UnsafeAttemptIdError("unable to allocate a unique attempt_id")

    def begin_attempt(self, case_id: str, snapshot: Any) -> AttemptHandle:
        """Start a fresh attempt for ``case_id`` under ``snapshot``.

        Allocates a unique safe attempt id, builds a brand-new empty
        :class:`JudgeLedger` whose sanitised task config contains only the
        non-secret ``snapshot.public_dict()`` plus attempt metadata, persists
        that initial ledger archive and its attempt status sidecar, and
        returns an :class:`AttemptHandle`.  Existing archives/decisions are
        never modified.
        """
        case_id = _require_case_id(case_id)
        identity = _snapshot_identity(snapshot)
        public_plain = _snapshot_public_plain(snapshot)
        case_digest = _case_id_digest(case_id)
        revision_digest = _text_digest(identity.revision)
        with self._lock:
            begun_at = self._now()
            attempt_id = self._allocate_attempt_id_locked()
            ledger_path = self._ledger_archive_path(attempt_id)
            task_config = dict(public_plain)
            task_config["judge_attempt"] = {
                "attempt_id": attempt_id,
                "attempt_id_digest": _text_digest(attempt_id),
                "case_id": case_id,
                "case_id_digest": case_digest,
                "snapshot_revision": identity.revision,
                "snapshot_revision_digest": revision_digest,
                "begun_at": begun_at,
            }
            ledger = JudgeLedger.new_run(task_config)
            _ensure_directory(self._ledger_dir)
            ledger.atomic_write(ledger_path)
            # ledger.atomic_write is unchanged; W2 syncs the archive's parent directory itself.
            _fsync_directory(self._ledger_dir)
            status_record = {
                "schema_version": ATTEMPT_STATUS_SCHEMA_VERSION,
                "attempt_id": attempt_id,
                "case_id": case_id,
                "snapshot_revision": identity.revision,
                "state": ATTEMPT_STATE_PENDING,
                "reason": "",
                "begun_at": begun_at,
                "updated_at": begun_at,
            }
            _atomic_write_json(self._status_path_locked(attempt_id), status_record)
            handle = AttemptHandle(
                attempt_id=attempt_id,
                case_id=case_id,
                revision=identity.revision,
                ledger=ledger,
                ledger_path=ledger_path,
                _store_token=self._token,
                _identity=identity,
                _begun_at=begun_at,
            )
            self._handles[attempt_id] = handle
            self._states[attempt_id] = ATTEMPT_STATE_PENDING
            return handle

    # ------------------------------------------------------------------
    # Record / status readers
    # ------------------------------------------------------------------
    def _read_record_top_level_locked(self) -> dict[str, Any] | None:
        try:
            raw_bytes = self._path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise DecisionRecordCorruptError(
                f"decision record cannot be read ({type(exc).__name__})", code="record_unreadable"
            ) from None
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise DecisionRecordCorruptError("decision record is not valid UTF-8", code="record_json_invalid") from None
        try:
            data = _strict_json_loads(text)
        except (ValueError, TypeError, RecursionError):
            raise DecisionRecordCorruptError("decision record is not valid JSON", code="record_json_invalid") from None
        if not isinstance(data, dict):
            raise DecisionRecordSchemaError("decision record root must be a JSON object", code="record_schema_invalid")
        if not set(_RECORD_TOP_FIELDS).issubset(data.keys()):
            raise DecisionRecordSchemaError("decision record is missing required top-level fields", code="record_schema_invalid")
        if set(data.keys()) != _RECORD_TOP_FIELDS:
            raise DecisionRecordSchemaError("decision record has unexpected top-level fields", code="record_schema_invalid")
        version = data["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int):
            raise DecisionRecordSchemaError("decision record schema_version must be integer 1", code="record_schema_invalid")
        if version != DECISION_SCHEMA_VERSION:
            raise DecisionRecordSchemaError("unsupported decision record schema_version", code="unsupported_schema_version")
        if not isinstance(data["decisions"], list):
            raise DecisionRecordSchemaError("decision record decisions must be a list", code="record_schema_invalid")
        if any(not isinstance(entry, dict) for entry in data["decisions"]):
            raise DecisionRecordSchemaError(
                "decision record contains a non-object entry", code="record_entry_invalid"
            )
        return data

    def _read_status_locked(self, attempt_id: str) -> dict[str, Any] | None:
        path = self._status_path_locked(attempt_id)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError):
            return None
        try:
            data = _strict_json_loads(text)
        except (ValueError, TypeError, RecursionError):
            return None
        if not isinstance(data, dict) or set(data.keys()) != _STATUS_FIELDS:
            return None
        version = data["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int) or version != ATTEMPT_STATUS_SCHEMA_VERSION:
            return None
        if data["attempt_id"] != attempt_id:
            return None
        for field in ("case_id", "snapshot_revision"):
            if not isinstance(data[field], str) or not data[field].strip():
                return None
        if data["state"] not in _STATUS_STATES:
            return None
        reason = data["reason"]
        if not isinstance(reason, str) or len(reason) > _SAFE_REASON_LIMIT + 8:
            return None
        begun_at = _finite_float_or_none(data["begun_at"])
        updated_at = _finite_float_or_none(data["updated_at"])
        if begun_at is None or updated_at is None:
            return None
        return {
            "schema_version": ATTEMPT_STATUS_SCHEMA_VERSION,
            "attempt_id": attempt_id,
            "case_id": data["case_id"],
            "snapshot_revision": data["snapshot_revision"],
            "state": data["state"],
            "reason": reason,
            "begun_at": begun_at,
            "updated_at": updated_at,
        }

    def _archive_meta_locked(self, attempt_id: Any) -> dict[str, Any] | None:
        """Fallback metadata from an archived ledger's sanitised task_config."""
        if not isinstance(attempt_id, str) or _ATTEMPT_ID_RE.fullmatch(attempt_id) is None:
            return None
        path = self._ledger_archive_path(attempt_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            return None
        if not isinstance(data, dict):
            return None
        task_config = data.get("task_config")
        if not isinstance(task_config, dict):
            return None
        meta = task_config.get("judge_attempt")
        if not isinstance(meta, dict):
            return None
        # Raw metadata can be normalised/redacted by the ledger sanitizer (spaces,
        # long tokens, URLs, sk-... ids...).  Self-describing digests of the RAW
        # inputs are preserved verbatim by that sanitizer and are authoritative;
        # raw fields are only a fallback for old archives written before digests.
        attempt_digest = _valid_text_digest(meta.get("attempt_id_digest"))
        if attempt_digest is not None:
            if attempt_digest != _text_digest(attempt_id):
                return None
        elif meta.get("attempt_id") != attempt_id:
            return None
        case_id = meta.get("case_id")
        revision = meta.get("snapshot_revision")
        digest = _valid_text_digest(meta.get("case_id_digest"))
        revision_digest = _valid_text_digest(meta.get("snapshot_revision_digest"))
        if not ((isinstance(case_id, str) and case_id) or digest is not None):
            return None
        if not ((isinstance(revision, str) and revision) or revision_digest is not None):
            return None
        return {
            "case_id": case_id if isinstance(case_id, str) else "",
            "case_id_digest": digest,
            "attempt_id_digest": attempt_digest,
            "snapshot_revision": revision if isinstance(revision, str) else "",
            "snapshot_revision_digest": revision_digest,
            "begun_at": _finite_float_or_none(meta.get("begun_at")),
        }

    @staticmethod
    def _archive_matches_case(archive: Mapping[str, Any] | None, case_id: str) -> bool:
        if archive is None:
            return False
        digest = archive.get("case_id_digest")
        if isinstance(digest, str):
            return digest == _case_id_digest(case_id)
        return archive.get("case_id") == case_id

    def _attempt_meta_locked(self, attempt_id: str) -> dict[str, Any] | None:
        status = self._read_status_locked(attempt_id)
        if status is not None:
            return {
                "case_id": status["case_id"],
                "snapshot_revision": status["snapshot_revision"],
                "begun_at": status["begun_at"],
                "state": status["state"],
                "reason": status["reason"],
                "updated_at": status["updated_at"],
            }
        archive = self._archive_meta_locked(attempt_id)
        handle = self._handles.get(attempt_id)
        if archive is None and handle is None:
            return None
        return {
            "case_id": archive["case_id"] if archive is not None else handle.case_id,
            "snapshot_revision": archive["snapshot_revision"] if archive is not None else handle.revision,
            "begun_at": archive["begun_at"] if archive is not None else handle._begun_at,
            "state": ATTEMPT_STATE_PENDING,
            "reason": "",
            "updated_at": None,
        }

    def _known_attempt_ids_locked(self) -> set[str]:
        ids: set[str] = set(self._handles.keys())
        try:
            children = list(self._ledger_dir.iterdir())
        except (FileNotFoundError, NotADirectoryError):
            children = []
        except OSError:
            children = []
        for child in children:
            try:
                if not child.is_file():
                    continue
            except OSError:
                continue
            name = child.name
            if name.endswith(ATTEMPT_STATUS_SUFFIX):
                aid = name[: -len(ATTEMPT_STATUS_SUFFIX)]
            elif name.endswith(ATTEMPT_LEDGER_SUFFIX):
                aid = name[: -len(ATTEMPT_LEDGER_SUFFIX)]
            else:
                continue
            if _ATTEMPT_ID_RE.fullmatch(aid):
                ids.add(aid)
        return ids

    def _committed_attempt_ids_locked(self) -> set[str]:
        ids = {aid for aid, state in self._states.items() if state == ATTEMPT_STATE_COMMITTED}
        try:
            record = self._read_record_top_level_locked()
        except DecisionRecordError:
            record = None
        if record is not None:
            for raw in record["decisions"]:
                if isinstance(raw, dict):
                    aid = raw.get("attempt_id")
                    if isinstance(aid, str) and _ATTEMPT_ID_RE.fullmatch(aid):
                        ids.add(aid)
        return ids

    def _is_committed_on_disk_locked(self, attempt_id: str) -> bool:
        try:
            record = self._read_record_top_level_locked()
        except DecisionRecordError:
            return False
        if record is None:
            return False
        return any(isinstance(raw, dict) and raw.get("attempt_id") == attempt_id for raw in record["decisions"])

    # ------------------------------------------------------------------
    # commit
    # ------------------------------------------------------------------
    def _require_owned_handle_locked(self, attempt: Any) -> None:
        if not isinstance(attempt, AttemptHandle):
            raise InvalidDecisionError("expected an AttemptHandle issued by this store")
        if getattr(attempt, "_store_token", None) is not self._token:
            raise ForeignAttemptError("attempt handle belongs to a different decision store")
        registered = self._handles.get(attempt.attempt_id)
        if registered is not attempt:
            raise ForeignAttemptError("attempt handle was not issued by this store")

    def _result_fingerprint(
        self, result: CaseRaceResult, attributions_plain: dict[str, dict[str, Any]]
    ) -> tuple[str, dict[str, dict[str, Any]], dict[str, dict[str, str]]]:
        decision = result.decision
        judgments_plain: dict[str, dict[str, Any]] = {}
        for index, provider in enumerate(decision.adopted_order):
            try:
                plain = _to_plain_json(result.judgments[provider])
            except (KeyError, TypeError, _JsonValueError):
                raise InvalidDecisionError(f"adopted judgment at position {index} is not JSON-compatible") from None
            if not isinstance(plain, dict):
                raise InvalidDecisionError(f"adopted judgment at position {index} must be a mapping")
            try:
                # Authoritative canonical form: shared-redactor sanitisation happens
                # BEFORE fingerprint/key/envelope derivation.
                plain = _sanitize_judgment_mapping(plain)
            except _SanitizeError:
                raise InvalidDecisionError(f"adopted judgment at position {index} cannot be safely canonicalised") from None
            judgments_plain[provider] = plain
        failures_plain: dict[str, dict[str, str]] = {}
        for provider, failure in result.failures.items():
            if not isinstance(provider, str) or not isinstance(failure, Failure):
                raise InvalidDecisionError("failures must map candidate names to Failure values")
            failures_plain[provider] = failure.to_dict()
        try:
            body = {
                "decision": decision.to_dict(),
                "judgments": judgments_plain,
                "failures": failures_plain,
                "attributions": attributions_plain,
            }
            fingerprint = _sha256_hex(_canonical_bytes(body))
        except (_JsonValueError, TypeError, ValueError, OverflowError, RecursionError):
            raise InvalidDecisionError("case result is not canonical JSON") from None
        return fingerprint, judgments_plain, failures_plain

    def _prepare_commit_locked(
        self,
        attempt: AttemptHandle,
        result: CaseRaceResult,
        fingerprint: str,
        judgments_plain: dict[str, dict[str, Any]],
        failures_plain: dict[str, dict[str, str]],
        attributions_plain: dict[str, dict[str, Any]],
    ) -> _PendingCommit:
        decision = result.decision
        identity = attempt._identity
        if decision.case_id != attempt.case_id:
            raise InvalidDecisionError("result case_id does not match the attempt")
        if tuple(decision.candidates) != identity.candidates:
            raise InvalidDecisionError("result candidates do not match the frozen snapshot judge candidates")
        for index, provider in enumerate(decision.adopted_order):
            plain = judgments_plain[provider]
            if not default_judgment_validator(plain):
                raise InvalidDecisionError(
                    f"adopted judgment at position {index} is not a substantive success "
                    "(empty/error/SKIPPED/placeholder payloads are rejected)"
                )
            if self._judgment_validator is not None:
                self._ensure_not_aborted_locked(attempt.attempt_id)
                try:
                    accepted = bool(self._judgment_validator(copy.deepcopy(plain)))
                except Exception:  # noqa: BLE001 - validator failures are safe rejections unless reentrant abandon won
                    self._ensure_not_aborted_locked(attempt.attempt_id)
                    accepted = False
                self._ensure_not_aborted_locked(attempt.attempt_id)
                if not accepted:
                    raise InvalidDecisionError(
                        f"adopted judgment at position {index} was rejected by the configured judgment validator"
                    )
        refs: dict[str, str] = {}
        envelopes: dict[str, dict[str, Any]] = {}
        for index, provider in enumerate(decision.adopted_order):
            effective_model, thinking = identity.spec_for(provider)
            try:
                key, envelope = _build_cache_envelope(
                    namespace=self._namespace,
                    prompt_version=self._prompt_version,
                    validity_version=self._validity_version,
                    snapshot_revision=identity.revision,
                    case_id=attempt.case_id,
                    instance_id=provider,
                    effective_model=effective_model,
                    thinking=thinking,
                    judgment_plain=judgments_plain[provider],
                )
            except (ValueError, TypeError, OverflowError, RecursionError):
                raise InvalidDecisionError(
                    f"adopted judgment at position {index} cannot be represented as a canonical cache entry"
                ) from None
            refs[provider] = key
            envelopes[provider] = envelope
        if len(set(refs.values())) != len(refs):
            raise InvalidDecisionError("adopted judgments produced duplicate cache keys")
        committed_at = self._now()
        entry: dict[str, Any] = {
            "schema_version": DECISION_SCHEMA_VERSION,
            "case_id": decision.case_id,
            "attempt_id": attempt.attempt_id,
            "snapshot_revision": identity.revision,
            "cache_namespace": self._namespace,
            "prompt_version": self._prompt_version,
            "validity_version": self._validity_version,
            "candidates": list(decision.candidates),
            "target": decision.target,
            "adopted_order": list(decision.adopted_order),
            "judge_order": list(decision.judge_order),
            "decision": decision.decision.value,
            "decided_at": decision.decided_at,
            "revision": decision.revision,
            "cache_refs": dict(refs),
            "judgments": {provider: judgments_plain[provider] for provider in decision.adopted_order},
            "failures": dict(failures_plain),
            "attributions": copy.deepcopy(attributions_plain),
            "committed_at": committed_at,
        }
        expected_frozen = {
            "case_id": decision.case_id,
            "candidates": list(decision.candidates),
            "target": decision.target,
            "adopted_order": list(decision.adopted_order),
            "judge_order": list(decision.judge_order),
            "decision": decision.decision.value,
            "decided_at": decision.decided_at,
            "revision": decision.revision,
            "cache_refs": dict(refs),
            "frozen": True,
        }
        return _PendingCommit(
            fingerprint=fingerprint,
            entry=entry,
            envelopes=envelopes,
            refs=refs,
            expected_frozen=expected_frozen,
        )

    def _append_decision_marker_locked(
        self,
        attempt: AttemptHandle,
        bound: _PendingCommit,
        *,
        before_replace: Callable[[], None] | None = None,
    ) -> None:
        record = self._read_record_top_level_locked()
        decisions: list[Any] = [] if record is None else record["decisions"]
        for raw in decisions:
            if isinstance(raw, dict) and raw.get("attempt_id") == attempt.attempt_id:
                if self._same_json(raw, bound.entry):
                    return
                raise AttemptAlreadyCommittedError(
                    "this attempt already has a different committed decision; it cannot be rewritten"
                )
        new_record = {
            "schema_version": DECISION_SCHEMA_VERSION,
            "decisions": list(decisions) + [copy.deepcopy(bound.entry)],
        }
        _atomic_write_json(self._path, new_record, before_replace=before_replace)

    def _ensure_not_aborted_locked(self, attempt_id: str) -> None:
        """Re-check reentrant abandonment / authoritative disk status after callbacks.

        ``abandon_partial`` / ``mark_interrupted_running_unknown`` may be invoked
        reentrantly from an injected validator, cache callback or clock through
        the store's RLock.  Once such an attempt-level state has won, the
        commit performs no further cache/freeze/archive/marker write and raises
        :class:`AttemptAbandonedError` instead of overwriting ``abandoned``.

        The decision marker is the sole commit authority: a matching committed
        entry on disk (or memory state ``committed``) always wins over the
        non-authoritative status sidecar.  Thus a sidecar-only edit to
        ``abandoned``/``interrupted_unknown`` cannot block fresh-store restore
        of an already committed case.  Disk final states gate only attempts
        that are still pending/committing (late cancellation of unfinished work).
        """
        memory_state = self._states.get(attempt_id)
        if memory_state == ATTEMPT_STATE_COMMITTED or self._is_committed_on_disk_locked(attempt_id):
            return
        disk_status = self._read_status_locked(attempt_id)
        final_state: str | None = None
        if disk_status is not None and disk_status["state"] in _ATTEMPT_FINAL_STATES:
            final_state = disk_status["state"]
        elif memory_state in _ATTEMPT_FINAL_STATES:
            final_state = memory_state
        if final_state is not None:
            if memory_state is not None and memory_state != ATTEMPT_STATE_COMMITTED:
                self._states[attempt_id] = final_state
            raise AttemptAbandonedError(
                f"attempt {attempt_id} is marked {final_state}; no further commit writes are performed"
            )

    def commit(
        self,
        attempt: AttemptHandle,
        result: CaseRaceResult,
        *,
        attributions: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        """Durably commit ``result`` (and optional non-identity attributions) for ``attempt``.

        Cache puts (adopted only, in ``result.adopted_order``) -> ledger
        freeze -> frozen ledger archive (+ archive dir fsync on POSIX) ->
        atomic decision marker append (+ marker dir fsync on POSIX).
        Controlled exceptions propagate without ever claiming success.  Model
        controlled judgment strings are recursively sanitised with the shared
        redactor before fingerprint/key/envelope derivation; only sanitised
        payloads are written or restorable.

        ``attributions`` is an optional non-authoritative channel keyed by
        adopted provider (allowed fields: frozen_instance_id, configured_model,
        returned_model, model_source, usage).  It is stored in a separate
        optional decision-entry field and never enters cache keys, envelopes or
        judgment content.  The idempotency fingerprint includes normalised
        attributions: retrying a committed/partially-committing attempt with
        different or missing attributions is rejected, never silently merged.

        Idempotency boundary: once this attempt is committed, retrying
        ``commit(attempt, same_result, attributions=same)`` is a no-op returning
        ``None`` (no cache put, no second freeze, no archive or marker rewrite).
        Retrying with a different result/order/attributions raises
        :class:`AttemptAlreadyCommittedError` and changes nothing.  If an
        earlier call failed before the marker, the same handle may resume only
        with the identical result and attributions; otherwise
        :class:`CommitConflictError` and a new attempt must be started.
        """
        with self._lock:
            self._require_owned_handle_locked(attempt)
            if not isinstance(result, CaseRaceResult):
                raise InvalidDecisionError("commit requires a CaseRaceResult")
            attempt_id = attempt.attempt_id
            state = self._states.get(attempt_id, ATTEMPT_STATE_PENDING)
            if state in _ATTEMPT_FINAL_STATES:
                raise AttemptAbandonedError(f"attempt {attempt_id} is marked {state} and cannot be committed")
            if state != ATTEMPT_STATE_COMMITTED:
                disk_status = self._read_status_locked(attempt_id)
                if disk_status is not None and disk_status["state"] in _ATTEMPT_FINAL_STATES:
                    self._states[attempt_id] = disk_status["state"]
                    raise AttemptAbandonedError(
                        f"attempt {attempt_id} is marked {disk_status['state']} and cannot be committed"
                    )
            try:
                attributions_plain = _normalize_attributions(attributions, result.decision, attempt._identity)
                fingerprint, judgments_plain, failures_plain = self._result_fingerprint(result, attributions_plain)
            except InvalidDecisionError:
                if state == ATTEMPT_STATE_COMMITTED:
                    raise AttemptAlreadyCommittedError(
                        "this attempt is already committed with an immutable result and attributions"
                    ) from None
                raise
            if state == ATTEMPT_STATE_COMMITTED:
                if fingerprint == self._committed_fingerprints.get(attempt_id):
                    return None
                raise AttemptAlreadyCommittedError("this attempt is already committed with a different result")

            # Preflight the marker file: an unreadable/unsupported record must fail
            # before any cache/freeze/archive side effect (never clobber evidence).
            record = self._read_record_top_level_locked()
            raw_existing: dict[str, Any] | None = None
            if record is not None:
                for raw in record["decisions"]:
                    if isinstance(raw, dict) and raw.get("attempt_id") == attempt_id:
                        raw_existing = raw
                        break
            pending = self._pending.get(attempt_id)
            if raw_existing is not None:
                # A marker exists for this attempt (e.g. an earlier replace took
                # effect but raised afterwards).  Only the exact same result AND
                # attributions fingerprint (matching the pending entry) may be
                # reported as an idempotent success.  A different result/order/
                # metadata must never be reported committed.
                if (
                    pending is not None
                    and fingerprint == pending.fingerprint
                    and self._same_json(raw_existing, pending.entry)
                ):
                    _fsync_directory(self._ledger_dir)
                    _fsync_directory(self._path.parent if str(self._path.parent) else Path("."))
                    self._states[attempt_id] = ATTEMPT_STATE_COMMITTED
                    self._committed_fingerprints[attempt_id] = pending.fingerprint
                    return None
                raise AttemptAlreadyCommittedError(
                    "this attempt already has a committed decision marker with a different result or attributions"
                )
            if pending is not None:
                if fingerprint != pending.fingerprint:
                    raise CommitConflictError(
                        "this attempt already started committing a different result/attributions; start a new attempt"
                    )
                bound = pending
            else:
                bound = self._prepare_commit_locked(
                    attempt, result, fingerprint, judgments_plain, failures_plain, attributions_plain
                )
                # A reentrant injected validator/clock may have abandoned or
                # interrupted this attempt: abandon wins before any state is overwritten.
                self._ensure_not_aborted_locked(attempt_id)
            # Pre-freeze check: the ledger may not already hold this case unless this
            # very commit attempt froze exactly the same authority moments ago.
            self._ensure_not_aborted_locked(attempt_id)
            snapshot_cases = attempt.ledger.snapshot().get("cases", {})
            existing_case = snapshot_cases.get(attempt.case_id) if isinstance(snapshot_cases, Mapping) else None
            if existing_case is not None:
                earlier = self._frozen_done.get(attempt_id)
                if not (earlier is not None and existing_case == earlier and existing_case == bound.expected_frozen):
                    raise LedgerAlreadyFrozenError(
                        "the attempt ledger already contains a frozen decision for this case; refusing a duplicate freeze"
                    )
                already_frozen = True
            else:
                self._frozen_done.pop(attempt_id, None)
                already_frozen = False
            self._ensure_not_aborted_locked(attempt_id)
            if pending is None:
                self._pending[attempt_id] = bound
                self._states[attempt_id] = "committing"

            # Step 1: durable cache puts for adopted successes, in adopted order.
            for provider in bound.entry["adopted_order"]:
                key = bound.refs[provider]
                if key in bound.written_keys:
                    continue
                self._ensure_not_aborted_locked(attempt_id)
                try:
                    self._cache.put(key, copy.deepcopy(bound.envelopes[provider]))
                except BaseException:
                    self._ensure_not_aborted_locked(attempt_id)
                    raise
                self._ensure_not_aborted_locked(attempt_id)
                bound.written_keys.add(key)

            # Step 2: freeze authority in this attempt's brand-new ledger.
            if not already_frozen:
                self._ensure_not_aborted_locked(attempt_id)
                try:
                    attempt.ledger.freeze_case(result, cache_refs=dict(bound.refs))
                except BaseException:
                    self._ensure_not_aborted_locked(attempt_id)
                    raise
                self._ensure_not_aborted_locked(attempt_id)
                self._frozen_done[attempt_id] = copy.deepcopy(bound.expected_frozen)

            # Step 3: persist the frozen ledger archive of this attempt, then make
            # its directory entry durable on POSIX (ledger.atomic_write itself is unchanged).
            self._ensure_not_aborted_locked(attempt_id)
            _ensure_directory(self._ledger_dir)
            self._ensure_not_aborted_locked(attempt_id)
            try:
                attempt.ledger.atomic_write(attempt.ledger_path)
            except BaseException:
                self._ensure_not_aborted_locked(attempt_id)
                raise
            self._ensure_not_aborted_locked(attempt_id)
            _fsync_directory(self._ledger_dir)
            self._ensure_not_aborted_locked(attempt_id)

            # Step 4: atomically append the decision entry -- the sole commit marker.
            # The pre-replace guard closes the fsync->replace window for reentrant abandon.
            self._append_decision_marker_locked(
                attempt,
                bound,
                before_replace=lambda: self._ensure_not_aborted_locked(attempt_id),
            )
            self._states[attempt_id] = ATTEMPT_STATE_COMMITTED
            self._committed_fingerprints[attempt_id] = bound.fingerprint
            return None

    # ------------------------------------------------------------------
    # load / restore
    # ------------------------------------------------------------------
    def _validate_entry_locked(
        self, entry: dict[str, Any], case_id: str, identity: _SnapshotIdentity
    ) -> RestoredCase:
        if not isinstance(entry, dict):
            raise _RestoreProblem("entry_schema_invalid", "decision entry is not a JSON object")
        missing = [name for name in _ENTRY_FIELDS if name not in entry]
        if missing:
            raise _RestoreProblem("entry_schema_invalid", "decision entry is missing required field(s): " + ", ".join(missing))
        if not set(entry.keys()).issubset(_ENTRY_FIELD_SET):
            raise _RestoreProblem("entry_schema_invalid", "decision entry has unexpected field(s)")
        version = entry["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int) or version != DECISION_SCHEMA_VERSION:
            raise _RestoreProblem("entry_schema_invalid", "decision entry schema_version must be integer 1")

        attempt_id = entry["attempt_id"]
        if not isinstance(attempt_id, str) or _ATTEMPT_ID_RE.fullmatch(attempt_id) is None:
            raise _RestoreProblem("unsafe_attempt_id", "decision entry attempt_id is not a safe attempt identifier")
        stored_case_id = entry["case_id"]
        if not isinstance(stored_case_id, str) or stored_case_id != case_id:
            raise _RestoreProblem("case_id_mismatch", "decision entry case_id does not match the requested case")

        stored_revision = entry["snapshot_revision"]
        if not isinstance(stored_revision, str) or not stored_revision.strip():
            raise _RestoreProblem("entry_schema_invalid", "decision entry snapshot_revision must be a non-empty string")
        if stored_revision != identity.revision:
            raise _RestoreProblem(
                "snapshot_revision_mismatch",
                "decision was committed for a different snapshot revision; it cannot be restored under this snapshot",
            )
        if entry["cache_namespace"] != self._namespace:
            raise _RestoreProblem("cache_version_mismatch", "decision entry cache namespace differs from the current judgment namespace")
        if entry["prompt_version"] != self._prompt_version:
            raise _RestoreProblem("cache_version_mismatch", "decision entry prompt version differs from the current judgment prompt version")
        if entry["validity_version"] != self._validity_version:
            raise _RestoreProblem("cache_version_mismatch", "decision entry validity version differs from the current validity version")

        candidates = entry["candidates"]
        if not isinstance(candidates, list) or any(not isinstance(item, str) for item in candidates):
            raise _RestoreProblem("entry_schema_invalid", "decision entry candidates must be a list of strings")
        if tuple(candidates) != identity.candidates:
            raise _RestoreProblem("candidates_mismatch", "decision entry candidate set/order does not match the frozen snapshot judge candidates")
        target = entry["target"]
        if isinstance(target, bool) or not isinstance(target, int):
            raise _RestoreProblem("decision_invalid", "decision entry target must be an integer")
        adopted_order = entry["adopted_order"]
        judge_order = entry["judge_order"]
        for name, value in (("adopted_order", adopted_order), ("judge_order", judge_order)):
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise _RestoreProblem("entry_schema_invalid", f"decision entry {name} must be a list of strings")
        raw_reason = entry["decision"]
        if not isinstance(raw_reason, str):
            raise _RestoreProblem("decision_invalid", "decision entry decision reason must be a string")
        raw_decided_at = entry["decided_at"]
        if _finite_float_or_none(raw_decided_at) is None:
            raise _RestoreProblem("decision_invalid", "decision entry decided_at must be a finite number")
        raw_revision = entry["revision"]
        if not isinstance(raw_revision, str) or not raw_revision.strip():
            raise _RestoreProblem("decision_invalid", "decision entry revision must be a non-empty string")
        try:
            decision = CaseDecision(
                case_id=stored_case_id,
                candidates=tuple(candidates),
                target=target,
                adopted_order=tuple(adopted_order),
                judge_order=tuple(judge_order),
                decision=DecisionReason(raw_reason),
                decided_at=raw_decided_at,
                revision=raw_revision,
            )
        except (ValueError, TypeError):
            raise _RestoreProblem("decision_invalid", "decision entry cannot be reconstructed as a valid frozen CaseDecision") from None

        judgments = entry["judgments"]
        if not isinstance(judgments, dict):
            raise _RestoreProblem("entry_schema_invalid", "decision entry judgments must be a JSON object keyed by adopted candidate")
        if list(judgments.keys()) != list(decision.adopted_order):
            raise _RestoreProblem("judgments_mismatch", "decision entry judgments must contain exactly one entry per adopted candidate in adopted order")
        plain_judgments: dict[str, dict[str, Any]] = {}
        for index, provider in enumerate(decision.adopted_order):
            raw_judgment = judgments[provider]
            if not isinstance(raw_judgment, dict):
                raise _RestoreProblem("judgment_invalid", f"adopted judgment at position {index} is not a mapping")
            try:
                plain = _to_plain_json(raw_judgment)
            except _JsonValueError:
                raise _RestoreProblem("judgment_invalid", f"adopted judgment at position {index} is not JSON-compatible") from None
            if not isinstance(plain, dict):
                raise _RestoreProblem("judgment_invalid", f"adopted judgment at position {index} is empty or an error/SKIPPED/placeholder payload")
            try:
                sanitised = _sanitize_judgment_mapping(plain)
            except _SanitizeError:
                raise _RestoreProblem("judgment_invalid", f"adopted judgment at position {index} cannot be canonically sanitised") from None
            if not self._same_json(sanitised, plain):
                raise _RestoreProblem(
                    "judgment_not_sanitized",
                    f"adopted judgment at position {index} contains unsanitised credential/endpoint-like text or non-canonical text",
                )
            plain = sanitised
            if not default_judgment_validator(plain):
                raise _RestoreProblem("judgment_invalid", f"adopted judgment at position {index} is empty or an error/SKIPPED/placeholder payload")
            if self._judgment_validator is not None:
                self._ensure_not_aborted_locked(attempt_id)
                try:
                    accepted = bool(self._judgment_validator(copy.deepcopy(plain)))
                except Exception:  # noqa: BLE001
                    self._ensure_not_aborted_locked(attempt_id)
                    accepted = False
                self._ensure_not_aborted_locked(attempt_id)
                if not accepted:
                    raise _RestoreProblem("judgment_rejected", f"adopted judgment at position {index} was rejected by the configured validator")
            plain_judgments[provider] = plain

        raw_failures = entry["failures"]
        if not isinstance(raw_failures, dict):
            raise _RestoreProblem("failures_invalid", "decision entry failures must be a JSON object")
        rebuilt_failures: dict[str, Failure] = {}
        for provider, raw_failure in raw_failures.items():
            if not isinstance(provider, str) or provider not in decision.candidates:
                raise _RestoreProblem("failures_invalid", "decision entry failures contains a non-candidate provider")
            if not isinstance(raw_failure, dict) or set(raw_failure.keys()) != {"category", "error_type", "message"}:
                raise _RestoreProblem("failures_invalid", "decision entry failure record has invalid fields")
            if any(not isinstance(raw_failure[name], str) for name in ("category", "error_type", "message")):
                raise _RestoreProblem("failures_invalid", "decision entry failure fields must be strings")
            try:
                rebuilt = Failure(
                    category=raw_failure["category"],
                    error_type=raw_failure["error_type"],
                    message=raw_failure["message"],
                )
            except (ValueError, TypeError):
                raise _RestoreProblem("failures_invalid", "decision entry failure record is invalid") from None
            if rebuilt.to_dict() != raw_failure:
                raise _RestoreProblem("failures_invalid", "decision entry failure record is not a canonical sanitised failure")
            rebuilt_failures[provider] = rebuilt

        # Optional additive actual-attribution channel.  Missing field = old entry -> {}.
        raw_attributions = entry.get("attributions", {})
        if not isinstance(raw_attributions, Mapping):
            raise _RestoreProblem("attributions_invalid", "decision entry attributions must be a JSON object")
        try:
            attributions_plain = _normalize_attributions(raw_attributions, decision, identity)
        except InvalidAttributionError:
            raise _RestoreProblem("attributions_invalid", "decision entry attributions are invalid or not in canonical sanitised form") from None
        if not self._same_json(attributions_plain, raw_attributions):
            raise _RestoreProblem("attributions_invalid", "decision entry attributions are not in canonical sanitised form")

        raw_refs = entry["cache_refs"]
        if not isinstance(raw_refs, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in raw_refs.items()):
            raise _RestoreProblem("cache_refs_mismatch", "decision entry cache_refs must map candidate names to key strings")
        if len(raw_refs) != len(decision.adopted_order) or set(raw_refs.keys()) != set(decision.adopted_order):
            raise _RestoreProblem("cache_refs_mismatch", "decision entry cache_refs must contain exactly the adopted candidates")
        expected_refs: dict[str, str] = {}
        expected_envelopes: dict[str, dict[str, Any]] = {}
        for index, provider in enumerate(decision.adopted_order):
            effective_model, thinking = identity.spec_for(provider)
            try:
                key, envelope = _build_cache_envelope(
                    namespace=self._namespace,
                    prompt_version=self._prompt_version,
                    validity_version=self._validity_version,
                    snapshot_revision=identity.revision,
                    case_id=case_id,
                    instance_id=provider,
                    effective_model=effective_model,
                    thinking=thinking,
                    judgment_plain=plain_judgments[provider],
                )
            except (ValueError, TypeError, OverflowError, RecursionError):
                raise _RestoreProblem(
                    "judgment_invalid",
                    f"adopted judgment at position {index} cannot be represented as a canonical cache entry",
                ) from None
            expected_refs[provider] = key
            expected_envelopes[provider] = envelope
            if raw_refs[provider] != key:
                raise _RestoreProblem(
                    "cache_key_mismatch",
                    f"recorded cache reference for adopted judgment at position {index} does not match its deterministic identity/version key",
                )

        try:
            result = CaseRaceResult(
                decision=decision,
                judgments={provider: plain_judgments[provider] for provider in decision.adopted_order},
                failures=rebuilt_failures,
            )
        except (ValueError, TypeError):
            raise _RestoreProblem("result_invalid", "frozen CaseRaceResult could not be reconstructed") from None
        try:
            stored_view = {
                "decision": decision.to_dict(),
                "judgments": {provider: plain_judgments[provider] for provider in decision.adopted_order},
                "failures": {provider: rebuilt_failures[provider].to_dict() for provider in rebuilt_failures},
            }
            if _canonical_bytes(result.to_dict()) != _canonical_bytes(stored_view):
                raise _RestoreProblem("result_invalid", "reconstructed frozen result differs from the stored decision entry")
        except (_JsonValueError, TypeError, ValueError):
            raise _RestoreProblem("result_invalid", "frozen result is not canonical JSON") from None

        raw_committed_at = entry["committed_at"]
        committed_at = _finite_float_or_none(raw_committed_at)
        if committed_at is None:
            raise _RestoreProblem("committed_at_invalid", "decision entry committed_at must be a finite number")

        # Every adopted judgment must be present, valid, identity-matching and
        # content-equal in the cache; any problem rejects the whole case.
        verified_refs: dict[str, str] = {}
        for index, provider in enumerate(decision.adopted_order):
            key = expected_refs[provider]
            try:
                cached = self._cache.get(key)
            except Exception as exc:  # noqa: BLE001 - convert to a safe restore failure
                self._ensure_not_aborted_locked(attempt_id)
                raise _RestoreProblem(
                    "cache_read_error",
                    f"judgment cache lookup raised {type(exc).__name__} for adopted judgment at position {index}",
                ) from None
            self._ensure_not_aborted_locked(attempt_id)
            if cached is None:
                raise _RestoreProblem(
                    "cache_entry_missing",
                    f"judgment cache entry is missing or unreadable for adopted judgment at position {index}",
                )
            try:
                cached_plain = _to_plain_json(cached)
            except _JsonValueError:
                raise _RestoreProblem("cache_entry_invalid", f"judgment cache entry at position {index} is not a valid mapping") from None
            if not isinstance(cached_plain, dict):
                raise _RestoreProblem("cache_entry_invalid", f"judgment cache entry at position {index} is not a valid mapping")
            ok, why = _inspect_cache_envelope(cached_plain)
            if not ok:
                raise _RestoreProblem("cache_entry_invalid", f"judgment cache entry failed validation at position {index} ({why})")
            expected = expected_envelopes[provider]
            if cached_plain.get("identity") != expected["identity"]:
                raise _RestoreProblem(
                    "cache_entry_identity_mismatch",
                    f"judgment cache entry identity does not match the frozen snapshot at position {index}",
                )
            if cached_plain.get("key") != expected["key"] or not self._same_json(
                cached_plain.get("judgment"), expected["judgment"]
            ):
                raise _RestoreProblem(
                    "cache_entry_content_mismatch",
                    f"judgment cache content does not match the committed judgment at position {index}",
                )
            if not self._same_json(cached_plain, expected):
                raise _RestoreProblem("cache_entry_invalid", f"judgment cache entry differs from the expected envelope at position {index}")
            verified_refs[provider] = key

        # "Complete commit" includes the frozen attempt-ledger archive written in
        # step 3 before the marker: it must exist, load strictly and match exactly.
        self._validate_ledger_archive_locked(attempt_id, decision, expected_refs, identity)

        return RestoredCase(
            attempt_id=attempt_id,
            case_id=case_id,
            revision=identity.revision,
            result=result,
            cache_refs=MappingProxyType(verified_refs),
            committed_at=committed_at,
            attributions=_freeze_readonly(copy.deepcopy(attributions_plain)),
        )

    def _validate_ledger_archive_locked(
        self,
        attempt_id: str,
        decision: CaseDecision,
        expected_refs: dict[str, str],
        identity: _SnapshotIdentity,
    ) -> None:
        path = self._ledger_archive_path(attempt_id)
        try:
            archived_ledger = load_ledger(path)
        except FileNotFoundError:
            raise _RestoreProblem("ledger_archive_missing", "frozen attempt ledger archive is missing") from None
        except Exception as exc:  # noqa: BLE001 - strict, safe restore failure for any archive damage
            reason = "unreadable" if isinstance(exc, OSError) else "invalid"
            raise _RestoreProblem(
                "ledger_archive_invalid",
                f"frozen attempt ledger archive is {reason} ({type(exc).__name__})",
            ) from None
        try:
            archived_snapshot = archived_ledger.snapshot()
            task_config = archived_snapshot.get("task_config")
            meta = task_config.get("judge_attempt") if isinstance(task_config, Mapping) else None
            if not isinstance(meta, Mapping):
                raise _RestoreProblem("ledger_archive_mismatch", "archived ledger attempt metadata does not match the decision attempt")
            attempt_digest = _valid_text_digest(meta.get("attempt_id_digest"))
            if attempt_digest is not None:
                if attempt_digest != _text_digest(attempt_id):
                    raise _RestoreProblem("ledger_archive_mismatch", "archived ledger attempt metadata does not match the decision attempt")
            elif meta.get("attempt_id") != attempt_id:
                raise _RestoreProblem("ledger_archive_mismatch", "archived ledger attempt metadata does not match the decision attempt")
            digest = _valid_text_digest(meta.get("case_id_digest"))
            if digest is not None:
                if digest != _case_id_digest(decision.case_id):
                    raise _RestoreProblem("ledger_archive_mismatch", "archived ledger belongs to a different case")
            elif meta.get("case_id") != decision.case_id:
                raise _RestoreProblem("ledger_archive_mismatch", "archived ledger belongs to a different case")
            revision_digest = _valid_text_digest(meta.get("snapshot_revision_digest"))
            if revision_digest is not None:
                if revision_digest != _text_digest(identity.revision):
                    raise _RestoreProblem("ledger_archive_mismatch", "archived ledger snapshot revision does not match the decision")
            elif meta.get("snapshot_revision") != identity.revision:
                raise _RestoreProblem("ledger_archive_mismatch", "archived ledger snapshot revision does not match the decision")
            archived_cases = archived_snapshot.get("cases")
            if not isinstance(archived_cases, dict) or set(archived_cases.keys()) != {decision.case_id}:
                raise _RestoreProblem("ledger_archive_mismatch", "archived ledger does not contain exactly the committed case")
            expected_frozen = {
                "case_id": decision.case_id,
                "candidates": list(decision.candidates),
                "target": decision.target,
                "adopted_order": list(decision.adopted_order),
                "judge_order": list(decision.judge_order),
                "decision": decision.decision.value,
                "decided_at": decision.decided_at,
                "revision": decision.revision,
                "cache_refs": {provider: expected_refs[provider] for provider in decision.adopted_order},
                "frozen": True,
            }
            if _canonical_bytes(archived_cases[decision.case_id]) != _canonical_bytes(expected_frozen):
                raise _RestoreProblem("ledger_archive_mismatch", "frozen ledger archive authority does not match the committed decision")
        except _RestoreProblem:
            raise
        except Exception as exc:  # noqa: BLE001 - never leak builtin errors from persisted archive data
            raise _RestoreProblem(
                "ledger_archive_invalid",
                f"frozen attempt ledger archive could not be verified ({type(exc).__name__})",
            ) from None

    def load(self, case_id: str, snapshot: Any) -> RestoredCase | None:
        """Restore the latest committed decision for ``case_id`` or return ``None``.

        No record for the case -> ``None``.  Otherwise the latest committed
        entry for the case (append order) is validated completely; any
        incompatibility (snapshot revision, identity/version, structure,
        judgments, cache entries, placeholders, tampering) raises
        :class:`UnrestorableCase` with a safe actionable ``code``/``reason``
        and ``attempt_id``.  Earlier entries are never used as fallback and
        nothing is written.
        """
        case_id = _require_case_id(case_id)
        identity = _snapshot_identity(snapshot)
        with self._lock:
            try:
                record = self._read_record_top_level_locked()
            except DecisionRecordError as exc:
                raise UnrestorableCase(exc.detail, code=exc.code, case_id=case_id) from None
            if record is None:
                return None
            decisions = record["decisions"]
            if not decisions:
                return None
            latest_index: int | None = None
            unattributable_index: int | None = None
            for index, raw in enumerate(decisions):
                if not isinstance(raw, dict):
                    raise UnrestorableCase(
                        f"decision record entry at position {index} is not a JSON object",
                        code="record_entry_invalid",
                        case_id=case_id,
                    )
                claimed_raw = raw.get("case_id")
                claimed = claimed_raw if isinstance(claimed_raw, str) and claimed_raw.strip() else None
                # Attribution uses ONLY the immutable archived ledger metadata
                # (judge_attempt.case_id_digest / case_id), never the mutable
                # non-authoritative status sidecar.  A tampered status file can
                # therefore never hide a damaged newer marker and resurrect an older model.
                archived = self._archive_meta_locked(raw.get("attempt_id"))
                if archived is not None:
                    actual_matches = self._archive_matches_case(archived, case_id)
                    claimed_matches = claimed == case_id
                    if actual_matches or claimed_matches:
                        # Archive/claim conflict or mismatch is validated later and is
                        # unrestorable for this case; it is never skipped in favour of older.
                        latest_index = index
                    continue
                # No readable archive metadata: nothing can be attributed via sidecar.
                # An entry claiming this case is still the latest candidate so that
                # validation reports the missing/damaged archive rather than falling back.
                if claimed == case_id:
                    latest_index = index
                    continue
                # Archive unavailable and the entry does not claim this case: it cannot
                # be attributed.  It only blocks if newer than every attributable entry;
                # a later complete commit for this case wins.
                unattributable_index = index
            if unattributable_index is not None and (latest_index is None or unattributable_index > latest_index):
                raise UnrestorableCase(
                    f"decision record entry at position {unattributable_index} cannot be attributed via archived attempt metadata",
                    code="record_entry_unattributable",
                    case_id=case_id,
                )
            if latest_index is None:
                return None
            entry = decisions[latest_index]
            raw_attempt_id = entry.get("attempt_id")
            safe_attempt_id = (
                raw_attempt_id if isinstance(raw_attempt_id, str) and _ATTEMPT_ID_RE.fullmatch(raw_attempt_id) else None
            )
            try:
                return self._validate_entry_locked(entry, case_id, identity)
            except _RestoreProblem as problem:
                raise UnrestorableCase(
                    problem.detail,
                    code=problem.code,
                    attempt_id=safe_attempt_id,
                    case_id=case_id,
                ) from None

    # ------------------------------------------------------------------
    # abandon / pending / interrupted-unknown recovery metadata
    # ------------------------------------------------------------------
    def _info_for_committed_locked(self, attempt_id: str) -> AttemptInfo:
        status = self._read_status_locked(attempt_id)
        if status is not None:
            return AttemptInfo(
                attempt_id=attempt_id,
                case_id=status["case_id"],
                snapshot_revision=status["snapshot_revision"],
                state=ATTEMPT_STATE_COMMITTED,
                ledger_path=self._ledger_archive_path(attempt_id),
                reason="",
                begun_at=status["begun_at"],
                updated_at=status["updated_at"],
            )
        handle = self._handles.get(attempt_id)
        archive = self._archive_meta_locked(attempt_id)
        case_id = handle.case_id if handle is not None else (archive["case_id"] if archive is not None else "")
        revision = handle.revision if handle is not None else (archive["snapshot_revision"] if archive is not None else "")
        begun_at = handle._begun_at if handle is not None else (archive["begun_at"] if archive is not None else None)
        return AttemptInfo(
            attempt_id=attempt_id,
            case_id=case_id,
            snapshot_revision=revision,
            state=ATTEMPT_STATE_COMMITTED,
            ledger_path=self._ledger_archive_path(attempt_id),
            reason="",
            begun_at=begun_at,
            updated_at=None,
        )

    def _abandon_attempt_locked(self, attempt_id: str, safe_reason: str) -> AttemptInfo:
        in_memory = attempt_id in self._states
        if self._states.get(attempt_id) == ATTEMPT_STATE_COMMITTED or self._is_committed_on_disk_locked(attempt_id):
            if in_memory:
                self._states[attempt_id] = ATTEMPT_STATE_COMMITTED
            return self._info_for_committed_locked(attempt_id)
        status = self._read_status_locked(attempt_id)
        if status is not None and status["state"] in _ATTEMPT_FINAL_STATES:
            if in_memory:
                self._states[attempt_id] = status["state"]
            return AttemptInfo(
                attempt_id=attempt_id,
                case_id=status["case_id"],
                snapshot_revision=status["snapshot_revision"],
                state=status["state"],
                ledger_path=self._ledger_archive_path(attempt_id),
                reason=status["reason"],
                begun_at=status["begun_at"],
                updated_at=status["updated_at"],
            )
        now = self._now()
        if status is not None:
            begun_at = status["begun_at"]
            case_id = status["case_id"]
            revision = status["snapshot_revision"]
        else:
            meta = self._attempt_meta_locked(attempt_id)
            if meta is None:
                raise InvalidAttemptError("cannot abandon an unknown attempt")
            begun_at = meta["begun_at"] if meta["begun_at"] is not None else now
            case_id = meta["case_id"]
            revision = meta["snapshot_revision"]
        record = {
            "schema_version": ATTEMPT_STATUS_SCHEMA_VERSION,
            "attempt_id": attempt_id,
            "case_id": case_id,
            "snapshot_revision": revision,
            "state": ATTEMPT_STATE_ABANDONED,
            "reason": safe_reason,
            "begun_at": begun_at,
            "updated_at": now,
        }
        _atomic_write_json(self._status_path_locked(attempt_id), record)
        if in_memory:
            self._states[attempt_id] = ATTEMPT_STATE_ABANDONED
        return AttemptInfo(
            attempt_id=attempt_id,
            case_id=case_id,
            snapshot_revision=revision,
            state=ATTEMPT_STATE_ABANDONED,
            ledger_path=self._ledger_archive_path(attempt_id),
            reason=safe_reason,
            begun_at=begun_at,
            updated_at=now,
        )

    def abandon_partial(self, attempt_or_case_id: AttemptHandle | str, reason: str) -> tuple[AttemptInfo, ...]:
        """Mark uncommitted attempts abandoned for audit; never commits or deletes.

        ``attempt_or_case_id`` may be an :class:`AttemptHandle`, an attempt id
        string, or a case id string.  A known attempt id (handle / archived id)
        targets that single attempt; any other non-empty string is treated as a
        case id and targets every archived attempt of that case.  Already
        committed attempts are reported with state ``"committed"`` and are never
        modified (no decision/ledger/cache/status write).  Already
        abandoned/interrupted attempts are returned unchanged (idempotent).
        Otherwise only the attempt's own status sidecar is written with state
        ``"abandoned"`` and a redacted/bounded reason; the ledger is not frozen,
        no cache entry is written/deleted and no commit marker is produced.
        Returns one :class:`AttemptInfo` per targeted attempt (empty tuple if an
        unknown case id matches nothing).
        """
        safe_reason = self._safe_reason(reason)
        with self._lock:
            if isinstance(attempt_or_case_id, AttemptHandle):
                self._require_owned_handle_locked(attempt_or_case_id)
                return (self._abandon_attempt_locked(attempt_or_case_id.attempt_id, safe_reason),)
            if not isinstance(attempt_or_case_id, str) or not attempt_or_case_id.strip():
                raise InvalidAttemptError("attempt_or_case_id must be an AttemptHandle or a non-empty string")
            key = attempt_or_case_id
            known = self._known_attempt_ids_locked()
            if key in known:
                return (self._abandon_attempt_locked(key, safe_reason),)
            results: list[AttemptInfo] = []
            for aid in sorted(known):
                meta = self._attempt_meta_locked(aid)
                if meta is None or meta["case_id"] != key:
                    continue
                results.append(self._abandon_attempt_locked(aid, safe_reason))
            return tuple(results)

    def list_pending_attempts(self, case_id: str | None = None) -> tuple[AttemptInfo, ...]:
        """Return attempts that are neither committed nor finally abandoned.

        Scans the store's own archive directory; committed attempts (derived
        from the decision marker) are never listed.  Optional ``case_id``
        filters.  Read-only: no files are created or modified.
        """
        with self._lock:
            if case_id is not None and (not isinstance(case_id, str) or not case_id.strip()):
                raise InvalidDecisionError("case_id must be a non-empty string or None")
            committed = self._committed_attempt_ids_locked()
            results: list[AttemptInfo] = []
            for aid in sorted(self._known_attempt_ids_locked()):
                if aid in committed:
                    continue
                meta = self._attempt_meta_locked(aid)
                if meta is None or meta["state"] != ATTEMPT_STATE_PENDING:
                    continue
                if case_id is not None and meta["case_id"] != case_id:
                    continue
                results.append(
                    AttemptInfo(
                        attempt_id=aid,
                        case_id=meta["case_id"],
                        snapshot_revision=meta["snapshot_revision"],
                        state=ATTEMPT_STATE_PENDING,
                        ledger_path=self._ledger_archive_path(aid),
                        reason="",
                        begun_at=meta["begun_at"],
                        updated_at=meta["updated_at"],
                    )
                )
            return tuple(results)

    def mark_interrupted_running_unknown(
        self,
        *,
        case_id: str | None = None,
        reason: str = "process restarted; in-flight call results unknown",
    ) -> tuple[AttemptInfo, ...]:
        """After a restart, mark still-pending attempts as interrupted-unknown.

        Their in-flight results are unknown and are never adopted: no cache
        write, no ledger freeze, no decision marker and no rewrite of archived
        ledgers happens here; only each targeted attempt's own status sidecar
        becomes ``"interrupted_unknown"`` with a redacted bounded reason.
        Already abandoned/interrupted/committed attempts and attempts without
        pending status are skipped (idempotent).  Returns the updated infos.
        """
        with self._lock:
            if case_id is not None and (not isinstance(case_id, str) or not case_id.strip()):
                raise InvalidDecisionError("case_id must be a non-empty string or None")
            safe_reason = self._safe_reason(
                reason, default="process restarted; in-flight call results unknown"
            )
            committed = self._committed_attempt_ids_locked()
            results: list[AttemptInfo] = []
            for aid in sorted(self._known_attempt_ids_locked()):
                if aid in committed:
                    continue
                meta = self._attempt_meta_locked(aid)
                if meta is None or meta["state"] != ATTEMPT_STATE_PENDING:
                    continue
                if case_id is not None and meta["case_id"] != case_id:
                    continue
                now = self._now()
                begun_at = meta["begun_at"] if meta["begun_at"] is not None else now
                record = {
                    "schema_version": ATTEMPT_STATUS_SCHEMA_VERSION,
                    "attempt_id": aid,
                    "case_id": meta["case_id"],
                    "snapshot_revision": meta["snapshot_revision"],
                    "state": ATTEMPT_STATE_INTERRUPTED_UNKNOWN,
                    "reason": safe_reason,
                    "begun_at": begun_at,
                    "updated_at": now,
                }
                _atomic_write_json(self._status_path_locked(aid), record)
                if aid in self._states and self._states[aid] != ATTEMPT_STATE_COMMITTED:
                    self._states[aid] = ATTEMPT_STATE_INTERRUPTED_UNKNOWN
                results.append(
                    AttemptInfo(
                        attempt_id=aid,
                        case_id=meta["case_id"],
                        snapshot_revision=meta["snapshot_revision"],
                        state=ATTEMPT_STATE_INTERRUPTED_UNKNOWN,
                        ledger_path=self._ledger_archive_path(aid),
                        reason=safe_reason,
                        begun_at=begun_at,
                        updated_at=now,
                    )
                )
            return tuple(results)


__all__ = [
    "ATTEMPT_ID_PREFIX",
    "ATTEMPT_LEDGER_DIRNAME",
    "ATTEMPT_LEDGER_SUFFIX",
    "ATTEMPT_STATE_ABANDONED",
    "ATTEMPT_STATE_COMMITTED",
    "ATTEMPT_STATE_INTERRUPTED_UNKNOWN",
    "ATTEMPT_STATE_PENDING",
    "ATTEMPT_STATUS_SCHEMA_VERSION",
    "ATTEMPT_STATUS_SUFFIX",
    "AttemptAbandonedError",
    "AttemptAlreadyCommittedError",
    "ATTRIBUTION_FIELDS",
    "ATTRIBUTION_TEXT_LIMIT",
    "AttemptHandle",
    "AttemptInfo",
    "CACHE_ENTRY_KIND",
    "CACHE_ENTRY_SCHEMA_VERSION",
    "CACHE_RECORD_KIND",
    "CACHE_RECORD_SCHEMA_VERSION",
    "CaseDecisionStore",
    "CommitConflictError",
    "DECISION_RECORD_FILENAME",
    "DECISION_SCHEMA_VERSION",
    "DecisionRecordCorruptError",
    "DecisionRecordError",
    "DecisionRecordSchemaError",
    "DecisionStoreError",
    "FileJudgmentCache",
    "ForeignAttemptError",
    "InvalidAttemptError",
    "InvalidAttributionError",
    "InvalidDecisionError",
    "InvalidJudgmentPayload",
    "InvalidSnapshotError",
    "JUDGMENT_CACHE_NAMESPACE",
    "JUDGMENT_PROMPT_VERSION",
    "JUDGMENT_TEXT_LIMIT",
    "JUDGMENT_VALIDITY_VERSION",
    "JudgmentCacheConflictError",
    "JudgmentCacheError",
    "JudgmentCachePort",
    "LedgerAlreadyFrozenError",
    "RestoredCase",
    "USAGE_VALUE_LIMIT",
    "UnrestorableCase",
    "UnsafeAttemptIdError",
    "default_judgment_validator",
    "judgment_cache_key",
]

# -*- coding: utf-8 -*-
"""Shared, immutable value objects for the F3-03 orchestration kernel.

This module is deliberately **stdlib only** (plus the stdlib-only
:mod:`app.race_policy`).  It is the canonical home of the error taxonomy and
the cooperative-cancellation exception used by both the orchestration layer
and the real LLM adapters (``app.v4.llm.compatible_client`` imports and
re-exports :class:`ErrorCategory` and :class:`CallCancelled` from here, so
there is exactly one enum/exception family).  No FastAPI / Pydantic / SDK /
provider client / parser import may ever be added to this file.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from asyncio import CancelledError
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any

from app.race_policy import RacePolicy

#: ``target`` is always ``min(3, len(candidates))``; callers cannot raise it.
MAX_TARGET_SUCCESSES = 3

#: Maximum length of any untrusted error text kept in contracts/ledger.
SAFE_MESSAGE_LIMIT = 240


class CallState(str, Enum):
    """Lifecycle of one scheduler call record."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    ABANDONED = "abandoned"


class DecisionReason(str, Enum):
    """Why a case race stopped and its adopted set was frozen."""

    TARGET_REACHED = "target_reached"
    GRACE_EXPIRED = "grace_expired"
    CASE_DEADLINE = "case_deadline"
    TOTAL_BUDGET = "total_budget"
    CANCELLED = "cancelled"


class ErrorCategory(str, Enum):
    """Canonical stable model-call failure taxonomy (shared with LLM clients)."""

    AUTH_OR_CONFIG = "auth_or_config"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    TRANSPORT = "transport"
    INVALID_OUTPUT = "invalid_output"
    PROVIDER_ERROR = "provider_error"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class CallCancelled(CancelledError):
    """Canonical cooperative-cancellation exception.

    It derives from :class:`asyncio.CancelledError` (a ``BaseException``
    subclass that is also part of the legacy ``CANCELLATION_EXCEPTIONS``
    tuple), so a generic ``except Exception`` in provider/transport code can
    never swallow a cancellation and reclassify it as an ordinary model
    failure.  ``CallCancelled`` is raised by :class:`CancelToken` and passed
    through unwrapped and un-retried by every LLM adapter.
    """

    def __init__(self, message: str = "call cancelled", *, reason: str = "") -> None:
        super().__init__(message)
        raw_reason = reason if reason not in (None, "") else message
        # ``reason`` is a public attribute: keep it redacted and bounded just
        # like the exception message/traceback (fixed internal reasons such as
        # "policy"/"target_reached" pass through unchanged).
        try:
            self.reason = redact_text(raw_reason, limit=160)
        except Exception:  # pragma: no cover — redact_text itself never raises for normal inputs
            self.reason = str(raw_reason)[:160]


# ---------------------------------------------------------------------------
# Untrusted text: redaction + bounding (stdlib only; shared with ledger)
# ---------------------------------------------------------------------------

# A "token"-shaped key is a credential unless it is tight, non-secret accounting
# metadata (token budgets/limits/counts, prompt/completion totals, tokenizer
# settings, ...).  This shared predicate drives task_config sanitisation in the
# ledger and structured free-text redaction below.
_ACCOUNTING_TOKEN_UNITS = (
    r"(?:seconds?|minutes?|hours?|milliseconds?|ms|total|prompt|completion|input|output|reasoning|cached|"
    r"remaining|used|limit|count|budget|cap|per(?:minute|second|hour|day|request|call|task|run))*"
)
_ACCOUNTING_TOKEN_RE = re.compile(
    r"^(?:"
    r"(?:max|min)(?:new|output|input|prompt|completion|context|response|total|sequence|seq|reply|generated|reasoning|cached|window)*tokens?(?:limit|count|budget|cap)?(?:per(?:minute|second|hour|day|request|call|task|run))?"
    r"|(?:input|output|prompt|completion|total|reasoning|cached|audio|context|contextwindow|acceptedprediction|rejectedprediction|prediction|image|video|num|n|avg|estimated|budget|used|remaining)tokens(?:limit|count|budget|cap)?(?:per(?:minute|second|hour|day|request|call|task|run))?"
    r"|tokens?(?:budget|limit|count|usage|window|cap|quota|used|remaining)" + _ACCOUNTING_TOKEN_UNITS +
    r"|tokensper(?:minute|second|hour|day|request|call|task|run)"
    r"|tokenizers?(?:name|path|type|mode|model|version|config|settings|enabled|class|backend|file|dir|directory|vocab|vocabulary|id|language)?"
    r")$"
)
# Unconditional credential evidence.  These stems are evaluated BEFORE the
# token-accounting allowlist, so compound names such as tokenizer_api_key,
# token_usage_api_key, token_budget_secret, token_count_secret or
# token_usage_authorization can never be swallowed by an accounting prefix.
# The stem list also restores prefix/middle-position protection for families
# like api_key_id/api_key_name/api_key_env/apikey_id/access_key_id/private_key_id,
# x_api_key_id, bearer descriptors and cookie jars.
_CREDENTIAL_STEMS = (
    "apikey",
    "secret",
    "privatekey",
    "accesskey",
    "authkey",
    "sessionkey",
    "password",
    "passwd",
    "pwd",
    "authorization",
    "credential",
    "cookie",
    "bearer",
    "passphrase",
)
_SECRET_KEY_EXACT = {
    "key",
    "apikey",
    "token",
    "secret",
    "clientsecret",
    "password",
    "passwd",
    "pwd",
    "passphrase",
    "credential",
    "credentials",
    "cookie",
    "cookies",
    "authorization",
    "proxyauthorization",
    "privatekey",
    "secretkey",
    "accesskey",
    "authkey",
    "sessionkey",
    "bearer",
    "headers",
    "header",
    "auth",
}
_ENDPOINT_KEY_EXACT = {
    "url",
    "urls",
    "uri",
    "uris",
    "baseurl",
    "apibase",
    "apiurl",
    "endpoint",
    "endpoints",
    "host",
    "hosts",
    "hostname",
    "hostnames",
    "domain",
    "domains",
    "origin",
    "origins",
    "gateway",
    "gateways",
    "webhook",
    "webhooks",
    "proxy",
    "proxies",
    "serverurl",
    "serviceurl",
    "modelurl",
    "llmurl",
    "gatewayurl",
    "endpointurl",
    "connectionurl",
    "server",
    "servers",
    "address",
    "ip",
    "ips",
    "socket",
    "socketaddr",
}
_ENDPOINT_KEY_SUFFIXES = (
    "url",
    "urls",
    "uri",
    "uris",
    "endpoint",
    "endpoints",
    "host",
    "hosts",
    "hostname",
    "hostnames",
    "domain",
    "domains",
    "origin",
    "origins",
    "gateway",
    "gateways",
    "webhook",
    "webhooks",
    "proxy",
    "proxies",
)


def _is_endpoint_key_name(normalized: str) -> bool:
    if not normalized:
        return False
    if normalized in _ENDPOINT_KEY_EXACT:
        return True
    if normalized.endswith(_ENDPOINT_KEY_SUFFIXES):
        return True
    if normalized.startswith(("endpoint", "hostname", "baseurl", "proxy", "webhook", "gateway")):
        return True
    return False


_SECRET_KEY_SUFFIXES = (
    "apikey",
    "secret",
    "secretkey",
    "privatekey",
    "accesskey",
    "authkey",
    "sessionkey",
    "password",
    "passwd",
    "passphrase",
    "credential",
    "credentials",
    "cookie",
    "cookies",
    "authorization",
    "header",
    "headers",
)


def is_secret_key_name(name: Any) -> bool:
    """True when a metadata/JSON/dict/assignment key name looks credential-bearing.

    Handles quoted/escaped presentation forms.  Evaluation order matters:

    1. Unconditional credential evidence (stems/substrings such as ``apikey``,
       ``secret``, ``password``, ``authorization``, ``credential``, ``cookie``,
       ``bearer``, ``privatekey``, ``accesskey``) always wins, even when the
       name also contains an accounting-looking prefix (``token_usage_api_key``,
       ``tokenizer_secret``, ``token_budget_bearer`` ...).
    2. Exact/suffix credential names are checked next (restores historical
       prefix/middle protection for ``api_key_id``, ``access_key_id`` ...).
    3. Any remaining name containing ``token`` (``api_token``, ``hf_token``,
       ``github_token``, ``access_token``, ``refresh_token``, bare ``token``,
       ``api_tokens`` ...) is sensitive unless it fully matches the tight
       non-secret accounting allowlist (max/input/prompt tokens, token budgets,
       tokenizer settings, ...).  The allowlist does not consume arbitrary
       trailing credential words.
    """
    if not isinstance(name, str):
        return False
    cleaned = name.strip().strip("\"'\\").strip()
    normalized = re.sub(r"[^a-z0-9]", "", cleaned.lower())
    if not normalized:
        return False
    # Endpoint-like metadata (url/base_url/endpoint/host/origin/gateway/...) is
    # privacy-sensitive alongside credentials; ledger sanitizer redacts/omits
    # these values and quoted free-text forms inherit the predicate.
    if _is_endpoint_key_name(normalized):
        return True
    if any(stem in normalized for stem in _CREDENTIAL_STEMS):
        return True
    if normalized in _SECRET_KEY_EXACT:
        return True
    if normalized.endswith(_SECRET_KEY_SUFFIXES):
        return True
    if "token" in normalized:
        return _ACCOUNTING_TOKEN_RE.match(normalized) is None
    return False


_BS = "\\"


def _build_structured_redaction_patterns():
    """Compile quote/dict-aware credential assignment patterns (raw and \\-escaped)."""
    key_forbidden = '"' + "'" + _BS + _BS + _BS + "r" + _BS + "n"
    plain_forbidden = _BS + _BS + _BS + "r" + _BS + "n"
    key_cls = "[^" + key_forbidden + "]{1,80}?"
    val_plain = "[^" + plain_forbidden + "]"
    esc_pair = _BS + _BS + "."
    value_body = "(?:" + esc_pair + "|(?!(?P=valq))" + val_plain + ")*?"
    sep = _BS + "s*[:=]" + _BS + "s*"
    unquoted_val = "[A-Za-z0-9._~+/=@:-]{1,200}"  # bare value after quoted key (hyphen last)
    # Unbalanced/truncated quoted value after a quoted key: optional stray
    # opening quote (raw or backslash-escaped) then everything up to a
    # structural delimiter/newline.  Balanced values are handled first; the
    # replacement skips values that are already exactly ***.
    unclosed_open = "(?:" + _BS + _BS + "?[\"'])"
    unclosed_tail = "[^" + plain_forbidden + ",;}\\]\\)]*"
    unclosed_value = unclosed_open + unclosed_tail
    quote_tokens = (_BS + '"', _BS + "'", '"', "'")
    quoted_kv = []
    quoted_key_unbalanced = []
    quoted_key_unquoted = []
    unquoted_key_quoted = []
    for quote in quote_tokens:
        qe = re.escape(quote)
        quoted_kv.append(
            re.compile(
                "(?P<keyq>" + qe + ")(?P<key>" + key_cls + ")(?P=keyq)(?P<sep>" + sep + ")(?P<valq>" + qe + ")(?P<val>" + value_body + ")(?P=valq)"
            )
        )
        quoted_key_unbalanced.append(
            re.compile(
                "(?P<keyq>" + qe + ")(?P<key>" + key_cls + ")(?P=keyq)(?P<sep>" + sep + ")(?P<val>" + unclosed_value + ")"
            )
        )
        quoted_key_unquoted.append(
            re.compile(
                "(?P<keyq>" + qe + ")(?P<key>" + key_cls + ")(?P=keyq)(?P<sep>" + sep + ")(?P<val>" + unquoted_val + ")"
            )
        )
    for quote in ('"', "'"):
        qe = re.escape(quote)
        unquoted_key_quoted.append(
            re.compile(
                r"(?<![\w\"'\\])(?P<key>[A-Za-z_][A-Za-z0-9_.\-]{0,60})(?P<sep>" + sep + ")(?P<valq>" + qe + ")(?P<val>" + value_body + ")(?P=valq)"
            )
        )
    return quoted_kv, quoted_key_unbalanced, quoted_key_unquoted, unquoted_key_quoted


(
    _QUOTED_KV_PATTERNS,
    _QUOTED_KEY_UNBALANCED_PATTERNS,
    _QUOTED_KEY_UNQUOTED_PATTERNS,
    _UNQUOTED_KEY_QUOTED_PATTERNS,
) = _build_structured_redaction_patterns()


def _redact_structured_assignments(text: str) -> str:
    """Redact JSON / Python-dict style credential assignments before truncation.

    Covers double/single quoted keys, raw or backslash-escaped serialized
    snippets (``{\\"api_key\\": \\"...\\"}``), optional spaces around ``:``/``=``
    and no-space forms, quoted values containing spaces/escapes, bare values
    after quoted keys, and bare keys with balanced quoted values.  Balanced
    values are handled first; malformed/unclosed quoted values after quoted
    keys are redacted by the unbalanced fallback.  Non-secret keys such as
    ``max_tokens`` are left untouched.
    """

    def sub_quoted_kv(m):
        if not is_secret_key_name(m.group("key")):
            return m.group(0)
        return f"{m.group('keyq')}{m.group('key')}{m.group('keyq')}{m.group('sep')}{m.group('valq')}***{m.group('valq')}"

    def sub_quoted_key_unbalanced(m):
        if not is_secret_key_name(m.group("key")):
            return m.group(0)
        val = m.group("val")
        cleaned = val.replace(_BS, "").strip("\"'")
        if cleaned == "***":
            return m.group(0)  # already redacted balanced/unbalanced output
        return f"{m.group('keyq')}{m.group('key')}{m.group('keyq')}{m.group('sep')}***"

    def sub_quoted_key_bare(m):
        if not is_secret_key_name(m.group("key")):
            return m.group(0)
        return f"{m.group('keyq')}{m.group('key')}{m.group('keyq')}{m.group('sep')}***"

    def sub_unquoted_key_quoted(m):
        if not is_secret_key_name(m.group("key")):
            return m.group(0)
        q = m.group("valq")
        return f"{m.group('key')}{m.group('sep')}{q}***{q}"

    for pattern in _QUOTED_KV_PATTERNS:
        text = pattern.sub(sub_quoted_kv, text)
    for pattern in _QUOTED_KEY_UNBALANCED_PATTERNS:
        text = pattern.sub(sub_quoted_key_unbalanced, text)
    for pattern in _QUOTED_KEY_UNQUOTED_PATTERNS:
        text = pattern.sub(sub_quoted_key_bare, text)
    for pattern in _UNQUOTED_KEY_QUOTED_PATTERNS:
        text = pattern.sub(sub_unquoted_key_quoted, text)
    return text


# Generic unquoted-key assignment pass (run AFTER authorization/Bearer header
# redaction so ``Authorization: Bearer x`` is consumed as a whole).  Value
# alternatives, in order: balanced double-quoted, balanced single-quoted,
# unclosed/truncated opening quote through delimiter/newline, bare token
# (optionally preceded by an auth scheme when the key itself is not an auth
# header).  Key sensitivity is decided by the shared is_secret_key_name
# predicate, so hf_token=/api_token=/github_token=/api_key_id: are covered and
# accounting keys such as max_tokens=/prompt_tokens_limit= are preserved.
_BARE_KEY_PATTERN = r"[A-Za-z_][A-Za-z0-9_.\-]{0,80}"
_GENERIC_ASSIGNMENT_RE = re.compile(
    r'(?<![\w.\-])(?P<key>' + _BARE_KEY_PATTERN + r')(?P<sep>\s*[:=]\s*)(?P<val>'
    r'"(?:\\.|[^"\\\r\n])*"'
    r"|'(?:\\.|[^'\\\r\n])*'"
    r'''|["'][^\r\n,;}\]\)]*'''
    r'''|(?:(?:[Bb]earer|[Bb]asic)\s+)?[^\s,;}\]\)&"']+'''
    r')'
)


def _redact_generic_assignments(text: str) -> str:
    """Apply the shared credential predicate to bare ``key=value``/``key: value``.

    Balanced quoted values keep their quote style and become ``"***"``;
    unbalanced/truncated quotes and bare values are replaced through the next
    whitespace/structural delimiter with ``***``.  Idempotent for redacted
    output; non-secret/accounting assignments are returned untouched.
    """

    def sub(m):
        if not is_secret_key_name(m.group("key")):
            return m.group(0)
        val = m.group("val")
        if len(val) >= 2 and val[0] in "\"'" and val[-1] == val[0]:
            return f"{m.group('key')}{m.group('sep')}{val[0]}***{val[0]}"
        return f"{m.group('key')}{m.group('sep')}***"

    return _GENERIC_ASSIGNMENT_RE.sub(sub, text)


_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=\-]{4,}")
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization)\b(\s*[:=]\s*)(?:bearer\s+|basic\s+)?[^\s,;\"']+"
)
_ASSIGN_SECRET_RE = re.compile(
    r"(?i)\b(api[_\- ]?key|apikey|access[_\- ]?key|secret[_\- ]?key|client[_\- ]?secret|"
    r"secret|password|passwd|access[_\- ]?token|refresh[_\- ]?token|token|private[_\- ]?key|key)"
    r"(\s*[:=]\s*)(?P<q>[\"']?)(?P<val>[^\s,;\"']+)(?(q)(?P=q)|)"
)
_URL_USERINFO_RE = re.compile(r"(?i)([a-z][a-z0-9+.\-]*://)[^/\s@]+@")
_HTTP_ENDPOINT_RE = re.compile(r"(?i)https?://[^\s<>\"']+")
_SPACE_SECRET_RE = re.compile(
    r"(?i)\b(api[_\- ]?key|apikey|access[_\- ]?key|secret[_\- ]?key|client[_\- ]?secret|"
    r"private[_\- ]?key|secret|password|passwd|token|key)\s+([A-Za-z0-9._~+/=\-]{4,})"
)
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}")
_LONG_TOKEN_RE = re.compile(r"\b[A-Za-z0-9_\-]{40,}\b")


def redact_text(value: Any, *, limit: int = SAFE_MESSAGE_LIMIT) -> str:
    """Redact credential-looking fragments from untrusted text, then bound it.

    Redaction happens on the full text *before* truncation so a secret can
    never survive as a fragment of an already-sliced message.  It handles
    URL userinfo, Authorization/Bearer headers, JSON / Python-dict quoted and
    backslash-escaped balanced assignments, unbalanced/truncated quoted values,
    and generic ``key=value`` / ``key: value`` assignments (including service
    tokens such as ``hf_token=...`` and compound credential names via the
    shared key predicate), ``key value`` forms, ``sk-...`` tokens and very
    long opaque tokens.  Valid accounting metadata (``max_tokens``,
    ``token_budget``, ``prompt_tokens_limit``, ...) is preserved.  The function
    is idempotent and never raises for arbitrary input objects.
    """
    try:
        text = value if isinstance(value, str) else str(value)
    except Exception:  # noqa: BLE001 — str() of hostile objects must not break callers
        text = "<unprintable>"
    text = _redact_structured_assignments(text)
    # Generic http(s) endpoints are privacy-sensitive in free text/metadata;
    # mask the whole URL (scheme/host/port/path/query) before other passes.
    # Client-specific exact endpoint sanitisation in compatible_client is
    # independent and unchanged.
    text = _HTTP_ENDPOINT_RE.sub("***", text)
    text = _URL_USERINFO_RE.sub(r"\1***@", text)
    text = _AUTH_HEADER_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _BEARER_RE.sub(lambda m: f"{m.group(1)} ***", text)
    text = _redact_generic_assignments(text)
    text = _ASSIGN_SECRET_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group('q') or ''}***{m.group('q') or ''}", text
    )
    text = _SPACE_SECRET_RE.sub(lambda m: f"{m.group(1)} ***", text)
    text = _SK_TOKEN_RE.sub("sk-***", text)
    text = _LONG_TOKEN_RE.sub("***", text)
    text = " ".join(text.split())
    try:
        bound = int(limit)
    except Exception:  # noqa: BLE001
        bound = SAFE_MESSAGE_LIMIT
    bound = max(8, bound)
    if len(text) > bound:
        text = text[: max(1, bound - 3)].rstrip() + "..."
    return text or "model call failed"


# ---------------------------------------------------------------------------
# Immutable value objects
# ---------------------------------------------------------------------------


def _require_text(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if not allow_empty and not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _require_finite(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return 0.0 if number == 0 else number


def _normalize_candidates(candidates: Any) -> tuple[str, ...]:
    if isinstance(candidates, (str, bytes)) or not isinstance(candidates, (tuple, list)):
        # Accept any non-string iterable of providers as well.
        if isinstance(candidates, (str, bytes)) or candidates is None:
            raise ValueError("candidates must be a non-empty sequence of provider names")
        try:
            candidates = tuple(candidates)
        except TypeError:
            raise ValueError("candidates must be a non-empty sequence of provider names") from None
    if not candidates:
        raise ValueError("candidates must not be empty")
    seen: set[str] = set()
    normalized: list[str] = []
    for item in candidates:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("each candidate must be a non-empty string")
        if item in seen:
            raise ValueError(f"duplicate candidate: {item!r}")
        seen.add(item)
        normalized.append(item)
    return tuple(normalized)


def target_for_candidates(candidates: tuple[str, ...]) -> int:
    """The fixed cap: ``min(3, len(unique candidates))``."""

    return min(MAX_TARGET_SUCCESSES, len(candidates))


@dataclass(frozen=True)
class RaceRequest:
    """One case's immutable racing request (canonical candidate order)."""

    case_id: str
    candidates: tuple[str, ...]
    policy: RacePolicy

    def __post_init__(self) -> None:
        _require_text(self.case_id, "case_id")
        normalized = _normalize_candidates(self.candidates)
        object.__setattr__(self, "candidates", normalized)
        if not isinstance(self.policy, RacePolicy):
            raise ValueError("policy must be a RacePolicy instance")

    @property
    def target(self) -> int:
        return target_for_candidates(self.candidates)


def race_revision(request: RaceRequest) -> str:
    """Deterministic, non-secret content revision derived from the request.

    Only identifiers and policy numbers are hashed; no credential or endpoint
    ever enters this input.
    """
    canonical = json.dumps(
        {
            "v": 1,
            "case_id": request.case_id,
            "candidates": list(request.candidates),
            "policy": request.policy.to_dict(),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"race-v1-{digest}"


@dataclass(frozen=True)
class Failure:
    """Sanitised, bounded description of one failed/timed-out call."""

    category: ErrorCategory
    error_type: str = ""
    message: str = ""

    def __post_init__(self) -> None:
        try:
            category = self.category if isinstance(self.category, ErrorCategory) else ErrorCategory(self.category)
        except (ValueError, TypeError):
            raise ValueError(f"invalid failure category: {self.category!r}") from None
        object.__setattr__(self, "category", category)
        error_type = self.error_type if isinstance(self.error_type, str) else str(self.error_type or "")
        error_type = redact_text(error_type or category.name, limit=80)
        object.__setattr__(self, "error_type", error_type)
        message = redact_text(self.message if self.message is not None else "", limit=SAFE_MESSAGE_LIMIT)
        object.__setattr__(self, "message", message)

    def to_dict(self) -> dict[str, str]:
        return {
            "category": self.category.value,
            "error_type": self.error_type,
            "message": self.message,
        }


@dataclass(frozen=True)
class CaseDecision:
    """Immutable, authoritative outcome of one case race."""

    case_id: str
    candidates: tuple[str, ...]
    target: int
    adopted_order: tuple[str, ...]
    judge_order: tuple[str, ...]
    decision: DecisionReason
    decided_at: float
    revision: str

    def __post_init__(self) -> None:
        _require_text(self.case_id, "case_id")
        candidates = _normalize_candidates(self.candidates)
        object.__setattr__(self, "candidates", candidates)
        if isinstance(self.target, bool) or not isinstance(self.target, int):
            raise ValueError("target must be an integer")
        expected_target = target_for_candidates(candidates)
        if self.target != expected_target:
            raise ValueError(f"target must equal min(3, len(candidates)) == {expected_target}")
        for field in ("adopted_order", "judge_order"):
            value = getattr(self, field)
            if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)):
                raise ValueError(f"{field} must be a tuple of provider names")
            object.__setattr__(self, field, tuple(value))
        adopted = self.adopted_order
        if any(not isinstance(p, str) for p in adopted):
            raise ValueError("adopted_order must contain strings")
        if len(set(adopted)) != len(adopted):
            raise ValueError("adopted_order must not contain duplicates")
        unknown = [p for p in adopted if p not in candidates]
        if unknown:
            raise ValueError(f"adopted_order contains non-candidates: {unknown!r}")
        try:
            decision = self.decision if isinstance(self.decision, DecisionReason) else DecisionReason(self.decision)
        except (ValueError, TypeError):
            raise ValueError(f"invalid decision reason: {self.decision!r}") from None
        object.__setattr__(self, "decision", decision)
        if decision is DecisionReason.TARGET_REACHED:
            if len(adopted) != self.target:
                raise ValueError("target_reached decision must adopt exactly target providers")
        elif len(adopted) >= self.target:
            raise ValueError("non-target decision cannot adopt target providers")
        expected_judge = tuple(p for p in candidates if p in set(adopted))
        if self.judge_order != expected_judge:
            raise ValueError("judge_order must be candidates filtered by the adopted set")
        object.__setattr__(self, "decided_at", _require_finite(self.decided_at, "decided_at"))
        _require_text(self.revision, "revision")

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON-serializable representation (lists instead of tuples)."""

        return {
            "case_id": self.case_id,
            "candidates": list(self.candidates),
            "target": self.target,
            "adopted_order": list(self.adopted_order),
            "judge_order": list(self.judge_order),
            "decision": self.decision.value,
            "decided_at": self.decided_at,
            "revision": self.revision,
        }


def _freeze_value(value: Any) -> Any:
    """Recursively deep-copy JSON-like data into a read-only structure."""

    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_value(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_value(item) for item in value)
    return deepcopy(value)


def thaw_value(value: Any) -> Any:
    """Inverse of :func:`_freeze_value`: return fresh JSON-friendly containers."""

    if isinstance(value, Mapping):
        return {key: thaw_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((thaw_value(item) for item in value), key=repr)
    return value


def freeze_judgment(value: Mapping[str, Any]) -> Mapping[str, Any]:
    """Deep-copy one judgment mapping into an immutable mapping.

    Raises ``TypeError`` when ``value`` is not a mapping so callers can
    classify it as ``INVALID_OUTPUT`` before it can ever be adopted.
    """
    if not isinstance(value, Mapping):
        raise TypeError("judgment must be a mapping")
    return _freeze_value(value)


@dataclass(frozen=True)
class CaseRaceResult:
    """Frozen terminal race result: only adopted judgments are exposed."""

    decision: CaseDecision
    judgments: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))
    failures: Mapping[str, Failure] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not isinstance(self.decision, CaseDecision):
            raise ValueError("decision must be a CaseDecision")
        if not isinstance(self.judgments, Mapping):
            raise ValueError("judgments must be a mapping")
        if not isinstance(self.failures, Mapping):
            raise ValueError("failures must be a mapping")
        adopted_set = set(self.decision.adopted_order)
        frozen_judgments: dict[str, Mapping[str, Any]] = {}
        for provider, payload in self.judgments.items():
            if provider not in adopted_set:
                raise ValueError(
                    f"judgments may only contain adopted providers; {provider!r} was not adopted"
                )
            if not isinstance(payload, Mapping):
                raise ValueError(f"judgment for {provider!r} must be a mapping")
            # Freeze in the authoritative adopted order so serialization is stable.
            frozen_judgments[provider] = freeze_judgment(payload)
        missing_judgments = [p for p in self.decision.adopted_order if p not in frozen_judgments]
        if missing_judgments:
            raise ValueError(f"judgments missing adopted provider(s): {missing_judgments!r}")
        ordered_judgments = {p: frozen_judgments[p] for p in self.decision.adopted_order}
        frozen_failures: dict[str, Failure] = {}
        for provider, failure in self.failures.items():
            if provider not in self.decision.candidates:
                raise ValueError(f"failures contains non-candidate {provider!r}")
            if not isinstance(failure, Failure):
                raise ValueError(f"failure for {provider!r} must be a Failure")
            frozen_failures[provider] = failure
        object.__setattr__(self, "judgments", MappingProxyType(ordered_judgments))
        object.__setattr__(self, "failures", MappingProxyType(frozen_failures))

    @property
    def adopted_order(self) -> tuple[str, ...]:
        return self.decision.adopted_order

    @property
    def judge_order(self) -> tuple[str, ...]:
        return self.decision.judge_order

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.to_dict(),
            "judgments": {p: thaw_value(j) for p, j in self.judgments.items()},
            "failures": {p: f.to_dict() for p, f in self.failures.items()},
        }


# Imported last: cancellation imports CallCancelled lazily so there is no
# import cycle regardless of which module is imported first.
from app.v4.orchestration.cancellation import CancelToken  # noqa: E402

#: A caller-supplied model invocation: ``(provider, token, absolute_deadline)``.
InvokeFn = Callable[[str, CancelToken, float], Mapping[str, Any]]

__all__ = [
    "CallCancelled",
    "CallState",
    "CancelledError",
    "CaseDecision",
    "CaseRaceResult",
    "DecisionReason",
    "ErrorCategory",
    "Failure",
    "InvokeFn",
    "MAX_TARGET_SUCCESSES",
    "RacePolicy",
    "RaceRequest",
    "SAFE_MESSAGE_LIMIT",
    "freeze_judgment",
    "is_secret_key_name",
    "race_revision",
    "redact_text",
    "target_for_candidates",
    "thaw_value",
]

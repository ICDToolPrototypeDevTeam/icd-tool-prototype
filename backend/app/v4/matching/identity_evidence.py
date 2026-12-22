# -*- coding: utf-8 -*-
"""Shared generic identity normalization/evidence primitives for D2.

Pure module: no profile-specific or system-specific vocabulary. Numeric
boundaries are preserved in identifier tokens; semantic tokens reuse the
existing shared ``_tokenize_name`` tokenizer and optionally remove
profile-configured stop tokens only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from app.v4.matching.eoicd_enricher import _tokenize_name
from app.v4.matching.signal_profiler import ICDBlock
from app.v4.profiles.base import MatcherEnhancementConfig


_IDENTIFIER_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9]*(?:[_./-][A-Za-z0-9]+)*"
)
_TOKEN_PART_RE = re.compile(
    r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+|[A-Z]"
)


def normalize_identifier(text: str) -> str:
    value = str(text or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_")


def identifier_tokens(text: str) -> tuple[str, ...]:
    """Split an identifier while preserving numeric boundaries.

    ``Node_1``, ``Node1`` and ``Node_10`` yield distinct token sequences;
    punctuation/underscores/separators only split tokens.
    """
    tokens: list[str] = []
    for part in re.split(r"[^A-Za-z0-9]+", str(text or "")):
        if not part:
            continue
        for match in _TOKEN_PART_RE.finditer(part):
            tokens.append(match.group(0).lower())
    return tuple(tokens)


def semantic_tokens(text: str, rules: "IdentityRules") -> frozenset[str]:
    # Preserve original case for camelCase splitting; only non-alphanumeric
    # separators are normalized to underscores before shared tokenization.
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", str(text or ""))
    tokens = {tok.lower() for tok in _tokenize_name(cleaned) if tok}
    return frozenset(tok for tok in tokens if tok not in rules.stop_tokens)


def canonical_label(value: str) -> str:
    raw = str(value or "").strip().upper()
    if raw.startswith("L"):
        raw = raw[1:]
    raw = raw.lstrip("0")
    return raw or "0"


def _raw_identifier_candidates(text: str) -> tuple[str, ...]:
    return tuple(match.group(0) for match in _IDENTIFIER_RE.finditer(str(text or "")))


def extract_identifier_candidates(text: str) -> tuple[str, ...]:
    """Extract ASCII compound identifier candidates in normalized form."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in _raw_identifier_candidates(text):
        candidate = normalize_identifier(raw)
        if candidate and candidate not in seen:
            seen.add(candidate)
            out.append(candidate)
    return tuple(out)


@dataclass(frozen=True)
class IdentityRules:
    min_tokens: int = 2
    stop_tokens: frozenset[str] = frozenset()

    @classmethod
    def from_matcher(cls, cfg: MatcherEnhancementConfig) -> "IdentityRules":
        return cls(
            min_tokens=int(cfg.identity_min_tokens),
            stop_tokens=frozenset(
                term.strip().lower()
                for term in (cfg.identity_stop_tokens or ())
                if term.strip()
            ),
        )


def _strip_current_label_prefix_raw(
    raw: str, current_labels: Sequence[str]
) -> str | None:
    current = {
        canonical_label(label)
        for label in current_labels
        if str(label or "").strip()
    }
    if not current:
        return None
    parts = re.split(r"[_./-]", str(raw or ""), maxsplit=1)
    if len(parts) != 2 or not parts[1]:
        return None
    head = parts[0]
    if not head.upper().startswith("L"):
        return None
    if canonical_label(head) not in current:
        return None
    return parts[1]


def _is_specific_raw(raw_body: str, rules: IdentityRules) -> bool:
    return len(semantic_tokens(raw_body, rules)) >= rules.min_tokens


def block_identity_bodies(
    block: ICDBlock, rules: IdentityRules
) -> frozenset[str]:
    own_labels: list[str] = []
    key = str(block.block_key or "")
    if "/" in key:
        own_labels.append(key.split("/", 1)[0])
    if block.label:
        own_labels.append(str(block.label))
        if not str(block.label).upper().startswith("L"):
            own_labels.append(f"L{block.label}")

    sources: list[str] = []
    if block.signal_family:
        sources.append(str(block.signal_family))
    if "/" in key:
        sources.append(key.rsplit("/", 1)[-1])
    # Built profiles retain the raw leaf (including label/port/bus prefixes)
    # in ``profile_key`` even when ``build_blocks`` strips those prefixes from
    # ``signal_family`` and ``block_key``. Keep the complete raw identity too.
    for profile in getattr(block, "profiles", None) or ():
        profile_key = getattr(profile, "profile_key", "")
        if isinstance(profile_key, str) and profile_key:
            sources.append(profile_key.rsplit("/", 1)[-1])

    out: set[str] = set()
    for source in sources:
        body = _strip_current_label_prefix_raw(source, own_labels)
        raw_body = source if body is None else body
        normalized = normalize_identifier(raw_body)
        if normalized and _is_specific_raw(raw_body, rules):
            out.add(normalized)
    return frozenset(out)


def structured_clue_bodies(
    clue: str, current_labels: Sequence[str], rules: IdentityRules
) -> frozenset[str]:
    out: set[str] = set()
    for raw in _raw_identifier_candidates(clue):
        body = _strip_current_label_prefix_raw(raw, current_labels)
        if body is None:
            continue
        normalized = normalize_identifier(body)
        if normalized and _is_specific_raw(body, rules):
            out.add(normalized)
    return frozenset(out)


def evidence_identity_bodies(
    texts: Iterable[str], current_labels: Sequence[str], rules: IdentityRules
) -> frozenset[str]:
    out: set[str] = set()
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        for raw in _raw_identifier_candidates(text):
            body = _strip_current_label_prefix_raw(raw, current_labels)
            raw_body = raw if body is None else body
            normalized = normalize_identifier(raw_body)
            if normalized and _is_specific_raw(raw_body, rules):
                out.add(normalized)
    return frozenset(out)


def has_exact_identity(
    block: ICDBlock,
    texts: Iterable[str],
    current_labels: Sequence[str],
    rules: IdentityRules,
) -> bool:
    block_bodies = block_identity_bodies(block, rules)
    if not block_bodies:
        return False
    evidence = evidence_identity_bodies(texts, current_labels, rules)
    return bool(block_bodies & evidence)


@dataclass(frozen=True)
class LabelRouteDecision:
    """Outcome of resolving a Label route from structured reference clues."""

    labels: tuple[str, ...]
    rerouted: bool


def _actual_label_token(block: ICDBlock) -> str | None:
    """Return the actual Label token of a labeled block, or ``None``.

    The ``block_key`` prefix before ``/`` wins (it is what the Label-prefix
    candidate filter consumes); otherwise fall back to ``L<block.label>``.
    Blocks without a Label never participate.
    """
    raw_label = str(block.label).strip() if block.label is not None else ""
    if not raw_label:
        return None
    key = str(block.block_key or "")
    if "/" in key:
        prefix = key.split("/", 1)[0].strip()
        if prefix:
            return prefix
    return raw_label if raw_label.upper().startswith("L") else f"L{raw_label}"


class LabelIdentityIndex:
    """Map full normalized block identity bodies to actual Label tokens.

    Only labeled ``ICDBlock`` instances are indexed. Identity bodies come from
    :func:`block_identity_bodies`: the block's own Label prefix is stripped
    from its family / key leaf and the body must carry at least
    ``rules.min_tokens`` semantic tokens (after configured stop tokens).
    """

    def __init__(
        self,
        *,
        rules: IdentityRules,
        labels_by_identity: dict[str, frozenset[str]],
        block_keys_by_identity: dict[str, frozenset[str]],
        actual_tokens_by_canonical: dict[str, frozenset[str]],
    ) -> None:
        self._rules = rules
        self._labels_by_identity = labels_by_identity
        self._block_keys_by_identity = block_keys_by_identity
        self._actual_tokens_by_canonical = actual_tokens_by_canonical

    @property
    def labels_by_identity(self) -> dict[str, frozenset[str]]:
        return dict(self._labels_by_identity)

    @property
    def block_keys_by_identity(self) -> dict[str, frozenset[str]]:
        return dict(self._block_keys_by_identity)

    @classmethod
    def from_blocks(
        cls, blocks: Iterable[ICDBlock], rules: IdentityRules
    ) -> "LabelIdentityIndex":
        labels: dict[str, set[str]] = {}
        block_keys: dict[str, set[str]] = {}
        actual_tokens_by_canonical: dict[str, set[str]] = {}
        for block in blocks:
            actual_token = _actual_label_token(block)
            if actual_token is None:
                continue
            canonical = canonical_label(actual_token)
            actual_tokens_by_canonical.setdefault(canonical, set()).add(actual_token)
            block_key = str(block.block_key or "")
            for body in block_identity_bodies(block, rules):
                labels.setdefault(body, set()).add(actual_token)
                block_keys.setdefault(body, set()).add(block_key)
        return cls(
            rules=rules,
            labels_by_identity={
                body: frozenset(tokens) for body, tokens in labels.items()
            },
            block_keys_by_identity={
                body: frozenset(keys) for body, keys in block_keys.items()
            },
            actual_tokens_by_canonical={
                canonical: frozenset(tokens)
                for canonical, tokens in actual_tokens_by_canonical.items()
            },
        )

    def resolve(
        self,
        *,
        current_labels: Sequence[str],
        explicit_labels: Sequence[str],
        clues: Sequence[str],
    ) -> LabelRouteDecision:
        """Resolve whether structured clues justify correcting the Label route.

        Unchanged decisions return ``tuple(current_labels)`` verbatim. A
        reroute requires: no standalone explicit Label in the original text,
        a non-empty current Label set, at least one structured clue carrying
        the current Label prefix whose body exactly matches an indexed block
        identity, no hit on the current canonical Label, and exactly one other
        canonical Label with a unique actual Label token.
        """
        unchanged = LabelRouteDecision(labels=tuple(current_labels), rerouted=False)
        if not current_labels:
            return unchanged
        if any(str(label or "").strip() for label in (explicit_labels or ())):
            return unchanged
        current_canonical = {
            canonical_label(label)
            for label in current_labels
            if str(label or "").strip()
        }
        if not current_canonical:
            return unchanged

        hit_tokens: set[str] = set()
        for clue in clues or ():
            if not isinstance(clue, str) or not clue:
                continue
            for body in structured_clue_bodies(clue, current_labels, self._rules):
                hit_tokens.update(self._labels_by_identity.get(body, ()))
        if not hit_tokens:
            return unchanged

        hit_canonical = {canonical_label(token) for token in hit_tokens}
        if hit_canonical & current_canonical:
            return unchanged
        if len(hit_canonical) != 1:
            return unchanged

        target_canonical = next(iter(hit_canonical))
        actual_tokens = self._actual_tokens_by_canonical.get(
            target_canonical, frozenset()
        )
        if len(actual_tokens) != 1:
            return unchanged
        return LabelRouteDecision(
            labels=(next(iter(actual_tokens)),),
            rerouted=True,
        )

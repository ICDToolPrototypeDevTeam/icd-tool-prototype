# -*- coding: utf-8 -*-
"""Generic message-scope metadata and unique-scope selection for reverse matching.

Pure module: path metadata is read only from the original
``SignalProfile.entries`` paths (``signal_name`` / ``layer_path_types``);
``block_key``, ``signal_family`` and profiler output are never modified.
No protocol, message or field-name constants live here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from app.v4.matching.identity_evidence import (
    IdentityRules,
    extract_identifier_candidates,
    identifier_tokens,
    normalize_identifier,
    semantic_tokens,
)
from app.v4.matching.signal_profiler import ICDBlock


@dataclass(frozen=True)
class PathMetadata:
    block_key: str
    root: str
    scope_segments: tuple[str, ...]  # segments[1:-1]; at least one
    leaf: str                        # segments[-1]
    layer_path_types: tuple[str, ...]


@dataclass(frozen=True)
class MessageScopeSelection:
    matched_scope_identities: tuple[str, ...]
    group_key: str
    blocks: tuple[ICDBlock, ...]


def _layer_path_types(entry: object) -> tuple[str, ...]:
    raw = getattr(entry, "layer_path_types", None)
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,)
    try:
        return tuple(raw)
    except TypeError:
        return ()


def extract_path_metadata(block: ICDBlock) -> tuple[PathMetadata, ...]:
    """Rebuild deduplicated root/scope/leaf metadata from a block's entries.

    Only each entry's raw ``signal_name`` and ``layer_path_types`` are read.
    Paths are split on ``.`` with empty segments dropped; paths with fewer
    than three remaining segments are skipped. Identical metadata is kept once
    in first-occurrence order.
    """
    metadata: list[PathMetadata] = []
    seen: set[PathMetadata] = set()
    for profile in getattr(block, "profiles", None) or ():
        for entry in getattr(profile, "entries", None) or ():
            raw_name = getattr(entry, "signal_name", None)
            if not isinstance(raw_name, str) or not raw_name:
                continue
            segments = tuple(
                segment.strip()
                for segment in raw_name.split(".")
                if segment.strip()
            )
            if len(segments) < 3:
                continue
            item = PathMetadata(
                block_key=block.block_key,
                root=segments[0],
                scope_segments=segments[1:-1],
                leaf=segments[-1],
                layer_path_types=_layer_path_types(entry),
            )
            if item in seen:
                continue
            seen.add(item)
            metadata.append(item)
    return tuple(metadata)


@dataclass
class _GroupState:
    blocks: dict[object, ICDBlock] = field(default_factory=dict)
    candidate_leaf_tokens: dict[object, set[frozenset[str]]] = field(
        default_factory=dict
    )
    matched_anchors: set[tuple[str, ...]] = field(default_factory=set)


def _block_identity(block: ICDBlock) -> object:
    block_key = getattr(block, "block_key", "")
    if block_key:
        return ("block_key", block_key)
    return ("object", id(block))


def _contains_contiguous(
    haystack: tuple[str, ...], needle: tuple[str, ...]
) -> bool:
    width = len(needle)
    if width == 0 or width > len(haystack):
        return False
    return any(
        haystack[start:start + width] == needle
        for start in range(len(haystack) - width + 1)
    )


class MessageScopeIndex:
    """Index source leaf tokens by scope identity and select a unique group."""

    def __init__(self) -> None:
        self._scope_leaf_tokens: dict[str, frozenset[frozenset[str]]] = {}
        self._records: tuple[
            tuple[ICDBlock, tuple[PathMetadata, ...]], ...
        ] = ()

    @classmethod
    def from_blocks(
        cls, blocks: Iterable[ICDBlock], rules: IdentityRules
    ) -> "MessageScopeIndex":
        scope_sources: dict[str, set[frozenset[str]]] = {}
        records: list[tuple[ICDBlock, tuple[PathMetadata, ...]]] = []
        for block in blocks:
            metadata = extract_path_metadata(block)
            records.append((block, metadata))
            for item in metadata:
                leaf_tokens = semantic_tokens(item.leaf, rules)
                if not leaf_tokens or len(leaf_tokens) < rules.min_tokens:
                    continue
                for scope_segment in item.scope_segments:
                    identity = normalize_identifier(scope_segment)
                    if not identity:
                        continue
                    scope_sources.setdefault(identity, set()).add(leaf_tokens)
        index = cls()
        index._scope_leaf_tokens = {
            identity: frozenset(token_sets)
            for identity, token_sets in scope_sources.items()
        }
        index._records = tuple(records)
        return index

    def resolve(
        self,
        *,
        evidence_texts: Iterable[str],
        devices: Iterable[str],
        rules: IdentityRules,
        min_member_matches: int,
    ) -> MessageScopeSelection | None:
        # 1. Exact normalized scope identity must be present in the evidence.
        evidence_identities: set[str] = set()
        for text in evidence_texts or ():
            if not isinstance(text, str) or not text:
                continue
            for candidate in extract_identifier_candidates(text):
                normalized = normalize_identifier(candidate)
                if normalized:
                    evidence_identities.add(normalized)
        if not evidence_identities or not self._scope_leaf_tokens:
            return None
        matched_scope_identities = tuple(
            sorted(evidence_identities.intersection(self._scope_leaf_tokens))
        )
        if not matched_scope_identities:
            return None
        source_leaf_tokens: set[frozenset[str]] = set()
        for identity in matched_scope_identities:
            source_leaf_tokens.update(self._scope_leaf_tokens[identity])
        if not source_leaf_tokens:
            return None

        # 2. Valid device anchors: multi-token, or one token of length >= 4.
        anchors: list[tuple[str, ...]] = []
        seen_anchors: set[tuple[str, ...]] = set()
        for device in devices or ():
            tokens = identifier_tokens(device)
            if len(tokens) < 2 and not (
                len(tokens) == 1 and len(tokens[0]) >= 4
            ):
                continue
            if tokens in seen_anchors:
                continue
            seen_anchors.add(tokens)
            anchors.append(tokens)
        if not anchors:
            return None

        # 3. Group anchor-matched paths by normalized last scope segment.
        groups: dict[str, _GroupState] = {}
        for block, metadata in self._records:
            block_id = _block_identity(block)
            for item in metadata:
                group_key = normalize_identifier(item.scope_segments[-1])
                if not group_key:
                    continue
                # Root is deliberately excluded from anchor matching text.
                path_tokens = identifier_tokens(
                    " ".join((*item.scope_segments, item.leaf))
                )
                matched_here = tuple(
                    anchor
                    for anchor in anchors
                    if _contains_contiguous(path_tokens, anchor)
                )
                if not matched_here:
                    continue
                state = groups.get(group_key)
                if state is None:
                    state = _GroupState()
                    groups[group_key] = state
                if block_id not in state.blocks:
                    state.blocks[block_id] = block
                state.candidate_leaf_tokens.setdefault(block_id, set()).add(
                    semantic_tokens(item.leaf, rules)
                )
                state.matched_anchors.update(matched_here)

        ranked: list[tuple[tuple[int, int], str, _GroupState]] = []
        for group_key, state in groups.items():
            member_matches = 0
            for block_id in state.blocks:
                candidates = state.candidate_leaf_tokens.get(block_id, ())
                if any(
                    source <= candidate
                    for candidate in candidates
                    for source in source_leaf_tokens
                ):
                    member_matches += 1
            if member_matches < min_member_matches:
                continue
            rank = (member_matches, len(state.matched_anchors))
            ranked.append((rank, group_key, state))
        if not ranked:
            return None

        # 4. Unique highest (member_matches, matched_anchor_count) wins.
        best_rank = max(rank for rank, _, _ in ranked)
        winners = [entry for entry in ranked if entry[0] == best_rank]
        if len(winners) != 1:
            return None
        _, group_key, state = winners[0]
        return MessageScopeSelection(
            matched_scope_identities=matched_scope_identities,
            group_key=group_key,
            blocks=tuple(state.blocks.values()),
        )

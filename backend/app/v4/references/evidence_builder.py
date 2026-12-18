# -*- coding: utf-8 -*-
"""Stable row/group keys and response item builders."""
from __future__ import annotations

from typing import Any

from .models import EvidenceItem, GroupItem, ResultItem


def row_key_for_excel(doc_id: str, sheet: str, row: int) -> str:
    return f"{doc_id}/{sheet}/{row}"


def row_key_for_word(doc_id: str, block_id: str, row: int) -> str:
    container = str(block_id or "")
    prefix = f"{doc_id}:"
    if container.startswith(prefix):
        container = container[len(prefix):]
    return f"{doc_id}/{container}/{row}"


def group_id(req_key: str, index: int) -> str:
    return f"{req_key}/g{index}"


def make_evidence(
    *,
    evidence_id: str,
    ref_id: str,
    row_key: str,
    identity: dict[str, Any],
    chain: list[dict[str, Any]],
    assertions: list[dict[str, Any]],
) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=evidence_id,
        ref_id=ref_id,
        row_key=row_key,
        identity=dict(identity),
        chain=list(chain),
        assertions=list(assertions),
    )


def make_group(
    *,
    req_key: str,
    index: int,
    row_keys: list[str],
    evidence_ids: list[str],
    match_text: str,
) -> GroupItem:
    return GroupItem(
        group_id=group_id(req_key, index),
        row_keys=list(row_keys),
        evidence_ids=list(evidence_ids),
        match_text=match_text,
    )


def assemble_result(
    *,
    req_key: str,
    hlr_id: str,
    status: str,
    critical_unresolved: bool,
    refs: list[Any],
    expected_row_keys: list[str],
    evidence: list[EvidenceItem],
    groups: list[GroupItem],
    duplicate_rows: list[dict] | None = None,
) -> ResultItem:
    return ResultItem(
        req_key=req_key,
        hlr_id=hlr_id,
        status=status,
        critical_unresolved=critical_unresolved,
        refs=list(refs),
        expected_row_keys=list(expected_row_keys),
        evidence=list(evidence),
        groups=list(groups),
        duplicate_rows=list(duplicate_rows or []),
    )

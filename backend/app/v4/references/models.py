# -*- coding: utf-8 -*-
"""Internal dataclasses for the reference resolution bundle/response.

At the service boundary everything is a plain JSON-serializable ``dict`` so
role B never imports these classes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class BundleInvalid(ValueError):
    """Raised when a bundle is missing/incompatible."""


@dataclass
class DocumentInfo:
    doc_id: str
    role: str  # "main" | "attachment"
    name: str
    format: str = ""
    version: str = ""
    summary: str = ""
    status: str = "ok"  # "ok" | "unsupported" | "unreadable"
    model_allowed: bool = True
    report_allowed: bool = True
    sha256: str = ""
    reason_code: str = ""
    sheets: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "doc_id": self.doc_id,
            "role": self.role,
            "name": self.name,
            "format": self.format,
            "version": self.version,
            "summary": self.summary,
            "status": self.status,
            "model_allowed": self.model_allowed,
            "report_allowed": self.report_allowed,
            "sha256": self.sha256,
        }
        if self.reason_code:
            out["reason_code"] = self.reason_code
        if self.sheets:
            out["sheets"] = self.sheets
        return out


@dataclass
class AnchorRecord:
    req_key: str
    hlr_id: str
    ordinal: int
    raw_content: str
    locator: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "req_key": self.req_key,
            "hlr_id": self.hlr_id,
            "ordinal": self.ordinal,
            "raw_content": self.raw_content,
            "locator": self.locator,
        }


@dataclass
class DetectedReference:
    ref_id: str
    quote: str
    kind: str
    role: str
    target_hints: dict[str, Any] = field(default_factory=dict)
    span: tuple[int, int] | None = None
    raw_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ref_id": self.ref_id,
            "quote": self.quote,
            "kind": self.kind,
            "role": self.role,
            "target_hints": dict(self.target_hints),
        }
        if self.span is not None:
            out["span"] = list(self.span)
        if self.raw_text:
            out["raw_text"] = self.raw_text
        return out


@dataclass
class RefResult:
    ref_id: str
    quote: str
    role: str
    status: str
    scope: list[str] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    reason_code: str = ""
    missing: dict[str, Any] | None = None
    inherited_from: dict[str, Any] | None = None
    inherited_rows: list[dict[str, Any]] = field(default_factory=list)
    # ADR-014 single-table inherited evidence sidecars (optional, backward
    # compatible).  ``inherited_matching_rows`` is the untouched legacy
    # strict-extractor baseline used only by the D1 matching projection.
    inherited_matching_rows: list[dict[str, Any]] | None = None
    inherited_unmatched: list[dict[str, Any]] = field(default_factory=list)
    inherited_diagnostics: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ref_id": self.ref_id,
            "quote": self.quote,
            "role": self.role,
            "status": self.status,
            "scope": list(self.scope),
            "candidates": list(self.candidates),
            "reason": self.reason,
            "evidence_ids": list(self.evidence_ids),
        }
        if self.reason_code:
            out["reason_code"] = self.reason_code
        if self.missing:
            out["missing"] = self.missing
        if self.inherited_from is not None:
            out["inherited_from"] = dict(self.inherited_from)
        if self.inherited_rows:
            out["inherited_rows"] = [dict(row) for row in self.inherited_rows]
        if self.inherited_from is not None:
            # Inherited refs always state the legacy baseline explicitly, even
            # when it is empty, so readers never fall back to the new full
            # ``inherited_rows`` for matching.  Non-inherited refs never emit
            # any of these keys.
            out["inherited_matching_rows"] = [
                dict(row) for row in (self.inherited_matching_rows or [])
            ]
            if self.inherited_unmatched:
                out["inherited_unmatched"] = [
                    dict(item) for item in self.inherited_unmatched
                ]
            if self.inherited_diagnostics:
                out["inherited_diagnostics"] = [
                    dict(item) for item in self.inherited_diagnostics
                ]
        return out


@dataclass
class EvidenceItem:
    evidence_id: str
    ref_id: str
    row_key: str
    identity: dict[str, Any] = field(default_factory=dict)
    chain: list[dict[str, Any]] = field(default_factory=list)
    assertions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "ref_id": self.ref_id,
            "row_key": self.row_key,
            "identity": self.identity,
            "chain": self.chain,
            "assertions": self.assertions,
        }


@dataclass
class GroupItem:
    group_id: str
    row_keys: list[str]
    evidence_ids: list[str]
    match_text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "row_keys": list(self.row_keys),
            "evidence_ids": list(self.evidence_ids),
            "match_text": self.match_text,
        }


@dataclass
class ResultItem:
    req_key: str
    hlr_id: str
    status: str
    critical_unresolved: bool
    refs: list[RefResult] = field(default_factory=list)
    expected_row_keys: list[str] = field(default_factory=list)
    evidence: list[EvidenceItem] = field(default_factory=list)
    groups: list[GroupItem] = field(default_factory=list)
    duplicate_rows: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "req_key": self.req_key,
            "hlr_id": self.hlr_id,
            "status": self.status,
            "critical_unresolved": self.critical_unresolved,
            "refs": [r.to_dict() for r in self.refs],
            "expected_row_keys": list(self.expected_row_keys),
            "evidence": [e.to_dict() for e in self.evidence],
            "groups": [g.to_dict() for g in self.groups],
        }
        if self.duplicate_rows:
            out["duplicate_rows"] = list(self.duplicate_rows)
        return out

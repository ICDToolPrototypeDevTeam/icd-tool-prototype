# -*- coding: utf-8 -*-
"""P0 reference resolver: deterministic target/scope/evidence resolution."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from . import SCHEMA_VERSION
from .detection import classify_role, clean_sheet_hint, detect_references
from .evidence_builder import (
    assemble_result,
    group_id,
    row_key_for_excel,
    row_key_for_word,
)
from .locator_index import LocatorIndex, TargetCandidate
from .models import (
    DetectedReference,
    EvidenceItem,
    GroupItem,
    RefResult,
    ResultItem,
)
from .options import ReferenceOptions
from .scope import (
    ColumnSelection,
    Entities,
    build_identity,
    build_row_assertions,
    clip_sheet_region,
    detect_unmapped_attribute_terms,
    extract_attribute_scope,
    extract_entities,
    format_match_text,
    select_columns,
    select_rows,
    unknown_selected_attributes,
)

if TYPE_CHECKING:
    from .section_inheritance import DeclarationTarget, ScopeBindings, SectionSlot

_INHERITED_REASON = "继承自同章节前序非规范性引用：仅用于辅助核对，不参与判定。"


@dataclass
class _RefOutcome:
    ref: RefResult
    evidence: list[EvidenceItem] = field(default_factory=list)
    groups: list[GroupItem] = field(default_factory=list)
    expected_row_keys: list[str] = field(default_factory=list)
    target_block: dict | None = None
    det: DetectedReference | None = None
    target_tables: list[dict] = field(default_factory=list)


@dataclass
class _ExplicitPass:
    result: ResultItem
    own_detections: list[DetectedReference]
    outcomes: list[_RefOutcome]


class Resolver:
    def __init__(
        self,
        *,
        hlr_out,
        bundle: dict,
        options: ReferenceOptions,
        invoke: Callable[..., dict] | None,
        check_cancel: Callable[[], None],
    ) -> None:
        self.hlr_out = hlr_out
        self.bundle = bundle
        self.options = options
        self.invoke = invoke
        self.check_cancel = check_cancel
        self.index = LocatorIndex.from_bundle(bundle, hlr_out)
        self._anchors = list(bundle.get("anchors") or [])
        self._warnings: list[dict] = []

    # ------------------------------------------------------------------
    # public
    # ------------------------------------------------------------------
    def resolve_all(self) -> dict:
        results: list[dict] = []
        reqs = list(getattr(self.hlr_out, "requirements", []) or [])
        if not self.options.enabled:
            for idx, req in enumerate(reqs):
                results.append(
                    ResultItem(
                        req_key=f"main:{idx}",
                        hlr_id=getattr(req, "requirement_id", ""),
                        status="none",
                        critical_unresolved=False,
                    ).to_dict()
                )
            return {
                "schema_version": SCHEMA_VERSION,
                "results": results,
                "warnings": self._warnings,
            }
        if not (self.options.enable_rule_detection and self.options.cross_document):
            # Without rule detection or cross-document resolution the second
            # pass has no eligible declarations; keep the first pass verbatim.
            for idx, req in enumerate(reqs):
                self.check_cancel()
                result = self._explicit_pass(idx, req).result
                results.append(result.to_dict())
            return {
                "schema_version": SCHEMA_VERSION,
                "results": results,
                "warnings": self._warnings,
            }

        # Second pass: forward-only section-total reference inheritance.
        # ``resolve_all`` is the only entrypoint that constructs bindings; the
        # resolver stays dormant when rule detection or cross-doc is disabled.
        from .section_inheritance import (
            ScopeBindings,
            build_section_slots,
            collect_declaration_bindings,
        )

        slots = build_section_slots(reqs, self._anchors, self.bundle)
        state = ScopeBindings("")
        readable_doc_ids = {
            str(doc.get("doc_id"))
            for doc in (self.bundle.get("documents") or [])
            if isinstance(doc, dict)
            and doc.get("role") != "main"
            and doc.get("status") in (None, "ok")
            and doc.get("doc_id")
        }
        for idx, req in enumerate(reqs):
            self.check_cancel()
            explicit = self._explicit_pass(idx, req)
            result = explicit.result
            slot = slots[idx]
            raw_content = self._requirement_raw_content(idx, req)
            if slot.opens_scope:
                # A new physical scope or sentence-initial scope opener clears
                # the old bindings even when its declaration later fails.
                state.reset(slot.scope_id)
            if not explicit.own_detections and slot.inheritable:
                self._append_inherited_refs(
                    idx=idx,
                    req=req,
                    slot=slot,
                    state=state,
                    result=result,
                    raw_content=raw_content,
                )
            if slot.inline_opener and slot.inheritable:
                declarations = self._declaration_targets(explicit.outcomes)
                if declarations:
                    bindings = collect_declaration_bindings(
                        slot=slot,
                        text=raw_content,
                        detections=explicit.own_detections,
                        declarations=declarations,
                        readable_doc_ids=readable_doc_ids,
                    )
                    for binding in bindings:
                        state.add(binding)
            results.append(result.to_dict())
        return {
            "schema_version": SCHEMA_VERSION,
            "results": results,
            "warnings": self._warnings,
        }

    # ------------------------------------------------------------------
    # per requirement
    # ------------------------------------------------------------------
    def _requirement_raw_content(self, idx: int, req) -> str:
        anchor = self._anchors[idx] if idx < len(self._anchors) else None
        return (
            str(anchor.get("raw_content"))
            if anchor and anchor.get("raw_content") is not None
            else str(getattr(req, "content", "") or "")
        )

    def _explicit_pass(self, idx: int, req) -> _ExplicitPass:
        req_key = f"main:{idx}"
        hlr_id = getattr(req, "requirement_id", "")
        anchor = self._anchors[idx] if idx < len(self._anchors) else None
        raw_content = self._requirement_raw_content(idx, req)
        anchor_locator = dict(anchor.get("locator") or {}) if anchor else {}
        if not self.options.enable_rule_detection:
            return _ExplicitPass(
                result=assemble_result(
                    req_key=req_key,
                    hlr_id=hlr_id,
                    status="none",
                    critical_unresolved=False,
                    refs=[],
                    expected_row_keys=[],
                    evidence=[],
                    groups=[],
                ),
                own_detections=[],
                outcomes=[],
            )
        detections = detect_references(
            raw_content,
            list(getattr(self.hlr_out, "glossary", []) or []),
            self.options,
            context=self.index.documents,
        )
        detections.extend(self._anchor_link_detections(anchor_locator, raw_content))
        # Snapshot before any option filtering / dedupe: any own detection
        # suppresses inheritance for the whole requirement.
        own_detections = list(detections)
        if not detections:
            return _ExplicitPass(
                result=assemble_result(
                    req_key=req_key,
                    hlr_id=hlr_id,
                    status="none",
                    critical_unresolved=False,
                    refs=[],
                    expected_row_keys=[],
                    evidence=[],
                    groups=[],
                ),
                own_detections=own_detections,
                outcomes=[],
            )

        same_doc_kinds = {
            "relative_table", "table_number", "section", "appendix",
            "literature", "requirement_id", "bookmark",
        }
        cross_doc_kinds = {"file_alias", "sheet_ref", "cell_range"}
        if not self.options.same_document:
            detections = [d for d in detections if d.kind not in same_doc_kinds]
        if not self.options.cross_document:
            detections = [d for d in detections if d.kind not in cross_doc_kinds]

        entities = extract_entities(raw_content)
        attribute_scope = extract_attribute_scope(raw_content)
        unmapped = detect_unmapped_attribute_terms(raw_content, attribute_scope)

        # A sheet reference followed by a concrete cell range is covered by the
        # more specific cell_range reference; avoid duplicate evidence/groups.
        if any(d.kind == "cell_range" for d in detections):
            detections = [d for d in detections if d.kind != "sheet_ref"]
        if not detections:
            return _ExplicitPass(
                result=assemble_result(
                    req_key=req_key,
                    hlr_id=hlr_id,
                    status="none",
                    critical_unresolved=False,
                    refs=[],
                    expected_row_keys=[],
                    evidence=[],
                    groups=[],
                ),
                own_detections=own_detections,
                outcomes=[],
            )

        outcomes: list[_RefOutcome] = []
        evidence_counter = 0
        for det in detections:
            self.check_cancel()
            outcome, evidence_counter = self._resolve_detected(
                det=det,
                anchor_locator=anchor_locator,
                raw_content=raw_content,
                entities=entities,
                attribute_scope=attribute_scope,
                unmapped=unmapped,
                evidence_counter=evidence_counter,
                req_key=req_key,
            )
            outcomes.append(outcome)

        self._apply_structure_text_conflict(outcomes)

        # Evidence/groups/expected keys come from confirmed normative refs and
        # from explanatory refs that target a concrete table (auxiliary evidence;
        # result-level status/critical still only aggregate normative refs).
        # Dedupe by physical row_key and rebuild groups globally per requirement.
        all_evidence: list[EvidenceItem] = []
        kept_by_row: dict[str, EvidenceItem] = {}
        row_to_evidence_id: dict[str, str] = {}
        expected_keys: list[str] = []
        for outcome in outcomes:
            if outcome.ref.role not in ("normative", "explanatory"):
                continue
            if outcome.ref.status not in ("resolved", "partial"):
                continue
            new_ids: list[str] = []
            for ev in outcome.evidence:
                if ev.row_key in kept_by_row:
                    existing = kept_by_row[ev.row_key]
                    seen_keys = {
                        (
                            a.get("attribute"),
                            a.get("raw_value"),
                            a.get("unit"),
                            str(a.get("locator")),
                        )
                        for a in existing.assertions
                    }
                    for a in ev.assertions:
                        key = (
                            a.get("attribute"),
                            a.get("raw_value"),
                            a.get("unit"),
                            str(a.get("locator")),
                        )
                        if key not in seen_keys:
                            existing.assertions.append(a)
                            seen_keys.add(key)
                    for loc in ev.chain:
                        if loc not in existing.chain:
                            existing.chain.append(loc)
                    eid = existing.evidence_id
                else:
                    kept_by_row[ev.row_key] = ev
                    all_evidence.append(ev)
                    eid = ev.evidence_id
                row_to_evidence_id[ev.row_key] = eid
                if eid not in new_ids:
                    new_ids.append(eid)
            outcome.ref.evidence_ids = new_ids
            for key in outcome.expected_row_keys:
                if key not in expected_keys:
                    expected_keys.append(key)

        # Rebuild groups globally with unique group_id per requirement.
        groups: list[GroupItem] = []
        group_index_by_key: dict[tuple, int] = {}
        group_row_keys: dict[int, list[str]] = {}
        group_evidence_ids: dict[int, list[str]] = {}
        group_texts: dict[int, list[str]] = {}
        for ev in all_evidence:
            key = tuple(sorted((k, str(v)) for k, v in ev.identity.items()))
            if key not in group_index_by_key:
                gidx = len(group_index_by_key) + 1
                group_index_by_key[key] = gidx
                group_row_keys[gidx] = []
                group_evidence_ids[gidx] = []
                group_texts[gidx] = []
            gidx = group_index_by_key[key]
            if ev.row_key not in group_row_keys[gidx]:
                group_row_keys[gidx].append(ev.row_key)
            group_evidence_ids[gidx].append(ev.evidence_id)
            group_texts[gidx].append(format_match_text(ev.identity, ev.assertions))
        for gidx in sorted(group_index_by_key.values()):
            groups.append(
                GroupItem(
                    group_id=group_id(req_key, gidx),
                    row_keys=group_row_keys[gidx],
                    evidence_ids=group_evidence_ids[gidx],
                    match_text="\n".join(t for t in group_texts[gidx] if t),
                )
            )

        status, critical = self._aggregate_status(outcomes)
        refs = [o.ref for o in outcomes]
        return _ExplicitPass(
            result=assemble_result(
                req_key=req_key,
                hlr_id=hlr_id,
                status=status,
                critical_unresolved=critical,
                refs=refs,
                expected_row_keys=expected_keys,
                evidence=all_evidence,
                groups=groups,
            ),
            own_detections=own_detections,
            outcomes=outcomes,
        )

    @staticmethod
    def _declaration_targets(
        outcomes: list[_RefOutcome],
    ) -> list[DeclarationTarget]:
        """Build declaration targets from concrete, uniquely located tables.

        Only called when the method/section slot is a qualified opener; the
        pure collector re-validates role, status, document readability, pairing
        and same-identity conflicts.
        """
        from .section_inheritance import DeclarationTarget

        targets: list[DeclarationTarget] = []
        for outcome in outcomes:
            det = outcome.det
            if det is None:
                continue
            if det.kind in {"cell_range", "bookmark"}:
                continue
            if det.kind == "file_alias" and not str(
                (det.target_hints or {}).get("table_title") or ""
            ).strip():
                # Document-level score without a stated table is not a
                # declaration of one concrete table.
                continue
            if len(outcome.target_tables) != 1:
                continue
            block = outcome.target_tables[0]
            if not isinstance(block, dict):
                continue
            if block.get("kind") not in {"table", "sheet_region"}:
                continue
            doc_id = str(block.get("doc_id") or "")
            block_id = str(block.get("block_id") or "")
            if not doc_id or not block_id:
                continue
            targets.append(
                DeclarationTarget(
                    ref_id=outcome.ref.ref_id,
                    role=outcome.ref.role,
                    status=outcome.ref.status,
                    target_doc_id=doc_id,
                    target_block_id=block_id,
                    target_locator=dict(block.get("locator") or {}),
                    concrete_table=True,
                )
            )
        return targets

    def _append_inherited_refs(
        self,
        *,
        idx: int,
        req,
        slot: SectionSlot,
        state: ScopeBindings,
        result: ResultItem,
        raw_content: str | None = None,
    ) -> None:
        """Append sidecar-only inherited refs; canonical fields stay untouched."""
        from .inherited_evidence import (
            extract_inherited_evidence as extract_full_inherited_evidence,
        )
        from .inherited_scope import (
            extract_inherited_evidence as extract_matching_inherited_evidence,
        )
        from .section_inheritance import extract_subject_mentions

        if raw_content is None:
            raw_content = self._requirement_raw_content(idx, req)
        # Computed once per child requirement, never from the parent quote or
        # parent evidence.
        attribute_scope = extract_attribute_scope(raw_content)
        unmapped = detect_unmapped_attribute_terms(raw_content, attribute_scope)
        seen_keys: set[tuple[str, str]] = set()
        seen_targets: set[tuple[str, str, str]] = set()
        number = 0
        for mention in extract_subject_mentions(raw_content):
            key = (mention.subject.core, mention.subject.direction)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            bindings = state.match(mention.subject)
            if len(bindings) != 1:
                continue
            binding = bindings[0]
            target_key = (
                str(binding.source_ref_id),
                str(binding.target_doc_id),
                str(binding.target_block_id),
            )
            if target_key in seen_targets:
                continue
            # Only a concrete block already present in the locator index is a
            # valid evidence source; a missing target emits no inherited item.
            block = self.index.blocks_by_id.get(str(binding.target_block_id))
            if not isinstance(block, dict) or not block:
                continue
            effective_subject = (
                mention.subject
                if mention.subject.direction
                else binding.subject
            )
            # Two independent extractions over the same table block: the
            # legacy strict extractor is kept verbatim as the matching
            # baseline (``inherited_matching_rows``); the new strategy yields
            # the full multi-row / all-column evidence for judge and report.
            matching = extract_matching_inherited_evidence(
                block=block,
                text=raw_content,
                subject=effective_subject,
                attribute_scope=attribute_scope,
                unmapped_attributes=unmapped,
            )
            evidence = extract_full_inherited_evidence(
                block=block,
                text=raw_content,
                subject=effective_subject,
                attribute_scope=attribute_scope,
                unmapped_attributes=unmapped,
            )
            number += 1
            result.refs.append(
                RefResult(
                    ref_id=f"RI{number}",
                    quote=raw_content,
                    role=binding.role,
                    status="resolved",
                    scope=list(attribute_scope),
                    candidates=[dict(binding.target_locator)],
                    reason=_INHERITED_REASON,
                    evidence_ids=[],
                    reason_code=evidence.reason_code,
                    inherited_from={
                        "source_req_key": binding.source_req_key,
                        "source_hlr_id": binding.source_hlr_id,
                        "source_ref_id": binding.source_ref_id,
                        "subject": binding.subject_display,
                        "direction": effective_subject.direction,
                    },
                    inherited_rows=list(evidence.rows),
                    inherited_matching_rows=list(matching.rows),
                    inherited_unmatched=list(evidence.unmatched_items),
                    inherited_diagnostics=list(evidence.diagnostics),
                )
            )
            seen_targets.add(target_key)

    def _anchor_link_detections(
        self, anchor_locator: dict, raw_content: str
    ) -> list[DetectedReference]:
        block_id = (
            anchor_locator.get("table_block_id")
            or anchor_locator.get("block_id")
        )
        block = self.index.blocks_by_id.get(str(block_id)) if block_id else None
        if not block:
            return []
        out: list[DetectedReference] = []
        seen: set[tuple[str, str]] = set()
        role = classify_role(raw_content) if raw_content else "referential"
        link_index = 0
        for link in block.get("links") or []:
            kind = str(link.get("kind") or "")
            target = str(link.get("target") or "")
            anchor = str(link.get("anchor") or "")
            location = str(link.get("location") or "")
            if not kind and (target or location):
                kind = "hyperlink"
            if kind in ("ref", "hyperlink"):
                bookmark = anchor or (target if kind == "ref" else "")
                key = ("bookmark", bookmark)
                if bookmark and key not in seen:
                    seen.add(key)
                    link_index += 1
                    out.append(
                        DetectedReference(
                            ref_id=f"RL{link_index}",
                            quote=raw_content,
                            kind="bookmark",
                            role=role,
                            target_hints={"bookmark": bookmark},
                            raw_text=raw_content,
                        )
                    )
            if kind == "hyperlink":
                m = re.search(
                    r"(?:'([^']+)'|([^'!\s]+))!([A-Za-z]+\d+)",
                    location or target,
                )
                if m:
                    sheet_name = (m.group(1) or m.group(2) or "").strip()
                    cell = m.group(3)
                    key = ("cell_range", f"{sheet_name}:{cell}")
                    if key not in seen:
                        seen.add(key)
                        link_index += 1
                        out.append(
                            DetectedReference(
                                ref_id=f"RL{link_index}",
                                quote=raw_content,
                                kind="cell_range",
                                role=role,
                                target_hints={
                                    "sheet": sheet_name,
                                    "cell_range": cell,
                                },
                                raw_text=raw_content,
                            )
                        )
        return out

    def _apply_structure_text_conflict(self, outcomes: list[_RefOutcome]) -> None:
        rel = next(
            (o for o in outcomes if o.det and o.det.kind == "relative_table"), None
        )
        num = next(
            (o for o in outcomes if o.det and o.det.kind == "table_number"), None
        )
        if rel is None or num is None or not rel.target_block:
            return
        actual = str(rel.target_block.get("table_number") or "").strip()
        stated = str(num.det.target_hints.get("table_number") or "").strip()
        if not actual or not stated or actual == stated:
            return
        loc = rel.target_block.get("locator") or {}
        candidates = [dict(loc)]
        for cand in num.ref.candidates:
            if cand not in candidates:
                candidates.append(cand)
        reason = f"结构与文字冲突：文中写表 {stated}，相对位置定位到表 {actual}。"
        for outcome in (rel, num):
            outcome.ref.status = "conflict"
            outcome.ref.reason_code = "CONFLICT_STRUCTURE_TEXT"
            outcome.ref.reason = reason
            outcome.ref.candidates = list(candidates)
            outcome.ref.evidence_ids = []
            outcome.evidence = []
            outcome.groups = []
            outcome.expected_row_keys = []

    def _aggregate_status(self, outcomes: list[_RefOutcome]) -> tuple[str, bool]:
        if not outcomes:
            return "none", False
        normative = [o for o in outcomes if o.ref.role == "normative"]
        if not normative:
            return "none", False
        statuses = [o.ref.status for o in normative]
        evidence_outs = [o for o in normative if o.evidence]
        if any(s == "conflict" for s in statuses):
            status = "conflict"
        elif all(s == "resolved" for s in statuses):
            status = "resolved"
        elif any(s == "partial" for s in statuses) or evidence_outs:
            status = "partial"
        else:
            status = "missing"
            for candidate in ("conflict", "missing", "ambiguous", "unsupported"):
                if candidate in statuses:
                    status = candidate
                    break
        resolved_blocks: dict[int, set[str]] = {}
        for o in normative:
            if o.ref.status == "resolved" and o.evidence and o.target_block is not None:
                resolved_blocks.setdefault(id(o.target_block), set()).update(o.ref.scope or [])
        critical = False
        for o in normative:
            if o.ref.status == "resolved":
                continue
            scope = set(o.ref.scope or [])
            if (
                o.ref.status == "partial"
                and o.target_block is not None
                and id(o.target_block) in resolved_blocks
                and scope
                and scope <= resolved_blocks[id(o.target_block)]
            ):
                # Covered by confirmed evidence from the same target block.
                continue
            critical = True
            break
        return status, critical

    # ------------------------------------------------------------------
    # resolve one detected reference
    # ------------------------------------------------------------------
    def _resolve_detected(
        self,
        *,
        det: DetectedReference,
        anchor_locator: dict,
        raw_content: str,
        entities: Entities,
        attribute_scope: list[str],
        unmapped: list[str],
        evidence_counter: int,
        req_key: str,
    ) -> tuple[_RefOutcome, int]:
        role = det.role
        normative = role == "normative"
        target_candidates, missing_reason_code, unsupported_candidates = self._locate(det, anchor_locator, raw_content, entities, attribute_scope)
        if unsupported_candidates:
            ref = RefResult(
                ref_id=det.ref_id,
                quote=det.quote,
                role=role,
                status="unsupported",
                scope=list(attribute_scope),
                candidates=unsupported_candidates,
                reason="引用目标格式不支持解析。",
                reason_code="UNSUPPORTED_FORMAT",
            )
            return _RefOutcome(ref=ref, det=det), evidence_counter
        if not target_candidates:
            ref = RefResult(
                ref_id=det.ref_id,
                quote=det.quote,
                role=role,
                status="missing",
                scope=list(attribute_scope),
                candidates=[],
                reason=missing_reason_code or "未找到被引用内容。",
                reason_code=missing_reason_code or "MISSING_TARGET_CONTENT",
            )
            return _RefOutcome(ref=ref, det=det), evidence_counter
        if len(target_candidates) > 1:
            candidates = [self._candidate_locator(c) for c in target_candidates]
            ref = RefResult(
                ref_id=det.ref_id,
                quote=det.quote,
                role=role,
                status="ambiguous",
                scope=list(attribute_scope),
                candidates=candidates,
                reason="存在多个合理候选，无法唯一消歧。",
                reason_code="AMBIGUOUS_MULTIPLE_CANDIDATES",
            )
            return _RefOutcome(ref=ref, det=det), evidence_counter

        target = target_candidates[0]
        # Locate table blocks in the target.
        table_blocks = self._target_table_blocks(target)
        if det.kind == "cell_range" and target.extra.get("cell_range"):
            table_blocks = [
                clip_sheet_region(b, target.extra["cell_range"])
                for b in table_blocks
            ]
        if not normative:
            # Explanatory table references carry auxiliary evidence for the
            # report/matching context; non-table explanatory refs (paragraphs,
            # headings, document-level refs) keep the previous locate-only shape.
            if role != "explanatory" or not table_blocks:
                ref = RefResult(
                    ref_id=det.ref_id,
                    quote=det.quote,
                    role=role,
                    status="resolved",
                    scope=list(attribute_scope),
                    candidates=[self._candidate_locator(target)],
                    reason="非规范性引用目标已定位，仅作辅助/参考。",
                    reason_code="RESOLVED_NON_NORMATIVE",
                )
                return (
                    _RefOutcome(
                        ref=ref,
                        det=det,
                        target_block=target.block,
                        target_tables=list(table_blocks),
                    ),
                    evidence_counter,
                )
        if not table_blocks and target.block and target.block.get("kind") in ("paragraph", "heading"):
            return self._resolve_text_target(
                det=det,
                target=target,
                raw_content=raw_content,
                entities=entities,
                attribute_scope=attribute_scope,
                evidence_counter=evidence_counter,
                role=role,
            )
        if not table_blocks:
            ref = RefResult(
                ref_id=det.ref_id,
                quote=det.quote,
                role=role,
                status="partial",
                scope=list(attribute_scope),
                candidates=[self._candidate_locator(target)],
                reason="目标已定位但未包含可取值的表格内容。",
                reason_code="TARGET_NOT_TABULAR",
                missing={"attributes": list(attribute_scope)},
            )
            return (
                _RefOutcome(
                    ref=ref,
                    det=det,
                    target_block=target.block,
                    target_tables=list(table_blocks),
                ),
                evidence_counter,
            )

        evidence: list[EvidenceItem] = []
        expected_keys: list[str] = []
        all_candidates: list[dict] = []
        missing_attrs: list[str] = []
        unknown_attrs: list[str] = []
        missing_rows = False
        selected_attr_names: list[str] = []
        unmapped_only = bool(unmapped) and not attribute_scope
        for block in table_blocks:
            doc_id = str(block.get("doc_id") or target.doc_id)
            selection = select_rows(block, entities)
            if unmapped_only:
                columns = ColumnSelection(
                    columns=[],
                    missing_attributes=[],
                    unmapped_attributes=list(unmapped),
                )
            else:
                columns = select_columns(block, attribute_scope, unmapped=unmapped)
            missing_attrs.extend(columns.missing_attributes)
            for col in columns.columns:
                if col["attribute"] not in selected_attr_names:
                    selected_attr_names.append(col["attribute"])
            if not selection.rows:
                missing_rows = True
                continue
            for row in selection.rows:
                if row.row_key in expected_keys:
                    continue
                assertions = build_row_assertions(block, row, columns, doc_id)
                unknown_here = unknown_selected_attributes(block, row, columns, doc_id)
                for attr in unknown_here:
                    if attr not in unknown_attrs:
                        unknown_attrs.append(attr)
                if not assertions:
                    continue
                expected_keys.append(row.row_key)
                evidence_counter += 1
                eid = f"E{evidence_counter}"
                identity = row.identity or build_identity(block, row, entities)
                locators: list[dict] = []
                for a in assertions:
                    if a["locator"] not in locators:
                        locators.append(a["locator"])
                evidence.append(
                    EvidenceItem(
                        evidence_id=eid,
                        ref_id=det.ref_id,
                        row_key=row.row_key,
                        identity=dict(identity),
                        chain=[dict(loc) for loc in locators],
                        assertions=assertions,
                    )
                )
                for loc in locators:
                    if loc not in all_candidates:
                        all_candidates.append(loc)

        if not evidence and missing_rows:
            ref = RefResult(
                ref_id=det.ref_id,
                quote=det.quote,
                role=role,
                status="missing",
                scope=list(attribute_scope),
                candidates=[self._candidate_locator(target)],
                reason="引用范围内没有匹配的适用数据行。",
                reason_code="MISSING_TARGET_ROWS",
                missing={"rows": True, "attributes": missing_attrs},
            )
            return (
                _RefOutcome(
                    ref=ref,
                    det=det,
                    target_block=target.block,
                    target_tables=list(table_blocks),
                ),
                evidence_counter,
            )

        missing_attrs = list(dict.fromkeys(missing_attrs))
        status = "resolved"
        reason_code = "RESOLVED"
        reason_text = f"已确认引用目标并提取 {len(evidence)} 行证据。"
        missing: dict[str, Any] = {}
        if unmapped_only:
            status = "partial"
            reason_code = "UNMAPPED_ATTRIBUTE"
            reason_text = "属性词未映射到规范字段，未猜列取值。"
            missing["attributes"] = list(unmapped)
        elif missing_attrs or unknown_attrs or unmapped:
            status = "partial"
            reason_code = (
                "PARTIAL_UNKNOWN_VALUE"
                if unknown_attrs and not missing_attrs
                else "PARTIAL_MISSING_ATTRIBUTES"
            )
            reason_text = "仅确认部分属性；缺失/未决范围已记录。"
            combined_missing = list(dict.fromkeys(missing_attrs + unknown_attrs))
            if combined_missing:
                missing["attributes"] = combined_missing
            if unmapped:
                missing["unmapped_attributes"] = list(unmapped)
        elif not evidence:
            status = "partial"
            reason_code = "PARTIAL_NO_ASSERTIONS"
            reason_text = "目标已定位，但未提取到可确认的断言。"
            missing = {"attributes": list(attribute_scope)}

        if not all_candidates:
            all_candidates = [self._candidate_locator(target)]
        scope_out = list(attribute_scope) if attribute_scope else list(selected_attr_names)
        ref = RefResult(
            ref_id=det.ref_id,
            quote=det.quote,
            role=role,
            status=status,
            scope=scope_out,
            candidates=all_candidates,
            reason=reason_text,
            evidence_ids=[e.evidence_id for e in evidence],
            reason_code=reason_code,
            missing=missing or None,
        )
        return (
            _RefOutcome(
                ref=ref,
                evidence=evidence,
                groups=[],
                expected_row_keys=expected_keys,
                target_block=target.block,
                det=det,
                target_tables=list(table_blocks),
            ),
            evidence_counter,
        )

    def _resolve_text_target(
        self,
        *,
        det: DetectedReference,
        target: TargetCandidate,
        raw_content: str,
        entities: Entities,
        attribute_scope: list[str],
        evidence_counter: int,
        role: str,
    ) -> tuple[_RefOutcome, int]:
        block = target.block or {}
        doc_id = str(block.get("doc_id") or target.doc_id)
        assertions = self._extract_text_assertions(
            str(block.get("text") or ""),
            attribute_scope,
            doc_id,
            dict(block.get("locator") or {}),
        )
        if not assertions:
            ref = RefResult(
                ref_id=det.ref_id,
                quote=det.quote,
                role=role,
                status="partial",
                scope=list(attribute_scope),
                candidates=[self._candidate_locator(target)],
                reason="目标已定位但未从文本中提取到可确认属性。",
                reason_code="TARGET_NOT_TABULAR",
                missing={"attributes": list(attribute_scope)},
            )
            return _RefOutcome(ref=ref, det=det, target_block=block), evidence_counter
        evidence_counter += 1
        row_key = row_key_for_word(
            doc_id, str(block.get("block_id") or "paragraph"), 1
        )
        identity: dict[str, Any] = {}
        if entities.signals:
            identity["signal"] = entities.signals[0]
        if entities.channels:
            identity["channel"] = entities.channels[0]
        if entities.direction:
            identity["direction"] = entities.direction
        locators = []
        for a in assertions:
            if a["locator"] not in locators:
                locators.append(a["locator"])
        ev = EvidenceItem(
            evidence_id=f"E{evidence_counter}",
            ref_id=det.ref_id,
            row_key=row_key,
            identity=identity,
            chain=[dict(loc) for loc in locators],
            assertions=assertions,
        )
        ref = RefResult(
            ref_id=det.ref_id,
            quote=det.quote,
            role=role,
            status="resolved",
            scope=list(attribute_scope) or [a["attribute"] for a in assertions],
            candidates=[dict(a["locator"]) for a in assertions],
            reason="已从文本目标提取确认的属性。",
            evidence_ids=[ev.evidence_id],
            reason_code="RESOLVED_TEXT",
        )
        return (
            _RefOutcome(
                ref=ref,
                evidence=[ev],
                groups=[],
                expected_row_keys=[row_key],
                target_block=block,
                det=det,
            ),
            evidence_counter,
        )

    @staticmethod
    def _extract_text_assertions(
        text: str,
        attribute_scope: list[str],
        doc_id: str,
        locator: dict,
    ) -> list[dict]:
        from .scope import ATTR_KEYWORDS

        attrs = list(attribute_scope) if attribute_scope else ["Period", "ParameterSize", "Label"]
        out: list[dict] = []
        for attr in attrs:
            aliases = ATTR_KEYWORDS.get(attr, ())
            for alias in aliases:
                m = re.search(
                    re.escape(alias)
                    + r"[^0-9]{0,12}([0-9]+(?:\.[0-9]+)?)\s*(ms|毫秒|msec|s|秒|bit|比特|位)?",
                    text,
                    re.IGNORECASE,
                )
                if not m:
                    continue
                unit_raw = (m.group(2) or "").strip()
                unit = {
                    "毫秒": "ms", "msec": "ms", "ms": "ms",
                    "秒": "s", "s": "s",
                    "bit": "bit", "比特": "bit", "位": "bit",
                }.get(unit_raw.lower(), unit_raw)
                out.append(
                    {
                        "attribute": attr,
                        "raw_value": m.group(1),
                        "unit": unit,
                        "locator": dict(locator),
                    }
                )
                break
        return out

    # ------------------------------------------------------------------
    # target location helpers
    # ------------------------------------------------------------------
    def _locate(
        self,
        det: DetectedReference,
        anchor_locator: dict,
        raw_content: str,
        entities: Entities,
        attribute_scope: list[str],
    ) -> tuple[list[TargetCandidate], str, list[dict]]:
        hints = det.target_hints or {}
        kind = det.kind
        if kind == "relative_table":
            direction = hints.get("direction", "below")
            return self.index.find_relative(anchor_locator, direction, "main"), "MISSING_TARGET_CONTENT", []
        if kind == "table_number":
            return (
                self.index.find_table_number("main", hints.get("table_number", "")),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "section":
            return (
                self.index.find_section("main", hints.get("section", "")),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "appendix":
            return (
                self.index.find_appendix("main", hints.get("appendix", "")),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "literature":
            return (
                self.index.find_literature("main", hints.get("literature", "")),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "requirement_id":
            return (
                self.index.find_requirement(hints.get("requirement_id", "")),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "bookmark":
            return (
                self.index.find_bookmark("main", hints.get("bookmark", "")),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "table_title":
            title = str(hints.get("table_title") or "")
            main_cands = self.index.find_table_title(title, ["main"])
            if main_cands:
                return main_cands, "MISSING_TARGET_CONTENT", []
            attachment_ids = [
                str(doc.get("doc_id"))
                for doc in self.index.documents
                if doc.get("role") != "main"
                and doc.get("status") in (None, "ok")
            ]
            return (
                self.index.find_table_title(title, attachment_ids),
                "MISSING_TARGET_CONTENT",
                [],
            )
        if kind == "file_alias":
            return self._locate_file_alias(det, raw_content, entities, attribute_scope)
        if kind == "sheet_ref":
            sheet_hint = hints.get("sheet", "")
            cands: list[TargetCandidate] = []
            for doc in self.index.documents:
                doc_id = str(doc.get("doc_id"))
                if doc.get("status") not in (None, "ok"):
                    continue
                blocks = self.index.find_sheet(doc_id, sheet_hint)
                if not blocks:
                    continue
                if len(blocks) > 1:
                    scored = [
                        (self._score_block(b, raw_content, entities, attribute_scope), b)
                        for b in blocks
                    ]
                    max_score = max(s for s, _ in scored)
                    if max_score > 0:
                        blocks = [b for s, b in scored if s == max_score]
                for b in blocks:
                    cands.append(
                        TargetCandidate(
                            doc_id=doc_id,
                            kind="sheet_region",
                            locator=dict(b.get("locator") or {}),
                            blocks=[b],
                            block=b,
                            text=str(b.get("text") or ""),
                        )
                    )
            return cands, "MISSING_TARGET_CONTENT", []
        if kind == "cell_range":
            return self._locate_cell_range(
                hints.get("cell_range", ""), raw_content, hints
            )
        return [], "MISSING_TARGET_CONTENT", []

    def _locate_file_alias(
        self,
        det: DetectedReference,
        raw_content: str,
        entities: Entities,
        attribute_scope: list[str],
    ) -> tuple[list[TargetCandidate], str, list[dict]]:
        hints = det.target_hints or {}
        doc_hint = hints.get("doc_hint", "")
        version = hints.get("version", "")
        docs = self.index.find_file_candidates(
            doc_hint,
            list(getattr(self.hlr_out, "glossary", []) or []),
            version=version,
        )
        if not docs:
            # An explicitly selected unsupported/unreadable attachment is distinguishable.
            for doc in self.index.documents:
                if doc.get("role") == "main":
                    continue
                name = str(doc.get("name") or "").casefold()
                if doc_hint and doc_hint.casefold() in name:
                    if doc.get("status") == "unsupported":
                        return [], "UNSUPPORTED_FORMAT", [{"doc_id": doc.get("doc_id"), "name": doc.get("name")}]
                    if doc.get("status") == "unreadable":
                        return [], "ATTACHMENT_UNREADABLE", []
            return [], "MISSING_TARGET_FILE", []
        if len(docs) > 1:
            return (
                [
                    TargetCandidate(
                        doc_id=str(d.get("doc_id")),
                        kind="document",
                        locator={"doc_id": d.get("doc_id"), "name": d.get("name")},
                        extra={"doc": d},
                    )
                    for d in docs
                ],
                "AMBIGUOUS_MULTIPLE_CANDIDATES",
                [],
            )
        doc = docs[0]
        doc_id = str(doc.get("doc_id"))
        table_title = str(hints.get("table_title") or "").strip()
        if table_title:
            table_candidates = self.index.find_table_title(table_title, [doc_id])
            if not table_candidates:
                return [], "MISSING_TARGET_CONTENT", []
            for candidate in table_candidates:
                candidate.extra["doc"] = doc
            return table_candidates, "MISSING_TARGET_CONTENT", []
        blocks = self._best_blocks_in_doc(
            doc_id, raw_content, entities, attribute_scope, det
        )
        if not blocks:
            return [], "MISSING_TARGET_CONTENT", []
        if len(blocks) > 1 and det.role != "normative":
            # Whole-document explanatory reference without a table/section hint:
            # the document itself is the resolved target, not N ambiguous blocks.
            return (
                [
                    TargetCandidate(
                        doc_id=doc_id,
                        kind="document",
                        locator={
                            "doc_id": doc_id,
                            "name": str(doc.get("name") or ""),
                        },
                        extra={"doc": doc},
                    )
                ],
                "MISSING_TARGET_CONTENT",
                [],
            )
        return (
            [
                TargetCandidate(
                    doc_id=doc_id,
                    kind=str(b.get("kind")),
                    locator=dict(b.get("locator") or {}),
                    blocks=[b],
                    block=b,
                    text=str(b.get("text") or ""),
                    extra={"doc": doc},
                )
                for b in blocks
            ],
            "MISSING_TARGET_CONTENT",
            [],
        )

    def _score_block(
        self,
        block: dict,
        raw_content: str,
        entities: Entities,
        attribute_scope: list[str],
    ) -> int:
        raw_low = raw_content.casefold()
        text_low = " ".join(
            [
                str(block.get("sheet") or ""),
                str(block.get("caption") or ""),
                str(block.get("text") or ""),
                " ".join(
                    h.get("header_text", "")
                    for h in (block.get("headers") or [])
                ),
            ]
        ).casefold()
        score = 0
        for attr in attribute_scope:
            aliases = self._attr_aliases_for_block(block, attr)
            if aliases and any(a.casefold() in text_low for a in aliases):
                score += 5
        for sig in entities.signals:
            if sig.casefold() in text_low:
                score += 4
        for ch in entities.channels:
            if ch.casefold() in text_low:
                score += 2
        for token in ("状态", "发送", "接收", "周期", "参数", "通道", "说明", "定义"):
            if token in raw_low and token in text_low:
                score += 1
        return score

    def _best_blocks_in_doc(
        self,
        doc_id: str,
        raw_content: str,
        entities: Entities,
        attribute_scope: list[str],
        det: DetectedReference,
    ) -> list[dict]:
        candidates = [
            b
            for b in self.index.blocks_by_doc.get(doc_id, [])
            if b.get("kind") in ("sheet_region", "table", "paragraph", "heading")
        ]
        if not candidates:
            return []
        scored = [
            (self._score_block(b, raw_content, entities, attribute_scope), b)
            for b in candidates
        ]
        max_score = max(s for s, _ in scored)
        if max_score <= 0:
            return [candidates[0]]
        return [b for s, b in scored if s == max_score]

    @staticmethod
    def _attr_aliases_for_block(block: dict, attr: str) -> tuple[str, ...]:
        from .scope import ATTR_KEYWORDS

        aliases = list(ATTR_KEYWORDS.get(attr, ()))
        for h in block.get("headers") or []:
            if h.get("header_text") and scope_attr_matches(h["header_text"], attr):
                aliases.append(h["header_text"])
        return tuple(aliases)

    def _locate_cell_range(
        self, cell_range: str, raw_content: str, hints: dict | None = None
    ) -> tuple[list[TargetCandidate], str, list[dict]]:
        if not cell_range:
            return [], "MISSING_TARGET_CONTENT", []
        hints = hints or {}
        sheet_hint = str(hints.get("sheet") or "").strip()
        if not sheet_hint:
            m = re.search(r"(?:工作表|Sheet|sheet)\s*[:：]?\s*([^\s，。；、,;:：]+)", raw_content)
            if m:
                candidate = clean_sheet_hint(m.group(1))
                if candidate and not re.match(r"^[A-Z]{1,3}\d+$", candidate):
                    sheet_hint = candidate
        if not sheet_hint:
            m = re.search(r"([^\s，。；、,;:：]+?)\s*(?:工作表|Sheet)", raw_content)
            if m:
                sheet_hint = clean_sheet_hint(m.group(1))
        out: list[TargetCandidate] = []
        for doc in self.index.documents:
            doc_id = str(doc.get("doc_id"))
            if doc.get("status") not in (None, "ok"):
                continue
            out.extend(self.index.find_region(doc_id, sheet_hint, cell_range))
        return out, "MISSING_TARGET_CONTENT", []

    @staticmethod
    def _candidate_locator(candidate: TargetCandidate) -> dict:
        return dict(candidate.locator or {})

    @staticmethod
    def _target_table_blocks(target: TargetCandidate) -> list[dict]:
        blocks = list(target.blocks or ([target.block] if target.block else []))
        tables = [
            b
            for b in blocks
            if b.get("kind") in ("table", "sheet_region")
        ]
        if tables:
            return tables
        if target.block and target.block.get("kind") in ("table", "sheet_region"):
            return [target.block]
        return []


def scope_attr_matches(header_text: str, attr: str) -> bool:
    from .scope import ATTR_KEYWORDS

    h = header_text.casefold()
    return any(alias.casefold() in h for alias in ATTR_KEYWORDS.get(attr, ()))

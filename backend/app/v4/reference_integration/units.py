# -*- coding: utf-8 -*-
"""Runtime analysis units built from aligned reference resolution results.

P0 builds one unit per confirmed group (single-row groups included), keeps the
original requirement object untouched when there is no reference effect, and
never uses ``hlr_id`` as a unique dictionary key.  All model-facing copies and
report-facing summaries are derived deterministically from structured evidence
(assertions); free ``match_text`` / ``reason`` are never exported from here.
"""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from typing import Any

from app.v4.models import HLRRequirement, HLROutput
from app.v4.reference_integration.inherited_clues import (
    extract_inherited_match_clues,
)
from app.v4.reference_integration.keys import req_internal_key
from app.v4.reference_integration.options import normalize_reference_options
from app.v4.reference_integration.resolution import (
    ReferenceAdapterError,
    _SIDECAR_IDENTITY_FIELDS,
    _safe_locator_fields,
    _safe_ref,
    _safe_sidecar_locator,
    _validate_resolution_alignment,
    compute_row_ledger,
    expected_row_scope,
)

_SAFE_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_STATUS_CODES = {
    "ambiguous": "AMBIGUOUS",
    "missing": "MISSING",
    "conflict": "CONFLICT",
    "unsupported": "UNSUPPORTED",
    "partial": "PARTIAL",
    "none": "MISSING",
}
_ROLE_VALUES = frozenset({"normative", "explanatory", "referential"})
_GAP_TEXT = {
    "MODEL_DISALLOWED": "引用依据来自未授权模型使用的附件，未能核实（MODEL_DISALLOWED），需人工确认",
    "REPORT_DISALLOWED": "引用依据来自未授权展示的附件，未在报告展示（REPORT_DISALLOWED），需人工确认",
    "MISSING_ROWS": "引用存在缺失或未覆盖的表格行（MISSING_ROWS），需人工确认",
    "DUPLICATE_ROWS": "引用存在逻辑重复行（DUPLICATE_ROWS），需人工确认",
    "DUPLICATE_ROW_KEY": "引用存在重复物理行标识（DUPLICATE_ROW_KEY），需人工确认",
    "OUT_OF_SCOPE_ROWS": "引用覆盖了范围外的表格行（OUT_OF_SCOPE_ROWS），需人工确认",
    "AMBIGUOUS": "引用存在多个候选，无法唯一确定（AMBIGUOUS），需人工确认",
    "MISSING": "引用目标缺失（MISSING），需人工确认",
    "CONFLICT": "引用候选值存在冲突（CONFLICT），需人工确认",
    "UNSUPPORTED": "引用来源格式不受支持（UNSUPPORTED），需人工确认",
    "PARTIAL": "引用核实不完整（PARTIAL），需人工确认",
    "UNCONFIRMED": "规范性引用尚未确认（UNCONFIRMED），需人工确认",
    "UNRESOLVED": "存在未决引用项（UNRESOLVED），需人工确认",
}


@dataclass
class ReferenceUnit:
    unit_key: str
    req_key: str
    group_id: str
    hlr_id: str
    ordinal: int
    requirement: HLRRequirement
    reference_context: dict
    expected_row_keys: list[str]
    coverage_state: dict
    has_effect: bool
    subject: str = ""


def validate_resolution_alignment(
    baseline_hlr_out: HLROutput, resolution: Any, bundle: Any
) -> None:
    """Validate counts/order/req_key/hlr_id/ordinal; never patch by id."""
    _validate_resolution_alignment(resolution, baseline_hlr_out, bundle)


def _stable_group_token(group_id: str) -> str:
    return hashlib.sha256(group_id.encode("utf-8")).hexdigest()[:12]


def _empty_ledger() -> dict:
    return {
        "expected_rows": 0,
        "processed_rows": 0,
        "unmatched_rows": 0,
        "pending_rows": 0,
        "duplicate_rows": 0,
        "duplicate_row_keys": 0,
        "out_of_scope_rows": 0,
        "complete": True,
        "gap_codes": [],
    }


def _duplicate_row_count(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def _safe_code(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        candidate = value.strip().upper()
        if _SAFE_CODE_RE.match(candidate) and candidate != "RESOLVED":
            return candidate
    return fallback


def _gap_text(code: str) -> str:
    return _GAP_TEXT.get(code, f"引用存在未决项（{code}），需人工确认")


def _warning_code(warning: Any) -> str | None:
    if not isinstance(warning, dict):
        return None
    code = warning.get("code")
    if isinstance(code, str):
        candidate = code.strip().upper()
        if _SAFE_CODE_RE.match(candidate) and candidate != "RESOLVED":
            return candidate
    return None


def _result_has_effect(result: dict) -> bool:
    status = result.get("status")
    if isinstance(status, str) and status not in ("", "none"):
        return True
    if result.get("critical_unresolved") is True:
        return True
    for key in ("refs", "evidence", "groups", "expected_row_keys", "warnings"):
        value = result.get(key)
        if isinstance(value, (list, tuple)) and len(value) > 0:
            return True
    if _duplicate_row_count(result.get("duplicate_rows")) > 0:
        return True
    return False


def _iter_records(value: Any):
    if isinstance(value, dict):
        if "doc_id" in value:
            yield value
            return
        for key, item in value.items():
            if isinstance(item, dict):
                record = dict(item)
                record.setdefault("doc_id", key)
                yield record
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                yield item


def _snapshot_main_name(main_snapshot: Any) -> str:
    if not isinstance(main_snapshot, dict):
        return ""
    name = main_snapshot.get("name")
    if isinstance(name, str) and name.strip():
        return name
    return ""


def _build_permission_map(
    attachments: Any, permissions: Any, bundle: Any, main_snapshot: Any = None
) -> dict[str, dict]:
    """Resolve per-document model/report permissions; unknown docs are denied."""
    result: dict[str, dict] = {}

    def entry(doc_id: str) -> dict:
        return result.setdefault(
            doc_id,
            {"name": "", "model_allowed": False, "report_allowed": False},
        )

    # Main document is the HLR itself: allowed unless explicitly overridden.
    main = entry("main")
    main["model_allowed"] = True
    main["report_allowed"] = True

    if isinstance(bundle, dict):
        for doc in bundle.get("documents") or []:
            if not isinstance(doc, dict):
                continue
            doc_id = doc.get("doc_id")
            if isinstance(doc_id, str) and doc_id and isinstance(doc.get("name"), str):
                entry(doc_id)["name"] = doc["name"]

    for record in _iter_records(attachments):
        doc_id = record.get("doc_id")
        if not isinstance(doc_id, str) or not doc_id:
            continue
        target = entry(doc_id)
        if isinstance(record.get("name"), str) and record["name"]:
            target["name"] = record["name"]
        selected = record.get("selected")
        model = record.get("model_allowed") is True
        report = record.get("report_allowed") is True
        if selected is False:
            model = False
            report = False
        target["model_allowed"] = model
        target["report_allowed"] = report

    # Explicit permissions (dict/list or bool mapping) override/augment attachments.
    for record in _iter_records(permissions):
        doc_id = record.get("doc_id")
        if not isinstance(doc_id, str) or not doc_id:
            continue
        target = entry(doc_id)
        if isinstance(record.get("name"), str) and record["name"]:
            target["name"] = record["name"]
        selected = record.get("selected")
        if selected is False:
            target["model_allowed"] = False
            target["report_allowed"] = False
        if type(record.get("model_allowed")) is bool:
            target["model_allowed"] = record["model_allowed"] if selected is not False else False
        if type(record.get("report_allowed")) is bool:
            target["report_allowed"] = record["report_allowed"] if selected is not False else False
    if isinstance(permissions, dict) and "doc_id" not in permissions:
        for key, value in permissions.items():
            if isinstance(key, str) and not isinstance(value, (dict, list, tuple)):
                if isinstance(value, bool):
                    target = entry(key)
                    target["model_allowed"] = value
                    target["report_allowed"] = value
    # A receives the normalized copy path, so bundle.documents[main].name may
    # be the normalized copy filename; the original upload name wins for
    # human-facing display.
    main_name = _snapshot_main_name(main_snapshot)
    if main_name:
        entry("main")["name"] = main_name
    return result


def _normalise_assertion(raw: Any, evidence: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    attribute = raw.get("attribute")
    if attribute is None:
        attribute = raw.get("name")
    if attribute is None:
        attribute = raw.get("field")
    attribute = "" if attribute is None else str(attribute)
    if "raw_value" in raw:
        value = raw.get("raw_value")
    else:
        value = raw.get("value", "")
    value = "" if value is None else str(value)
    unit = raw.get("unit")
    unit = "" if unit is None else str(unit)
    locator = raw.get("locator")
    if not isinstance(locator, dict):
        locator = {}
        if isinstance(evidence.get("locator"), dict):
            locator = dict(evidence["locator"])
        else:
            for chain in evidence.get("chain") or []:
                if isinstance(chain, dict):
                    locator = dict(chain)
                    break
    if not (attribute or value):
        return None
    return {"attribute": attribute, "raw_value": value, "unit": unit, "locator": locator}


def _assertions_for_evidence(evidence: dict) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple] = set()

    def add(raw: Any) -> None:
        item = _normalise_assertion(raw, evidence)
        if item is None:
            return
        key = (
            item["attribute"],
            item["raw_value"],
            item["unit"],
            repr(sorted(item["locator"].items(), key=lambda kv: kv[0])),
        )
        if key in seen:
            return
        seen.add(key)
        out.append(item)

    for field_name in ("assertions", "structured_sources", "structured"):
        value = evidence.get(field_name)
        if isinstance(value, list):
            for raw in value:
                add(raw)
        elif isinstance(value, dict):
            if any(k in value for k in ("attribute", "name", "field", "raw_value", "value")):
                add(value)
            else:
                for attr, item in value.items():
                    if isinstance(item, dict):
                        raw = dict(item)
                        raw.setdefault("attribute", attr)
                    else:
                        raw = {"attribute": attr, "raw_value": item}
                    add(raw)
    return out


def _source_doc_id(evidence: dict, locator: dict | None) -> str:
    if isinstance(locator, dict):
        doc_id = locator.get("doc_id")
        if isinstance(doc_id, str) and doc_id:
            return doc_id
    for key in ("source_doc_id", "doc_id"):
        doc_id = evidence.get(key)
        if isinstance(doc_id, str) and doc_id:
            return doc_id
    row_key = evidence.get("row_key")
    if isinstance(row_key, str) and "/" in row_key:
        prefix = row_key.split("/", 1)[0]
        if prefix:
            return prefix
    for chain in evidence.get("chain") or []:
        if isinstance(chain, dict):
            doc_id = chain.get("doc_id")
            if isinstance(doc_id, str) and doc_id:
                return doc_id
    return ""


def _source_dict(locator: dict | None, doc_id: str, perm: dict) -> dict:
    source: dict[str, Any] = {}
    if doc_id:
        source["doc_id"] = doc_id
    name = perm.get("name")
    if isinstance(name, str) and name:
        source["name"] = name
    source.update(_safe_locator_fields(locator))
    return source


def _ref_evidence_ids(ref: dict) -> list[str]:
    ids: list[str] = []

    def add(values: Any) -> None:
        if isinstance(values, list):
            for value in values:
                if isinstance(value, str) and value and value not in ids:
                    ids.append(value)

    add(ref.get("evidence_ids"))
    for candidate in ref.get("candidates") or []:
        if isinstance(candidate, dict):
            add(candidate.get("evidence_ids"))
    return ids


def _ref_candidate_doc_ids(ref: dict) -> set[str]:
    docs: set[str] = set()
    for candidate in ref.get("candidates") or []:
        if isinstance(candidate, dict):
            doc_id = candidate.get("doc_id")
            if isinstance(doc_id, str) and doc_id:
                docs.add(doc_id)
    return docs


def _evidence_doc_ids(evidence: dict) -> set[str]:
    docs: set[str] = set()
    for key in ("source_doc_id", "doc_id"):
        doc_id = evidence.get(key)
        if isinstance(doc_id, str) and doc_id:
            docs.add(doc_id)
    row_key = evidence.get("row_key")
    if isinstance(row_key, str) and "/" in row_key:
        prefix = row_key.split("/", 1)[0]
        if prefix:
            docs.add(prefix)
    for chain in evidence.get("chain") or []:
        if isinstance(chain, dict):
            doc_id = chain.get("doc_id")
            if isinstance(doc_id, str) and doc_id:
                docs.add(doc_id)
    for assertion in _assertions_for_evidence(evidence):
        locator = assertion.get("locator")
        if isinstance(locator, dict):
            doc_id = locator.get("doc_id")
            if isinstance(doc_id, str) and doc_id:
                docs.add(doc_id)
    return docs


def _ref_role(ref: dict) -> str:
    role = ref.get("role")
    if isinstance(role, str) and role in _ROLE_VALUES:
        return role
    return "normative"


def _ref_status(ref: dict) -> str:
    status = ref.get("status")
    if isinstance(status, str) and status:
        return status.strip().lower()
    return "missing"


def _ref_gap_code(ref: dict, status: str) -> str:
    return _safe_code(
        ref.get("reason_code"), _STATUS_CODES.get(status, status.upper() if status else "MISSING")
    )


def _append_unique(target: list, item: Any, key: tuple) -> None:
    for existing in target:
        if key in existing.get("_seen_keys", ()):  # pragma: no cover — internal helper
            return
    target.append(item)


def _add_model_constraint(
    target: list[dict], assertion: dict, subject: str = ""
) -> None:
    item = {
        "attribute": assertion["attribute"],
        "value": assertion["raw_value"],
        "unit": assertion["unit"],
    }
    if subject:
        item["subject"] = subject
    if item not in target:
        target.append(item)


def _model_evidence_subject(evidence: dict, assertions: list[dict]) -> str:
    """Group one referenced table row/file under a readable subject in prompts."""
    row_key = str(evidence.get("row_key") or "").strip()
    identity = evidence.get("identity")
    if isinstance(identity, dict):
        parts: list[str] = []
        channel = str(identity.get("channel") or "").strip()
        direction = str(identity.get("direction") or "").strip()
        signal = str(identity.get("signal") or "").strip()
        if channel:
            parts.append(f"{channel}通道")
        if direction:
            parts.append(direction)
        if signal:
            parts.append(signal)
        # A lone direction ("输入"/"输出") is not a row identity; fall through
        # to a table-column identifier (e.g. 英文名称) or the row key.
        if channel or signal:
            return " ".join(parts)
    preferred = (
        "信号名",
        "信号名称",
        "英文名称",
        "中文名称",
        "名称",
        "Name",
        "name",
        "SignalName",
    )
    for assertion in assertions:
        attribute = str(assertion.get("attribute") or "").strip()
        if attribute not in preferred:
            continue
        value = str(assertion.get("raw_value") or "").strip()
        if value:
            return f"{attribute}={value}（{row_key}）" if row_key else f"{attribute}={value}"
    return row_key


def _add_report_constraint(target: list[dict], assertion: dict, source: dict) -> None:
    item = {
        "attribute": assertion["attribute"],
        "raw_value": assertion["raw_value"],
        "unit": assertion["unit"],
        "source": source,
    }
    for existing in target:
        if (
            existing.get("attribute") == item["attribute"]
            and existing.get("raw_value") == item["raw_value"]
            and existing.get("unit") == item["unit"]
            and existing.get("source") == item["source"]
        ):
            return
    target.append(item)


def _add_gap(gaps: list[dict], code: str, role: str) -> None:
    for existing in gaps:
        if existing.get("code") == code and existing.get("role") == role:
            return
    gaps.append({"code": code, "role": role})


def _add_report_gap(gaps: list[dict], code: str, role: str) -> None:
    for existing in gaps:
        if existing.get("code") == code and existing.get("role") == role:
            return
    gaps.append({"code": code, "role": role, "text": _gap_text(code)})


def _format_constraints(entries: list[dict]) -> str:
    parts: list[str] = []
    for entry in entries:
        attribute = str(entry.get("attribute") or "")
        value = str(entry.get("value") or "")
        unit = str(entry.get("unit") or "")
        if not attribute and not value:
            continue
        piece = f"{attribute}={value}" if attribute else value
        if unit:
            piece = f"{piece} {unit}"
        if piece not in parts:
            parts.append(piece)
    return "；".join(parts)


def _compute_ledger(
    result: dict,
    group: dict | None,
    evidence_pool: list[dict],
    all_evidence_for_groups: list[dict],
) -> tuple[dict, list[str]]:
    """Requirement-level ledger shared by every unit of the requirement."""
    del group, evidence_pool, all_evidence_for_groups
    return compute_row_ledger(result), expected_row_scope(result)


def _subject_from_evidence(
    evidence_pool: list[dict], expected_row_keys: list[str], group_id: str
) -> str:
    """Safe human-readable label for one reference group (row/object)."""
    subjects: list[str] = []
    for evidence in evidence_pool:
        if not isinstance(evidence, dict):
            continue
        identity = evidence.get("identity")
        if not isinstance(identity, dict):
            continue
        parts: list[str] = []
        channel = str(identity.get("channel") or "").strip()
        direction = str(identity.get("direction") or "").strip()
        signal = str(identity.get("signal") or "").strip()
        if channel:
            parts.append(f"{channel}通道")
        if direction:
            parts.append(direction)
        if signal:
            parts.append(signal)
        label = " ".join(parts).strip()
        if label and label not in subjects:
            subjects.append(label)
    if subjects:
        return " / ".join(subjects)
    if expected_row_keys:
        return "、".join(str(key) for key in expected_row_keys if key)
    return group_id or ""


def _evidence_for_group(
    result: dict, group: dict | None
) -> tuple[list[dict], bool]:
    all_evidence = [
        ev for ev in (result.get("evidence") or []) if isinstance(ev, dict)
    ]
    if group is None:
        return all_evidence, False
    if isinstance(group.get("evidence_ids"), list):
        ids = {
            value
            for value in group["evidence_ids"]
            if isinstance(value, str) and value
        }
        selected = [
            ev
            for ev in all_evidence
            if isinstance(ev.get("evidence_id"), str) and ev["evidence_id"] in ids
        ]
        return selected, True
    return all_evidence, False


def _build_unit_context(
    *,
    result: dict,
    result_status: str,
    group: dict | None,
    group_id: str,
    req_key: str,
    unit_key: str,
    evidence_pool: list[dict],
    group_filter_active: bool,
    perm_map: dict[str, dict],
    ledger: dict,
) -> tuple[dict, list[dict], list[str]]:
    """Return (context, model_confirmed_constraints, inherited_match_clues)."""
    refs = [ref for ref in (result.get("refs") or []) if isinstance(ref, dict)]
    explicit_refs = [ref for ref in refs if "inherited_from" not in ref]
    inherited_refs = [ref for ref in refs if "inherited_from" in ref]
    selected_evidence_ids = {
        ev.get("evidence_id")
        for ev in evidence_pool
        if isinstance(ev.get("evidence_id"), str)
    }

    model_normative: list[dict] = []
    model_auxiliary: list[dict] = []
    report_normative: list[dict] = []
    report_auxiliary: list[dict] = []
    report_referential: list[dict] = []
    report_sources: list[dict] = []
    model_gaps: list[dict] = []
    report_gaps: list[dict] = []
    inherited_match_clues: list[str] = []
    critical = result.get("critical_unresolved") is True

    def add_source(source: dict) -> None:
        if source and source not in report_sources:
            report_sources.append(source)

    def process_evidence(evidence: dict, role: str, include_in_model: bool) -> None:
        assertions = _assertions_for_evidence(evidence)
        subject = (
            _model_evidence_subject(evidence, assertions)
            if role == "explanatory"
            else ""
        )
        for assertion in assertions:
            doc_id = _source_doc_id(evidence, assertion.get("locator"))
            perm = perm_map.get(doc_id) if doc_id else None
            if not isinstance(perm, dict):
                perm = {"name": "", "model_allowed": False, "report_allowed": False}
            model_allowed = perm.get("model_allowed") is True
            report_allowed = perm.get("report_allowed") is True
            if role == "normative":
                if include_in_model:
                    if model_allowed:
                        _add_model_constraint(model_normative, assertion, subject)
                    else:
                        _add_gap(model_gaps, "MODEL_DISALLOWED", "normative")
                if report_allowed:
                    source = _source_dict(assertion.get("locator"), doc_id, perm)
                    _add_report_constraint(report_normative, assertion, source)
                    add_source(source)
                else:
                    _add_report_gap(report_gaps, "REPORT_DISALLOWED", "normative")
            elif role == "explanatory":
                if model_allowed:
                    _add_model_constraint(model_auxiliary, assertion, subject)
                else:
                    _add_gap(model_gaps, "MODEL_DISALLOWED", "explanatory")
                if report_allowed:
                    source = _source_dict(assertion.get("locator"), doc_id, perm)
                    _add_report_constraint(report_auxiliary, assertion, source)
                    add_source(source)
                else:
                    _add_report_gap(report_gaps, "REPORT_DISALLOWED", "explanatory")
            else:  # referential: report-only, never forced into model comparison
                if report_allowed:
                    source = _source_dict(assertion.get("locator"), doc_id, perm)
                    _add_report_constraint(report_referential, assertion, source)
                    add_source(source)
                else:
                    _add_report_gap(report_gaps, "REPORT_DISALLOWED", "referential")

    # Result-level statuses without specific ref evidence.
    if result_status in {"ambiguous", "missing", "conflict", "unsupported"}:
        code = _STATUS_CODES.get(result_status, result_status.upper())
        _add_gap(model_gaps, code, "normative")
        _add_report_gap(report_gaps, code, "normative")
        critical = True

    all_refs = explicit_refs
    for ref in explicit_refs:
        role = _ref_role(ref)
        status = _ref_status(ref)
        ref_id = ref.get("ref_id") if isinstance(ref.get("ref_id"), str) else ""
        ref_ev_ids = _ref_evidence_ids(ref)
        ref_ev_set = set(ref_ev_ids)

        linked_to_group = True
        if group_filter_active:
            ev_ref_match = any(
                isinstance(ev.get("ref_id"), str)
                and ref_id
                and ev.get("ref_id") == ref_id
                for ev in evidence_pool
            )
            linked_to_group = bool(ref_ev_set & selected_evidence_ids) or ev_ref_match
            if status == "resolved" and not linked_to_group:
                continue

        if status in {"resolved", "partial"}:
            if status == "partial":
                # Partial references keep their confirmed evidence usable while
                # retaining the gap code and critical/coverage gating.
                code = _ref_gap_code(ref, status)
                _add_gap(model_gaps, code, role)
                _add_report_gap(report_gaps, code, role)
                if role == "normative":
                    critical = True
                if group_filter_active and not linked_to_group:
                    continue
            if group_filter_active:
                relevant_evidence = [
                    ev
                    for ev in evidence_pool
                    if (
                        isinstance(ev.get("evidence_id"), str)
                        and ev["evidence_id"] in ref_ev_set
                    )
                    or (
                        ref_id
                        and isinstance(ev.get("ref_id"), str)
                        and ev.get("ref_id") == ref_id
                    )
                ]
                if (
                    not relevant_evidence
                    and not ref_ev_ids
                    and len(all_refs) == 1
                ):
                    relevant_evidence = list(evidence_pool)
            else:
                relevant_evidence = [
                    ev
                    for ev in evidence_pool
                    if (
                        isinstance(ev.get("evidence_id"), str)
                        and ev["evidence_id"] in ref_ev_set
                    )
                    or (
                        ref_id
                        and isinstance(ev.get("ref_id"), str)
                        and ev.get("ref_id") == ref_id
                    )
                ]
                if (
                    not relevant_evidence
                    and not ref_ev_ids
                    and len(all_refs) == 1
                ):
                    relevant_evidence = list(evidence_pool)

            if role == "normative":
                if result_status in {"resolved", "partial"}:
                    for evidence in relevant_evidence:
                        process_evidence(evidence, role, include_in_model=True)
                else:
                    # A normative ref under result-level none is not confirmed.
                    _add_gap(model_gaps, "UNCONFIRMED", role)
                    _add_report_gap(report_gaps, "UNCONFIRMED", role)
                    critical = True
            elif role == "explanatory":
                for evidence in relevant_evidence:
                    process_evidence(evidence, role, include_in_model=True)
            else:
                for evidence in relevant_evidence:
                    process_evidence(evidence, role, include_in_model=False)
        else:
            code = _ref_gap_code(ref, status)
            _add_gap(model_gaps, code, role)
            _add_report_gap(report_gaps, code, role)
            if role == "normative":
                critical = True

    # Propagate A's safe warning codes as-is (no B-side remapping), for
    # unresolved refs and result-level attachment failures alike.
    for ref in all_refs:
        if _ref_status(ref) == "resolved":
            continue
        role = _ref_role(ref)
        for warning in ref.get("warnings") or []:
            code = _warning_code(warning)
            if code is None:
                continue
            _add_gap(model_gaps, code, role)
            _add_report_gap(report_gaps, code, role)
            if role == "normative":
                critical = True
    for warning in result.get("warnings") or []:
        code = _warning_code(warning)
        if code is None:
            continue
        _add_gap(model_gaps, code, "normative")
        _add_report_gap(report_gaps, code, "normative")
        critical = True

    # Row coverage gaps are conservative verification gaps.
    for code in ledger.get("gap_codes") or []:
        _add_gap(model_gaps, code, "coverage")
        _add_report_gap(report_gaps, code, "coverage")
        critical = True

    if result_status == "partial":
        critical = True
        if not any(g.get("role") == "normative" for g in model_gaps):
            _add_gap(model_gaps, "PARTIAL", "normative")
            _add_report_gap(report_gaps, "PARTIAL", "normative")
    if critical and not any(g.get("role") == "normative" for g in model_gaps):
        _add_gap(model_gaps, "UNRESOLVED", "normative")
        _add_report_gap(report_gaps, "UNRESOLVED", "normative")

    # Inherited sidecar refs are a separate, non-blocking information channel:
    # they never enter process_evidence(), coverage, critical flags or gaps.
    # Only explanatory verified rows/partial rows may add model auxiliary
    # constraints, and only report-permitted targets produce report items.
    report_inherited: list[dict] = []
    for ref in inherited_refs:
        role = ref.get("role")
        reason_code = ref.get("reason_code")
        if role not in ("explanatory", "referential"):
            continue
        if reason_code not in (
            "INHERITED_ROWS",
            "INHERITED_PARTIAL",
            "INHERITED_POINTER_ONLY",
        ):
            continue
        source_raw = ref.get("inherited_from")
        if not isinstance(source_raw, dict):
            continue
        source: dict[str, str] = {}
        source_valid = True
        for key in (
            "source_req_key",
            "source_hlr_id",
            "source_ref_id",
            "subject",
            "direction",
        ):
            value = source_raw.get(key)
            if not isinstance(value, str) or not value:
                source_valid = False
                break
            source[key] = value
        if not source_valid:
            continue
        raw_candidates = ref.get("candidates")
        if not isinstance(raw_candidates, list) or not raw_candidates:
            continue
        target_locator = _safe_sidecar_locator(raw_candidates[0])
        if target_locator is None:
            continue
        doc_id = target_locator["doc_id"]
        perm = perm_map.get(doc_id)
        if not isinstance(perm, dict):
            perm = {"name": "", "model_allowed": False, "report_allowed": False}
        model_allowed = perm.get("model_allowed") is True
        report_allowed = perm.get("report_allowed") is True
        raw_rows = ref.get("inherited_rows")
        if not isinstance(raw_rows, list):
            raw_rows = []
        if (
            role == "explanatory"
            and model_allowed
            and reason_code in ("INHERITED_ROWS", "INHERITED_PARTIAL")
            and raw_rows
        ):
            for clue in extract_inherited_match_clues(raw_rows):
                if clue not in inherited_match_clues:
                    inherited_match_clues.append(clue)
            inherited_subject = f"{source['subject']}（章节继承）"
            for row in raw_rows:
                if not isinstance(row, dict):
                    continue
                assertions = row.get("assertions")
                if not isinstance(assertions, list):
                    continue
                for assertion in assertions:
                    if not isinstance(assertion, dict):
                        continue
                    attribute = assertion.get("attribute")
                    raw_value = assertion.get("raw_value")
                    unit = assertion.get("unit")
                    if (
                        not isinstance(attribute, str)
                        or not attribute
                        or not isinstance(raw_value, str)
                        or not raw_value
                        or not isinstance(unit, str)
                    ):
                        continue
                    _add_model_constraint(
                        model_auxiliary,
                        {
                            "attribute": attribute,
                            "raw_value": raw_value,
                            "unit": unit,
                        },
                        inherited_subject,
                    )
        if not report_allowed:
            continue
        safe_rows: list[dict] = []
        if reason_code != "INHERITED_POINTER_ONLY":
            for row in raw_rows:
                if not isinstance(row, dict):
                    continue
                row_key = row.get("row_key")
                if not isinstance(row_key, str) or not row_key:
                    continue
                identity: dict = {}
                raw_identity = row.get("identity")
                if isinstance(raw_identity, dict):
                    for key in _SIDECAR_IDENTITY_FIELDS:
                        value = raw_identity.get(key)
                        if isinstance(value, str) and value:
                            identity[key] = value
                safe_assertions: list[dict] = []
                assertions = row.get("assertions")
                if not isinstance(assertions, list):
                    continue
                for assertion in assertions:
                    if not isinstance(assertion, dict):
                        continue
                    attribute = assertion.get("attribute")
                    raw_value = assertion.get("raw_value")
                    unit = assertion.get("unit")
                    if (
                        not isinstance(attribute, str)
                        or not attribute
                        or not isinstance(raw_value, str)
                        or not raw_value
                        or not isinstance(unit, str)
                    ):
                        continue
                    locator = _safe_sidecar_locator(assertion.get("locator"))
                    if locator is None:
                        continue
                    safe_assertions.append(
                        {
                            "attribute": attribute,
                            "raw_value": raw_value,
                            "unit": unit,
                            "locator": locator,
                        }
                    )
                if not safe_assertions:
                    continue
                safe_rows.append(
                    {
                        "row_key": row_key,
                        "identity": identity,
                        "assertions": safe_assertions,
                    }
                )
        report_inherited.append(
            {
                "role": role,
                "reason_code": reason_code,
                "source": {
                    key: source[key]
                    for key in (
                        "source_req_key",
                        "source_hlr_id",
                        "source_ref_id",
                        "subject",
                        "direction",
                    )
                },
                "target_locator": target_locator,
                "rows": safe_rows,
            }
        )

    # match_text is a matching clue only: include only when every referenced
    # source document is model-permitted.  It is never stored in the context.
    match_clue = ""
    if isinstance(group, dict):
        raw_match_text = group.get("match_text")
        if isinstance(raw_match_text, str) and raw_match_text.strip():
            referenced_docs: set[str] = set()
            for evidence in evidence_pool:
                referenced_docs.update(_evidence_doc_ids(evidence))
            for ref in explicit_refs:
                referenced_docs.update(_ref_candidate_doc_ids(ref))
            if referenced_docs and all(
                isinstance(perm_map.get(doc_id), dict)
                and perm_map[doc_id].get("model_allowed") is True
                for doc_id in referenced_docs
            ):
                match_clue = raw_match_text.strip()

    report_context: dict = {
        "normative": report_normative,
        "auxiliary": report_auxiliary,
        "referential": report_referential,
        "sources": report_sources,
        "gaps": report_gaps,
    }
    if inherited_refs:
        report_context["inherited"] = report_inherited
    context = {
        "req_key": req_key,
        "unit_key": unit_key,
        "group_id": group_id,
        "status": result_status,
        "critical_unresolved": bool(critical),
        "model": {
            "normative": model_normative,
            "auxiliary": model_auxiliary,
            "gaps": model_gaps,
        },
        "report": report_context,
        "coverage": ledger,
        "gap_codes": sorted(
            {g["code"] for g in model_gaps}
            | {g["code"] for g in report_gaps}
            | set(ledger.get("gap_codes") or [])
        ),
    }
    clue_info = [{"match_clue": match_clue}] if match_clue else []
    return context, clue_info, inherited_match_clues


def _build_effect_unit(
    *,
    result: dict,
    req: HLRRequirement,
    req_key: str,
    ordinal: int,
    group: dict | None,
    group_id: str,
    unit_key: str,
    perm_map: dict[str, dict],
) -> ReferenceUnit:
    evidence_pool, group_filter_active = _evidence_for_group(result, group)
    ledger, expected_row_keys = _compute_ledger(
        result, group, evidence_pool, []
    )
    result_status = result.get("status")
    result_status = result_status if isinstance(result_status, str) and result_status else "none"
    context, clue_info, inherited_match_clues = _build_unit_context(
        result=result,
        result_status=result_status,
        group=group,
        group_id=group_id,
        req_key=req_key,
        unit_key=unit_key,
        evidence_pool=evidence_pool,
        group_filter_active=group_filter_active,
        perm_map=perm_map,
        ledger=ledger,
    )

    requirement = req.model_copy(deep=True)
    requirement.internal_key = unit_key
    requirement.content = req.content
    requirement.reference_context = context
    requirement.reference_match_clues = inherited_match_clues

    extras: list[str] = []
    constraints = _format_constraints(context["model"]["normative"])
    if constraints:
        extras.append(f"[已确认引用约束] {constraints}")
    auxiliary = _format_constraints(context["model"]["auxiliary"])
    if auxiliary:
        extras.append(f"[引用说明] {auxiliary}")
    match_clue = clue_info[0]["match_clue"] if clue_info else ""
    if match_clue:
        extras.append(f"[匹配线索] {match_clue}")
    if extras:
        requirement.match_content = requirement.content + "\n" + "\n".join(extras)
    else:
        requirement.match_content = ""

    return ReferenceUnit(
        unit_key=unit_key,
        req_key=req_key,
        group_id=group_id,
        hlr_id=req.requirement_id,
        ordinal=ordinal,
        requirement=requirement,
        reference_context=context,
        expected_row_keys=expected_row_keys,
        coverage_state=ledger,
        has_effect=True,
        subject=_subject_from_evidence(evidence_pool, expected_row_keys, group_id),
    )


def build_reference_units(
    *,
    baseline_hlr_out: HLROutput,
    resolution: Any,
    bundle: Any,
    options: dict,
    attachments: Any,
    permissions: Any,
    limits: Any = None,
    main_snapshot: Any = None,
) -> list[ReferenceUnit]:
    """Validate alignment and build runtime analysis units.

    ``limits`` is accepted for the P0/P1 interface; P0 never shards rows, so
    every group uses ``s:0`` and row lists are never trimmed by candidate
    block limits.  ``main_snapshot`` optionally supplies the original upload
    name used for the main document's display name.
    """
    validate_resolution_alignment(baseline_hlr_out, resolution, bundle)
    opts = normalize_reference_options(options or {})
    del opts, limits  # validated; P0 has no sharding/row trimming
    reqs = baseline_hlr_out.requirements
    raw_results = resolution.get("results") or []
    # Work only on a whitelist-cleaned copy of ``refs``; never mutate the
    # pipeline's raw resolution and never let unknown sidecar keys through.
    results: list[dict] = []
    for raw_result in raw_results:
        raw_refs = raw_result.get("refs")
        cleaned_refs: list[dict] = []
        if isinstance(raw_refs, (list, tuple)):
            for raw_ref in raw_refs:
                safe_ref = _safe_ref(raw_ref)
                if safe_ref is not None:
                    cleaned_refs.append(safe_ref)
        results.append({**raw_result, "refs": cleaned_refs})
    requirements = baseline_hlr_out.requirements
    perm_map = _build_permission_map(attachments, permissions, bundle, main_snapshot)
    effects = [_result_has_effect(result) for result in results]
    any_effect = any(effects)
    units: list[ReferenceUnit] = []
    seen_keys: set[str] = set()

    for index, req in enumerate(reqs):
        req_key = f"main:{index}"
        result = results[index]
        if not any_effect:
            units.append(
                ReferenceUnit(
                    unit_key=req_internal_key(req),
                    req_key=req_key,
                    group_id="",
                    hlr_id=req.requirement_id,
                    ordinal=index,
                    requirement=req,
                    reference_context={},
                    expected_row_keys=[],
                    coverage_state=_empty_ledger(),
                    has_effect=False,
                )
            )
            continue

        if not effects[index]:
            token = _stable_group_token("")
            unit_key = f"{req_key}|g:{token}|s:0"
            requirement = req.model_copy(deep=True)
            requirement.internal_key = unit_key
            requirement.content = req.content
            requirement.match_content = ""
            requirement.reference_context = {}
            requirement.reference_match_clues = []
            units.append(
                ReferenceUnit(
                    unit_key=unit_key,
                    req_key=req_key,
                    group_id="",
                    hlr_id=req.requirement_id,
                    ordinal=index,
                    requirement=requirement,
                    reference_context={},
                    expected_row_keys=[],
                    coverage_state=_empty_ledger(),
                    has_effect=False,
                )
            )
            seen_keys.add(unit_key)
            continue

        raw_groups = result.get("groups")
        if raw_groups is None:
            raw_groups = []
        if not isinstance(raw_groups, list):
            raise ReferenceAdapterError("resolution_schema_invalid")
        groups: list[dict] = []
        for group in raw_groups:
            if not isinstance(group, dict):
                raise ReferenceAdapterError("resolution_schema_invalid")
            group_id = group.get("group_id")
            if not isinstance(group_id, str) or not group_id:
                raise ReferenceAdapterError("resolution_schema_invalid")
            groups.append(group)
        group_ids = [g["group_id"] for g in groups]
        if len(group_ids) != len(set(group_ids)):
            raise ReferenceAdapterError("resolution_schema_invalid")

        if groups:
            for group in groups:
                group_id = group["group_id"]
                token = _stable_group_token(group_id)
                unit_key = f"{req_key}|g:{token}|s:0"
                if unit_key in seen_keys:
                    raise ReferenceAdapterError("resolution_schema_invalid")
                seen_keys.add(unit_key)
                units.append(
                    _build_effect_unit(
                        result=result,
                        req=req,
                        req_key=req_key,
                        ordinal=index,
                        group=group,
                        group_id=group_id,
                        unit_key=unit_key,
                        perm_map=perm_map,
                    )
                )
        else:
            token = _stable_group_token("")
            unit_key = f"{req_key}|g:{token}|s:0"
            if unit_key in seen_keys:
                raise ReferenceAdapterError("resolution_schema_invalid")
            seen_keys.add(unit_key)
            units.append(
                _build_effect_unit(
                    result=result,
                    req=req,
                    req_key=req_key,
                    ordinal=index,
                    group=None,
                    group_id="",
                    unit_key=unit_key,
                    perm_map=perm_map,
                )
            )
    return units

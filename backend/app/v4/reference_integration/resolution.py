# -*- coding: utf-8 -*-
"""Reference parse/resolve stage: reuse, retry, cancellation and commit.

B only calls A's ``parse_inputs`` / ``resolve`` when the reference feature is
enabled.  The parse is performed at most once per effective input round; a
failed or cancelled ``resolve`` leaves a complete parse checkpoint so the
next resume retries only resolution.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from app.job_manager import JobCancelled, raise_if_cancelled
from app.v4.models import HLROutput
from app.v4.reference_integration import store
from app.v4.reference_integration.attachments import (
    approved_attachments_for_service,
    recheck_attachment_snapshot,
)
from app.v4.reference_integration.options import (
    normalize_reference_options,
    reference_options_digest,
)

ALLOWED_RESULT_STATUSES = frozenset(
    {"none", "resolved", "partial", "ambiguous", "missing", "conflict", "unsupported"}
)
_SUPPORTED_MAIN_EXTENSIONS = frozenset({".docx", ".xlsx"})
_VERSION_KEYS = (
    "SCHEMA_VERSION",
    "PARSE_VERSION",
    "RESOLVE_VERSION",
    "PROMPT_VERSION",
)


class ReferenceAdapterError(RuntimeError):
    """Adapter failure carrying a stable, non-sensitive reason code."""

    def __init__(self, code: str) -> None:
        self.code = str(code)
        super().__init__(self.code)


@dataclass
class ReferenceStageResult:
    baseline_hlr_out: HLROutput
    bundle: dict
    resolution: dict | None
    evidence_view: dict
    statistics: dict
    parse_fingerprint: str
    resolution_fingerprint: str
    reused_parse: bool
    reused_resolution: bool


def _reference_service():
    try:
        return importlib.import_module("app.v4.references.service")
    except Exception:  # noqa: BLE001 — A module missing/unimportable
        raise ReferenceAdapterError("reference_service_unavailable") from None


def _service_versions(service: Any) -> dict:
    versions: dict[str, str] = {}
    package = None
    for key in _VERSION_KEYS:
        value = getattr(service, key, None)
        if value is None:
            if package is None:
                package_name = getattr(service, "__package__", None) or "app.v4.references"
                try:
                    package = importlib.import_module(package_name)
                except Exception:  # noqa: BLE001
                    package = False
            if package:
                value = getattr(package, key, None)
        if value is None:
            raise ReferenceAdapterError("reference_versions_missing")
        versions[key] = str(value)
    return versions


def _sha256_file(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _safe_rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _inside(root: Path, rel: object) -> Path | None:
    if not isinstance(rel, str) or not rel:
        return None
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _effective_main(
    job_dir: Path, hlr_path: Path, main_snapshot: dict | None
) -> tuple[Path, dict, bool]:
    root = Path(job_dir).resolve()
    original = Path(hlr_path)
    if isinstance(main_snapshot, dict):
        snap = copy.deepcopy(main_snapshot)
        rel = snap.get("service_path") or snap.get("path")
        service_path = _inside(root, rel)
        if service_path is not None and service_path.is_file():
            actual_sha = _sha256_file(service_path)
            stored_sha = snap.get("sha256")
            changed = False
            if actual_sha is not None and actual_sha != stored_sha:
                snap["sha256"] = actual_sha
                snap["size"] = service_path.stat().st_size
                changed = True
            return service_path, snap, changed
        # Snapshot no longer points to a valid file: force a reparse against
        # the caller-provided path so A can isolate the real failure.
        return original, snap, True

    supported = original.suffix.lower() in _SUPPORTED_MAIN_EXTENSIONS
    rel = _safe_rel(root, original)
    snap = {
        "doc_id": "main",
        "name": original.name,
        "path": rel,
        "service_path": rel,
        "size": original.stat().st_size if original.is_file() else 0,
        "sha256": _sha256_file(original),
        "supported": supported,
        "normalization": "original" if supported else "unsupported_format",
        "normalization_error": None,
    }
    return original, snap, False


_UNSAFE_ATTACHMENT_ERROR_CODES = frozenset(
    {
        "attachment_snapshot_invalid",
        "attachment_path_invalid",
        "attachment_permissions_invalid",
        "attachment_security_invalid",
    }
)


def _effective_attachments(
    job_dir: Path, snapshots: list[dict] | None
) -> tuple[list[dict], bool]:
    snaps: list[Any] = []
    for item in snapshots or []:
        snaps.append(copy.deepcopy(item) if isinstance(item, dict) else item)
    _valid, errors, invalidate = recheck_attachment_snapshot(job_dir, snaps)
    unsafe_labels = {
        error.get("doc_id")
        for error in errors
        if isinstance(error, dict)
        and error.get("code") in _UNSAFE_ATTACHMENT_ERROR_CODES
    }
    root = Path(job_dir).resolve()
    kept: list[dict] = []
    for index, snap in enumerate(snaps):
        if not isinstance(snap, dict):
            continue
        doc_id = snap.get("doc_id")
        label = doc_id if isinstance(doc_id, str) and doc_id else f"att-{index}"
        if label in unsafe_labels:
            continue
        rel = snap.get("service_path") or snap.get("path")
        if _inside(root, rel) is None:
            continue
        kept.append(snap)
    changed = invalidate or len(kept) != len(snaps)
    if changed:
        for snap in kept:
            if snap.get("selected") is not True:
                continue
            rel = snap.get("service_path") or snap.get("path")
            path = _inside(root, rel)
            if path is None or not path.is_file():
                continue
            actual_sha = _sha256_file(path)
            if actual_sha is not None and snap.get("sha256") != actual_sha:
                snap["sha256"] = actual_sha
                snap["size"] = path.stat().st_size
    return kept, changed


def compute_row_ledger(result: dict) -> dict:
    """Compute requirement-level physical row coverage ledger."""
    raw_expected = [
        row for row in (result.get("expected_row_keys") or []) if isinstance(row, str)
    ]
    group_rows_list: list[str] = []
    for group in result.get("groups") or []:
        if isinstance(group, dict):
            group_rows_list.extend(
                row for row in (group.get("row_keys") or []) if isinstance(row, str)
            )
    expected_list = list(raw_expected) if raw_expected else list(group_rows_list)
    expected_set = set(expected_list)
    evidence_rows_list = [
        ev.get("row_key")
        for ev in (result.get("evidence") or [])
        if isinstance(ev, dict) and isinstance(ev.get("row_key"), str)
    ]
    covered_rows = set(group_rows_list) | set(evidence_rows_list)
    processed = expected_set & covered_rows
    unmatched = expected_set - covered_rows
    outside = covered_rows - expected_set

    duplicate_row_keys = len(raw_expected) - len(set(raw_expected))
    duplicate_row_keys += len(group_rows_list) - len(set(group_rows_list))
    duplicate_row_keys += len(evidence_rows_list) - len(set(evidence_rows_list))
    raw_dup_keys = result.get("duplicate_row_keys")
    if isinstance(raw_dup_keys, list):
        duplicate_row_keys += len(raw_dup_keys)
    elif isinstance(raw_dup_keys, int) and not isinstance(raw_dup_keys, bool) and raw_dup_keys > 0:
        duplicate_row_keys += raw_dup_keys

    logical_duplicates = _duplicate_row_count(result.get("duplicate_rows"))
    gap_codes: list[str] = []
    if unmatched:
        gap_codes.append("MISSING_ROWS")
    if logical_duplicates:
        gap_codes.append("DUPLICATE_ROWS")
    if duplicate_row_keys:
        gap_codes.append("DUPLICATE_ROW_KEY")
    if outside:
        gap_codes.append("OUT_OF_SCOPE_ROWS")
    return {
        "expected_rows": len(expected_set),
        "processed_rows": len(processed),
        "unmatched_rows": len(unmatched),
        "pending_rows": len(unmatched),
        "duplicate_rows": logical_duplicates,
        "duplicate_row_keys": duplicate_row_keys,
        "out_of_scope_rows": len(outside),
        "complete": bool(
            not unmatched
            and logical_duplicates == 0
            and duplicate_row_keys == 0
            and not outside
        ),
        "gap_codes": gap_codes,
    }


def expected_row_scope(result: dict) -> list[str]:
    raw_expected = [
        row for row in (result.get("expected_row_keys") or []) if isinstance(row, str)
    ]
    if raw_expected:
        return raw_expected
    return [
        row
        for group in result.get("groups") or []
        if isinstance(group, dict)
        for row in (group.get("row_keys") or [])
        if isinstance(row, str)
    ]


def _bundle_from_parse(parse_result: Any) -> tuple[HLROutput, dict]:
    if not isinstance(parse_result, tuple) or len(parse_result) != 2:
        raise ReferenceAdapterError("parse_result_invalid")
    hlr_out, bundle = parse_result
    if not isinstance(hlr_out, HLROutput):
        raise ReferenceAdapterError("parse_result_invalid")
    if not isinstance(bundle, dict):
        raise ReferenceAdapterError("bundle_invalid")
    if str(bundle.get("schema_version", "")) != store.SCHEMA_VERSION:
        raise ReferenceAdapterError("bundle_schema_version_invalid")
    if not isinstance(bundle.get("anchors"), list):
        raise ReferenceAdapterError("bundle_invalid")
    versions = bundle.get("versions")
    if versions is not None and not isinstance(versions, dict):
        raise ReferenceAdapterError("bundle_invalid")
    return hlr_out, bundle


def _validate_resolution_alignment(
    resolution: Any, baseline_hlr_out: HLROutput, bundle: dict
) -> None:
    if not isinstance(resolution, dict):
        raise ReferenceAdapterError("resolution_schema_invalid")
    if str(resolution.get("schema_version", "")) != store.SCHEMA_VERSION:
        raise ReferenceAdapterError("resolution_schema_invalid")
    results = resolution.get("results")
    if not isinstance(results, list):
        raise ReferenceAdapterError("resolution_schema_invalid")
    anchors = bundle.get("anchors")
    requirements = baseline_hlr_out.requirements
    if (
        not isinstance(anchors, list)
        or len(results) != len(requirements)
        or len(anchors) != len(requirements)
    ):
        raise ReferenceAdapterError("resolution_alignment_failed")

    for index, result in enumerate(results):
        if not isinstance(result, dict):
            raise ReferenceAdapterError("resolution_alignment_failed")
        expected_req_key = f"main:{index}"
        expected_hlr_id = requirements[index].requirement_id
        if result.get("req_key") != expected_req_key:
            raise ReferenceAdapterError("resolution_alignment_failed")
        if result.get("hlr_id") != expected_hlr_id:
            raise ReferenceAdapterError("resolution_alignment_failed")
        if "ordinal" in result and result.get("ordinal") != index:
            raise ReferenceAdapterError("resolution_alignment_failed")
        if result.get("status") not in ALLOWED_RESULT_STATUSES:
            raise ReferenceAdapterError("resolution_schema_invalid")
        anchor = anchors[index]
        if (
            not isinstance(anchor, dict)
            or anchor.get("req_key") != expected_req_key
            or anchor.get("hlr_id") != expected_hlr_id
            or anchor.get("ordinal") != index
        ):
            raise ReferenceAdapterError("resolution_alignment_failed")


def _safe_warnings(value: Any) -> list[dict]:
    warnings = []
    for warning in value or []:
        if isinstance(warning, dict):
            safe = {
                k: warning.get(k)
                for k in ("code", "doc_id", "row_key")
                if k in warning
            }
            if safe:
                warnings.append(safe)
    return warnings


_SAFE_LOCATOR_STRING_FIELDS = (
    "sheet",
    "range",
    "header",
    "cell",
    "section",
    "paragraph",
    "block_id",
)
_SAFE_LOCATOR_INT_MINIMUMS = (
    ("table_index", 0),
    ("row", 1),
    ("col", 1),
    ("header_row", 1),
    ("header_col", 1),
)


def _safe_locator_fields(locator: Any) -> dict:
    """Return only whitelisted, well-typed locator fields.

    Excel locators use string fields; Word locators additionally carry a
    non-negative ``table_index`` and positive 1-based row/column integers.
    Booleans and numeric strings are not accepted as integers.
    """
    if not isinstance(locator, dict):
        return {}
    safe: dict = {}
    for key in _SAFE_LOCATOR_STRING_FIELDS:
        value = locator.get(key)
        if isinstance(value, str) and value:
            safe[key] = value
    for key, minimum in _SAFE_LOCATOR_INT_MINIMUMS:
        value = locator.get(key)
        if type(value) is int and value >= minimum:
            safe[key] = value
    return safe


_SIDECAR_TEXT_LIMITS: dict[str, int] = {
    "source_req_key": 128,
    "source_hlr_id": 128,
    "source_ref_id": 64,
    "subject": 200,
    "attribute": 128,
    "raw_value": 512,
    "unit": 32,
    "row_key": 256,
    "identity_value": 128,
    "header": 128,
    "column_key": 128,
    "surface": 128,
    "matched_item": 128,
}
_INHERITED_ROLES = frozenset({"explanatory", "referential"})
_INHERITED_REASONS = frozenset(
    {"INHERITED_ROWS", "INHERITED_PARTIAL", "INHERITED_POINTER_ONLY"}
)
_INHERITED_DIAGNOSTIC_CODES = frozenset(
    {
        "INHERITED_IDENTITY_CONFLICT",
        "INHERITED_AMBIGUOUS_MATCH",
        "INHERITED_TRUNCATED_ROWS",
        "INHERITED_TRUNCATED_FIELDS",
        "INHERITED_DUPLICATE_ROWS_COLLAPSED",
    }
)
_INHERITED_DEMAND_KINDS = frozenset(
    {"technical_token", "quoted_literal", "enumerated_item"}
)
_SIDECAR_IDENTITY_FIELDS = (
    "signal",
    "channel",
    "direction",
    "device",
    "parameter",
    "label",
)
_SIDECAR_LOCATOR_STRING_LIMITS = {
    "doc_id": 128,
    "sheet": 128,
    "range": 128,
    "header": 128,
    "cell": 64,
    "section": 128,
    "paragraph": 64,
    "block_id": 128,
}
_MAX_INHERITED_ROWS = 100
_MAX_INHERITED_ASSERTIONS_PER_ROW = 64
_MAX_INHERITED_ASSERTIONS = 200
_MAX_INHERITED_UNMATCHED = 50
_MAX_INHERITED_DIAGNOSTICS = 50
_MAX_INHERITED_ROW_TEXT_ITEMS = 100


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _safe_sidecar_text(value: Any, limit: int) -> str | None:
    """Strict single-line sidecar text: every C0 control and DEL is rejected.

    Used for identifiers, headers, attributes, column keys, units, locators and
    the legacy (``extended=False``) matching baseline.  Raw table cell values
    for the new full evidence use ``_safe_sidecar_raw_value`` instead.
    """
    if not isinstance(value, str) or len(value) > limit:
        return None
    if _has_control_chars(value):
        return None
    cleaned = value.strip()
    return cleaned or None


def _safe_sidecar_raw_value(value: Any, limit: int) -> str | None:
    """Validate a raw table cell value for the new full inherited evidence.

    Legitimate table cells may span multiple lines.  CRLF and lone CR are
    normalised to ``\\n``; interior ``\\n`` and ``\\t`` are kept exactly as
    formatting whitespace (only outer whitespace is stripped).  NUL, every
    other C0 control (``\\x00-\\x08``, ``\\x0b``, ``\\x0c``, ``\\x0e-\\x1f``)
    and DEL are rejected, as are non-str, overlong and blank values.  The
    legacy matching baseline never uses this helper.
    """
    if not isinstance(value, str) or len(value) > limit:
        return None
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    for ch in normalized:
        code = ord(ch)
        if code == 127 or (code < 32 and code not in (9, 10)):
            return None
    cleaned = normalized.strip()
    return cleaned or None


def _safe_sidecar_locator(locator: Any) -> dict | None:
    if not isinstance(locator, dict):
        return None
    doc_id = _safe_sidecar_text(
        locator.get("doc_id"), _SIDECAR_LOCATOR_STRING_LIMITS["doc_id"]
    )
    if doc_id is None:
        return None
    safe: dict = {"doc_id": doc_id}
    for key in _SAFE_LOCATOR_STRING_FIELDS:
        value = _safe_sidecar_text(
            locator.get(key), _SIDECAR_LOCATOR_STRING_LIMITS.get(key, 128)
        )
        if value is not None:
            safe[key] = value
    for key, minimum in _SAFE_LOCATOR_INT_MINIMUMS:
        value = locator.get(key)
        if type(value) is int and value >= minimum:
            safe[key] = value
    return safe


def _is_inherited_ref(ref: Any) -> bool:
    if not isinstance(ref, dict):
        return False
    if "inherited_from" in ref or "inherited_rows" in ref:
        return True
    reason_code = ref.get("reason_code")
    return isinstance(reason_code, str) and reason_code.startswith("INHERITED_")


def _safe_inherited_from(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    source_req_key = _safe_sidecar_text(
        raw.get("source_req_key"), _SIDECAR_TEXT_LIMITS["source_req_key"]
    )
    source_hlr_id = _safe_sidecar_text(
        raw.get("source_hlr_id"), _SIDECAR_TEXT_LIMITS["source_hlr_id"]
    )
    source_ref_id = _safe_sidecar_text(
        raw.get("source_ref_id"), _SIDECAR_TEXT_LIMITS["source_ref_id"]
    )
    subject = _safe_sidecar_text(raw.get("subject"), _SIDECAR_TEXT_LIMITS["subject"])
    if (
        source_req_key is None
        or source_hlr_id is None
        or source_ref_id is None
        or subject is None
    ):
        return None
    direction_raw = raw.get("direction")
    if not isinstance(direction_raw, str):
        return None
    direction = direction_raw.strip()
    if direction not in ("", "外入", "外出"):
        direction = ""
    return {
        "source_req_key": source_req_key,
        "source_hlr_id": source_hlr_id,
        "source_ref_id": source_ref_id,
        "subject": subject,
        "direction": direction,
    }


def _safe_inherited_candidates(raw: Any) -> list[dict]:
    if not isinstance(raw, (list, tuple)):
        return []
    candidates: list[dict] = []
    for candidate in raw:
        safe = _safe_sidecar_locator(candidate)
        if safe is not None:
            candidates.append(safe)
    return candidates


def _safe_inherited_identity(raw: Any) -> dict:
    if not isinstance(raw, dict):
        return {}
    identity: dict = {}
    for key in _SIDECAR_IDENTITY_FIELDS:
        value = _safe_sidecar_text(
            raw.get(key), _SIDECAR_TEXT_LIMITS["identity_value"]
        )
        if value is not None:
            identity[key] = value
    return identity


def _safe_inherited_text_items(
    raw: Any, limit_key: str, max_items: int, *, dedupe: bool = True
) -> list[str]:
    """Keep only bounded, printable text items from a raw list field."""
    if not isinstance(raw, (list, tuple)):
        return []
    limit = _SIDECAR_TEXT_LIMITS[limit_key]
    items: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if len(items) >= max_items:
            break
        safe = _safe_sidecar_text(item, limit)
        if safe is None:
            continue
        if dedupe:
            if safe in seen:
                continue
            seen.add(safe)
        items.append(safe)
    return items


def _safe_inherited_assertion(
    raw: Any, target_doc_id: str, *, extended: bool = True
) -> dict | None:
    if not isinstance(raw, dict):
        return None
    attribute = _safe_sidecar_text(raw.get("attribute"), _SIDECAR_TEXT_LIMITS["attribute"])
    # Only the new full evidence (extended=True) accepts legitimate multi-line
    # table cell values for raw_value.  Every other field stays strict
    # single-line, and the legacy matching baseline (extended=False) keeps the
    # exact old _safe_sidecar_text behaviour (newline rejected).
    raw_value_parser = (
        _safe_sidecar_raw_value if extended else _safe_sidecar_text
    )
    raw_value = raw_value_parser(
        raw.get("raw_value"), _SIDECAR_TEXT_LIMITS["raw_value"]
    )
    if attribute is None or raw_value is None:
        return None
    raw_unit = raw.get("unit")
    if raw_unit is None:
        unit = ""
    else:
        if not isinstance(raw_unit, str) or len(raw_unit) > _SIDECAR_TEXT_LIMITS["unit"]:
            return None
        if _has_control_chars(raw_unit):
            return None
        unit = raw_unit.strip()
    locator = _safe_sidecar_locator(raw.get("locator"))
    if locator is None or locator.get("doc_id") != target_doc_id:
        return None
    out = {
        "attribute": attribute,
        "raw_value": raw_value,
        "unit": unit,
        "locator": locator,
    }
    if not extended:
        # Legacy baseline rows must keep their exact old shape.
        return out
    # Optional new fields: invalid values are dropped without invalidating
    # the legacy-required fields, and absent values never become empty keys.
    header = _safe_sidecar_text(raw.get("header"), _SIDECAR_TEXT_LIMITS["header"])
    if header is not None:
        out["header"] = header
    column_key = _safe_sidecar_text(
        raw.get("column_key"), _SIDECAR_TEXT_LIMITS["column_key"]
    )
    if column_key is not None:
        out["column_key"] = column_key
    return out


def _safe_inherited_rows(
    raw_rows: Any, target_doc_id: str, *, extended: bool = True
) -> tuple[list[dict], bool]:
    if not isinstance(raw_rows, (list, tuple)):
        return [], False
    rows: list[dict] = []
    dropped = False
    total_assertions = 0
    for raw_row in raw_rows:
        if len(rows) >= _MAX_INHERITED_ROWS:
            dropped = True
            break
        if not isinstance(raw_row, dict):
            dropped = True
            continue
        row_key = _safe_sidecar_text(raw_row.get("row_key"), _SIDECAR_TEXT_LIMITS["row_key"])
        if row_key is None:
            dropped = True
            continue
        raw_assertions = raw_row.get("assertions")
        if not isinstance(raw_assertions, (list, tuple)):
            dropped = True
            continue
        row_assertions: list[dict] = []
        for raw_assertion in raw_assertions:
            if (
                len(row_assertions) >= _MAX_INHERITED_ASSERTIONS_PER_ROW
                or total_assertions >= _MAX_INHERITED_ASSERTIONS
            ):
                dropped = True
                break
            assertion = _safe_inherited_assertion(
                raw_assertion, target_doc_id, extended=extended
            )
            if assertion is None:
                dropped = True
                continue
            row_assertions.append(assertion)
            total_assertions += 1
        if not row_assertions:
            dropped = True
            continue
        safe_row: dict = {
            "row_key": row_key,
            "identity": _safe_inherited_identity(raw_row.get("identity")),
            "assertions": row_assertions,
        }
        if extended:
            matched_items = _safe_inherited_text_items(
                raw_row.get("matched_items"),
                "matched_item",
                _MAX_INHERITED_ROW_TEXT_ITEMS,
            )
            if matched_items:
                safe_row["matched_items"] = matched_items
            source_row_keys = _safe_inherited_text_items(
                raw_row.get("source_row_keys"),
                "row_key",
                _MAX_INHERITED_ROW_TEXT_ITEMS,
            )
            if source_row_keys:
                safe_row["source_row_keys"] = source_row_keys
        rows.append(safe_row)
    return rows, dropped


def _safe_inherited_matching_rows(raw_rows: Any, target_doc_id: str) -> list[dict]:
    """Sanitize legacy baseline rows for matching; old row shape only."""
    rows, _dropped = _safe_inherited_rows(
        raw_rows, target_doc_id, extended=False
    )
    return rows


def _safe_inherited_unmatched(raw: Any) -> list[dict]:
    """Keep bounded, whitelisted demand candidates that found no table row."""
    if not isinstance(raw, (list, tuple)):
        return []
    items: list[dict] = []
    for entry in raw:
        if len(items) >= _MAX_INHERITED_UNMATCHED:
            break
        if not isinstance(entry, dict):
            continue
        surface = _safe_sidecar_text(
            entry.get("surface"), _SIDECAR_TEXT_LIMITS["surface"]
        )
        kind = entry.get("kind")
        if (
            surface is None
            or not isinstance(kind, str)
            or kind not in _INHERITED_DEMAND_KINDS
        ):
            continue
        items.append({"surface": surface, "kind": kind})
    return items


def _safe_inherited_diagnostics(raw: Any) -> list[dict]:
    """Keep bounded diagnostics with a fixed code whitelist and safe row keys."""
    if not isinstance(raw, (list, tuple)):
        return []
    items: list[dict] = []
    for entry in raw:
        if len(items) >= _MAX_INHERITED_DIAGNOSTICS:
            break
        if not isinstance(entry, dict):
            continue
        code = entry.get("code")
        if not isinstance(code, str) or code not in _INHERITED_DIAGNOSTIC_CODES:
            continue
        row_keys = _safe_inherited_text_items(
            entry.get("row_keys"), "row_key", _MAX_INHERITED_ROW_TEXT_ITEMS
        )
        items.append({"code": code, "row_keys": row_keys})
    return items


def _safe_inherited_scope(raw_scope: Any) -> list[str]:
    if not isinstance(raw_scope, (list, tuple)):
        return []
    scope: list[str] = []
    for item in raw_scope:
        safe = _safe_sidecar_text(item, 128)
        if safe is not None:
            scope.append(safe)
    return scope


def _safe_inherited_ref(ref: dict) -> dict | None:
    role = ref.get("role")
    if not isinstance(role, str) or role not in _INHERITED_ROLES:
        return None
    if ref.get("status") != "resolved":
        return None
    ref_id = _safe_sidecar_text(ref.get("ref_id"), _SIDECAR_TEXT_LIMITS["source_ref_id"])
    if ref_id is None:
        return None
    inherited_from = _safe_inherited_from(ref.get("inherited_from"))
    if inherited_from is None:
        return None
    candidates = _safe_inherited_candidates(ref.get("candidates"))
    if not candidates:
        return None
    target_doc_id = candidates[0]["doc_id"]
    reason_raw = ref.get("reason_code")
    reason = reason_raw.strip() if isinstance(reason_raw, str) else ""
    rows, dropped = _safe_inherited_rows(ref.get("inherited_rows"), target_doc_id)
    # Baseline matching rows are validated separately from the new full rows.
    # Only the key presence distinguishes a new artifact (explicit key, even
    # empty/malformed -> fail closed as []) from a legacy artifact (key absent
    # -> units falls back to legacy inherited_rows).
    has_matching_rows = "inherited_matching_rows" in ref
    matching_rows = (
        _safe_inherited_matching_rows(ref.get("inherited_matching_rows"), target_doc_id)
        if has_matching_rows
        else None
    )
    if reason == "INHERITED_POINTER_ONLY":
        effective_reason = "INHERITED_POINTER_ONLY"
        rows = []
    elif reason == "INHERITED_ROWS":
        if not rows:
            effective_reason = "INHERITED_POINTER_ONLY"
        elif dropped:
            effective_reason = "INHERITED_PARTIAL"
        else:
            effective_reason = "INHERITED_ROWS"
    else:
        effective_reason = "INHERITED_PARTIAL" if rows else "INHERITED_POINTER_ONLY"
    out: dict = {
        "ref_id": ref_id,
        "role": role,
        "status": "resolved",
        "scope": _safe_inherited_scope(ref.get("scope")),
        "candidates": candidates,
        "reason_code": effective_reason,
        "evidence_ids": [],
        "inherited_from": inherited_from,
    }
    if rows:
        out["inherited_rows"] = rows
    if has_matching_rows:
        # Never cleared or downgraded by the new full rows/reason code:
        # this is the frozen D1/D2 matching baseline.
        out["inherited_matching_rows"] = matching_rows
    unmatched = _safe_inherited_unmatched(ref.get("inherited_unmatched"))
    if unmatched:
        out["inherited_unmatched"] = unmatched
    diagnostics = _safe_inherited_diagnostics(ref.get("inherited_diagnostics"))
    if diagnostics:
        out["inherited_diagnostics"] = diagnostics
    return out


def _safe_ref(ref: Any) -> dict | None:
    if not isinstance(ref, dict):
        return None
    if _is_inherited_ref(ref):
        return _safe_inherited_ref(ref)
    out: dict = {}
    for key in ("ref_id", "role", "status", "scope", "reason_code", "missing", "evidence_ids"):
        if key in ref:
            out[key] = ref.get(key)
    candidates = []
    for cand in ref.get("candidates") or []:
        if isinstance(cand, dict):
            safe_candidate = {
                k: cand.get(k)
                for k in ("doc_id", "evidence_ids", "row_key", "ref_id")
                if k in cand
            }
            safe_candidate.update(_safe_locator_fields(cand))
            candidates.append(safe_candidate)
    out["candidates"] = candidates
    warnings = _safe_warnings(ref.get("warnings"))
    if warnings:
        out["warnings"] = warnings
    return out


def _explicit_refs(result: Any) -> list[Any]:
    """Project a result onto explicit refs only (no inherited sidecar)."""
    if not isinstance(result, dict):
        return []
    raw_refs = result.get("refs")
    if not isinstance(raw_refs, list):
        return []
    return [ref for ref in raw_refs if not _is_inherited_ref(ref)]


def _build_inheritance_statistics(resolution: dict | None) -> dict[str, int]:
    inherited: set[str] = set()
    rows_verified: set[str] = set()
    partial: set[str] = set()
    pointer_only: set[str] = set()
    results = resolution.get("results") if isinstance(resolution, dict) else None
    if isinstance(results, list):
        for result in results:
            if not isinstance(result, dict):
                continue
            req_key = result.get("req_key")
            if not isinstance(req_key, str) or not req_key:
                continue
            reasons: set[str] = set()
            raw_refs = result.get("refs")
            if isinstance(raw_refs, list):
                for raw_ref in raw_refs:
                    safe = _safe_ref(raw_ref)
                    if not isinstance(safe, dict) or "inherited_from" not in safe:
                        continue
                    inherited.add(req_key)
                    reason = safe.get("reason_code")
                    if reason in _INHERITED_REASONS:
                        reasons.add(reason)
            if "INHERITED_ROWS" in reasons:
                rows_verified.add(req_key)
            if "INHERITED_PARTIAL" in reasons:
                partial.add(req_key)
            if reasons and reasons == {"INHERITED_POINTER_ONLY"}:
                pointer_only.add(req_key)
    return {
        "inherited_requirements": len(inherited),
        "rows_verified_requirements": len(rows_verified),
        "partial_requirements": len(partial),
        "pointer_only_requirements": len(pointer_only),
    }


def _duplicate_row_count(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def _build_coverage(resolution: dict | None) -> dict:
    requirements: dict[str, dict] = {}
    totals = {
        "expected_rows": 0,
        "processed_rows": 0,
        "unmatched_rows": 0,
        "pending_rows": 0,
        "duplicate_rows": 0,
        "duplicate_row_keys": 0,
        "out_of_scope_rows": 0,
    }
    if not isinstance(resolution, dict):
        return {"requirements": requirements, "totals": totals}
    for result in resolution.get("results") or []:
        if not isinstance(result, dict):
            continue
        req_key = result.get("req_key")
        if not isinstance(req_key, str) or not req_key:
            continue
        ledger = compute_row_ledger(result)
        requirements[req_key] = ledger
        for key in totals:
            totals[key] += ledger[key]
    return {"requirements": requirements, "totals": totals}


def _build_evidence_view(resolution: dict | None) -> dict:
    coverage = _build_coverage(resolution)
    by_req_key: dict[str, dict] = {}
    if isinstance(resolution, dict):
        for result in resolution.get("results") or []:
            if not isinstance(result, dict):
                continue
            req_key = result.get("req_key")
            if not isinstance(req_key, str) or not req_key:
                continue
            refs = [
                safe
                for safe in (_safe_ref(ref) for ref in result.get("refs") or [])
                if safe is not None
            ]
            evidence = []
            for item in result.get("evidence") or []:
                if not isinstance(item, dict):
                    continue
                evidence.append(
                    {
                        k: item.get(k)
                        for k in (
                            "evidence_id",
                            "ref_id",
                            "row_key",
                            "identity",
                            "chain",
                            "assertions",
                        )
                        if k in item
                    }
                )
            groups = []
            for group in result.get("groups") or []:
                if not isinstance(group, dict):
                    continue
                groups.append(
                    {
                        k: group.get(k)
                        for k in ("group_id", "row_keys", "evidence_ids")
                        if k in group
                    }
                )
            by_req_key[req_key] = {
                "hlr_id": result.get("hlr_id"),
                "status": result.get("status"),
                "critical_unresolved": result.get("critical_unresolved") is True,
                "expected_row_keys": list(result.get("expected_row_keys") or []),
                "refs": refs,
                "evidence": evidence,
                "groups": groups,
            }
            result_warnings = _safe_warnings(result.get("warnings"))
            if result_warnings:
                by_req_key[req_key]["warnings"] = result_warnings
    view: dict = {"by_req_key": by_req_key, "coverage": coverage}
    inheritance_stats = _build_inheritance_statistics(resolution)
    if inheritance_stats["inherited_requirements"] > 0:
        view["inheritance"] = inheritance_stats
    return view


def _result_gap_codes(result: dict) -> set[str]:
    codes: set[str] = set()
    for ref in result.get("refs") or []:
        if not isinstance(ref, dict):
            continue
        if ref.get("status") != "resolved":
            reason_code = ref.get("reason_code")
            if isinstance(reason_code, str) and reason_code:
                codes.add(reason_code)
            for warning in ref.get("warnings") or []:
                if isinstance(warning, dict) and isinstance(warning.get("code"), str):
                    codes.add(warning["code"])
    for warning in result.get("warnings") or []:
        if isinstance(warning, dict) and isinstance(warning.get("code"), str):
            codes.add(warning["code"])
    if not codes:
        status = result.get("status")
        if isinstance(status, str) and status not in ("none", "resolved"):
            codes.add(status.upper())
    return codes


def _result_is_gap(result: dict) -> bool:
    if result.get("critical_unresolved") is True:
        return True
    status = result.get("status")
    if status in {"partial", "ambiguous", "missing", "conflict", "unsupported"}:
        return True
    if status not in {"none", "resolved"}:
        return True
    for ref in result.get("refs") or []:
        if (
            isinstance(ref, dict)
            and ref.get("role") == "normative"
            and ref.get("status") != "resolved"
        ):
            return True
    return False


def _attachment_permission_map(attachment_snapshots: list[dict]) -> dict[str, dict]:
    permissions: dict[str, dict] = {
        "main": {"model_allowed": True, "report_allowed": True}
    }
    for snap in attachment_snapshots or []:
        if not isinstance(snap, dict):
            continue
        doc_id = snap.get("doc_id")
        if not isinstance(doc_id, str) or not doc_id:
            continue
        if snap.get("selected") is True:
            permissions[doc_id] = {
                "model_allowed": snap.get("model_allowed") is True,
                "report_allowed": snap.get("report_allowed") is True,
            }
        else:
            permissions[doc_id] = {
                "model_allowed": False,
                "report_allowed": False,
            }
    return permissions


def _stat_evidence_doc_ids(evidence: dict) -> set[str]:
    docs: set[str] = set()
    fallback = ""
    for key in ("source_doc_id", "doc_id"):
        doc_id = evidence.get(key)
        if isinstance(doc_id, str) and doc_id:
            fallback = doc_id
            break
    if not fallback:
        row_key = evidence.get("row_key")
        if isinstance(row_key, str) and "/" in row_key:
            fallback = row_key.split("/", 1)[0]
    if not fallback:
        for chain in evidence.get("chain") or []:
            if isinstance(chain, dict) and isinstance(chain.get("doc_id"), str):
                fallback = chain["doc_id"]
                break
    found = False
    for field_name in ("assertions", "structured_sources", "structured"):
        value = evidence.get(field_name)
        raws: list[Any] = []
        if isinstance(value, list):
            raws = [item for item in value if isinstance(item, dict)]
        elif isinstance(value, dict):
            if any(
                key in value
                for key in ("attribute", "name", "field", "raw_value", "value")
            ):
                raws = [value]
            else:
                for item in value.values():
                    raws.append(item if isinstance(item, dict) else {})
        for raw in raws:
            found = True
            locator = raw.get("locator")
            doc_id = locator.get("doc_id") if isinstance(locator, dict) else None
            if not isinstance(doc_id, str) or not doc_id:
                doc_id = fallback
            if doc_id:
                docs.add(doc_id)
    if not found and fallback:
        docs.add(fallback)
    return docs


def _result_permission_codes(result: dict, permissions: dict[str, dict]) -> set[str]:
    codes: set[str] = set()
    for evidence in result.get("evidence") or []:
        if not isinstance(evidence, dict):
            continue
        for doc_id in _stat_evidence_doc_ids(evidence):
            perm = permissions.get(doc_id)
            if not isinstance(perm, dict):
                perm = {"model_allowed": False, "report_allowed": False}
            if perm.get("model_allowed") is not True:
                codes.add("MODEL_DISALLOWED")
            if perm.get("report_allowed") is not True:
                codes.add("REPORT_DISALLOWED")
    return codes


def _empty_coverage() -> dict:
    return {
        "requirements": {},
        "totals": {
            "expected_rows": 0,
            "processed_rows": 0,
            "unmatched_rows": 0,
            "pending_rows": 0,
            "duplicate_rows": 0,
            "duplicate_row_keys": 0,
            "out_of_scope_rows": 0,
        },
    }


def _build_statistics(
    *,
    resolution: dict | None,
    failure: dict | None,
    parse_fingerprint: str,
    resolution_fingerprint: str,
    options: dict,
    attachment_snapshots: list[dict],
    bundle: dict,
    a_versions: dict,
    baseline_hlr_out: HLROutput,
) -> dict:
    results = resolution.get("results") if isinstance(resolution, dict) else []
    results = results if isinstance(results, list) else []
    status_counts: dict[str, int] = {}
    gap_reason_counts: dict[str, int] = {}
    affected = 0
    resolved_count = 0
    gap_count = 0
    critical_count = 0
    permissions_map = _attachment_permission_map(attachment_snapshots)
    for result in results:
        if not isinstance(result, dict):
            continue
        status = result.get("status")
        if isinstance(status, str):
            status_counts[status] = status_counts.get(status, 0) + 1
        explicit_result = {**result, "refs": _explicit_refs(result)}
        refs = explicit_result.get("refs") if isinstance(explicit_result.get("refs"), list) else []
        critical = result.get("critical_unresolved") is True
        if critical:
            critical_count += 1
        is_affected = bool(refs) or status != "none" or critical
        if not is_affected:
            continue
        affected += 1
        ledger = compute_row_ledger(explicit_result)
        permission_codes = _result_permission_codes(explicit_result, permissions_map)
        coverage_gap = ledger.get("complete") is not True or bool(ledger.get("gap_codes"))
        is_gap = _result_is_gap(explicit_result) or bool(permission_codes) or coverage_gap
        if is_gap:
            gap_count += 1
            codes = (
                set(_result_gap_codes(explicit_result))
                | set(ledger.get("gap_codes") or [])
                | permission_codes
            )
            if not codes:
                codes.add("UNRESOLVED")
            for code in sorted(codes):
                gap_reason_counts[code] = gap_reason_counts.get(code, 0) + 1
        elif status in {"resolved", "none"}:
            resolved_count += 1

    if isinstance(failure, dict) and isinstance(failure.get("code"), str) and failure["code"]:
        failure_code = failure["code"]
        gap_count = max(gap_count, 1)
        gap_reason_counts[failure_code] = gap_reason_counts.get(failure_code, 0) + 1

    summary = {
        "enabled": True,
        "affected_count": affected,
        "resolved_count": resolved_count,
        "gap_count": gap_count,
        "critical_unresolved_count": critical_count,
        "gap_reason_counts": gap_reason_counts,
        "all_verified": failure is None and gap_count == 0,
    }

    selected = [
        snap
        for snap in attachment_snapshots
        if isinstance(snap, dict) and snap.get("selected") is True
    ]
    permissions = {
        "total": len(attachment_snapshots),
        "selected": len(selected),
        "model_allowed": sum(1 for s in selected if s.get("model_allowed") is True),
        "report_allowed": sum(1 for s in selected if s.get("report_allowed") is True),
        "unselected": len(attachment_snapshots) - len(selected),
        "normalization_failed": sum(
            1
            for s in attachment_snapshots
            if isinstance(s, dict)
            and (s.get("normalization") == "failed" or s.get("normalization_error"))
        ),
    }
    bundle_versions = bundle.get("versions") if isinstance(bundle, dict) else None
    bundle_warnings = bundle.get("warnings") if isinstance(bundle, dict) else None
    resolution_warnings = (
        resolution.get("warnings") if isinstance(resolution, dict) else None
    )
    error_codes = []
    if isinstance(failure, dict) and isinstance(failure.get("code"), str):
        error_codes.append(failure["code"])
    statistics = {
        "parse": {
            "requirements": len(baseline_hlr_out.requirements),
            "documents": 1 + len(selected),
            "selected_attachments": len(selected),
            "bundle_warning_count": len(bundle_warnings)
            if isinstance(bundle_warnings, list)
            else 0,
            "a_versions": dict(a_versions),
            "bundle_versions": dict(bundle_versions)
            if isinstance(bundle_versions, dict)
            else {},
        },
        "resolution": {
            "state": "failed" if failure is not None else "complete",
            "result_count": len(results),
            "status_counts": status_counts,
            "warning_count": len(resolution_warnings)
            if isinstance(resolution_warnings, list)
            else 0,
        },
        "summary": summary,
        "permissions": permissions,
        "coverage": _build_coverage(resolution),
        "model_calls": {"count": 0, "cache_hits": 0, "failures": 0},
        "errors": error_codes,
        "fingerprints": {
            "parse": parse_fingerprint,
            "resolution": resolution_fingerprint,
        },
        "options_digest": reference_options_digest(options),
    }
    inheritance_stats = _build_inheritance_statistics(resolution)
    if inheritance_stats["inherited_requirements"] > 0:
        statistics["inheritance"] = inheritance_stats
    return statistics


def _call_resolve(
    service: Any,
    *,
    baseline_hlr_out: HLROutput,
    bundle: dict,
    options: dict,
    invoke: Any,
    check_cancel: Callable[[], None],
) -> Any:
    return service.resolve(
        hlr_out=baseline_hlr_out,
        bundle=bundle,
        options=options,
        invoke=invoke,
        check_cancel=check_cancel,
    )


def run_reference_stage(
    *,
    hlr_path: Path,
    profile: Any,
    attachment_snapshots: list[dict] | None,
    options: dict,
    job_dir: Path,
    job_id: str,
    invoke: Any = None,
    check_cancel: Callable[[], None] | None = None,
    main_snapshot: dict | None = None,
    output_dir: Path | None = None,
) -> ReferenceStageResult:
    """Run or resume the reference parse/resolve stage for one reverse job."""
    check = check_cancel or raise_if_cancelled
    opts = normalize_reference_options(options)
    if not opts["enabled"]:
        raise ReferenceAdapterError("reference_not_enabled")

    job_dir = Path(job_dir)
    output_dir = Path(output_dir) if output_dir is not None else job_dir / "output"
    service = _reference_service()
    a_versions = _service_versions(service)
    check()

    main_path, effective_main, _main_changed = _effective_main(
        job_dir, Path(hlr_path), main_snapshot
    )
    snaps, _attachments_changed = _effective_attachments(job_dir, attachment_snapshots)

    loaded = store.load_reference_artifacts(output_dir)
    reused_parse = False
    reused_resolution = False
    baseline_hlr_out: HLROutput | None = None
    bundle: dict | None = None
    parse_fingerprint: str | None = None

    if loaded is not None:
        stored_bundle_versions = (
            loaded.bundle.get("versions")
            if isinstance(loaded.bundle.get("versions"), dict)
            else {}
        )
        current_parse_fp = store.build_parse_fingerprint(
            job_id=job_id,
            options=opts,
            profile=profile,
            main_snapshot=effective_main,
            attachment_snapshots=snaps,
            a_versions=a_versions,
            bundle_versions=stored_bundle_versions,
        )
        if current_parse_fp == loaded.parse_fingerprint:
            reused_parse = True
            baseline_hlr_out = loaded.baseline_hlr_out
            bundle = loaded.bundle
            parse_fingerprint = current_parse_fp
            current_resolution_fp = store.build_resolution_fingerprint(
                parse_fingerprint=parse_fingerprint,
                options=opts,
                attachment_snapshots=snaps,
                a_versions=a_versions,
                bundle_versions=stored_bundle_versions,
            )
            if (
                loaded.resolution_state == "complete"
                and loaded.resolution is not None
                and current_resolution_fp == loaded.resolution_fingerprint
            ):
                check()
                return ReferenceStageResult(
                    baseline_hlr_out=baseline_hlr_out,
                    bundle=bundle,
                    resolution=loaded.resolution,
                    evidence_view=loaded.evidence_view,
                    statistics=loaded.statistics,
                    parse_fingerprint=parse_fingerprint,
                    resolution_fingerprint=current_resolution_fp,
                    reused_parse=True,
                    reused_resolution=True,
                )

    if not reused_parse:
        approved = approved_attachments_for_service(job_dir, snaps, opts)
        check()
        parse_result = service.parse_inputs(
            hlr_path=main_path,
            profile=profile,
            attachments=approved,
            options=opts,
            check_cancel=check,
        )
        check()
        baseline_hlr_out, bundle = _bundle_from_parse(parse_result)
        bundle_versions = (
            bundle.get("versions") if isinstance(bundle.get("versions"), dict) else {}
        )
        parse_fingerprint = store.build_parse_fingerprint(
            job_id=job_id,
            options=opts,
            profile=profile,
            main_snapshot=effective_main,
            attachment_snapshots=snaps,
            a_versions=a_versions,
            bundle_versions=bundle_versions,
        )

    assert baseline_hlr_out is not None and bundle is not None and parse_fingerprint is not None
    bundle_versions = bundle.get("versions") if isinstance(bundle.get("versions"), dict) else {}
    resolution_fingerprint = store.build_resolution_fingerprint(
        parse_fingerprint=parse_fingerprint,
        options=opts,
        attachment_snapshots=snaps,
        a_versions=a_versions,
        bundle_versions=bundle_versions,
    )

    def _safe_commit_failed(code: str) -> None:
        failure = {"code": code}
        empty_view = {"by_req_key": {}, "coverage": _empty_coverage()}
        stats = _build_statistics(
            resolution=None,
            failure=failure,
            parse_fingerprint=parse_fingerprint,
            resolution_fingerprint=resolution_fingerprint,
            options=opts,
            attachment_snapshots=snaps,
            bundle=bundle,
            a_versions=a_versions,
            baseline_hlr_out=baseline_hlr_out,
        )
        store.write_reference_artifacts(
            output_dir,
            bundle=bundle,
            resolution_state="failed",
            resolution=None,
            failure=failure,
            evidence_view=empty_view,
            statistics=stats,
            parse_fingerprint=parse_fingerprint,
            resolution_fingerprint=resolution_fingerprint,
            baseline_hlr_out=baseline_hlr_out,
            options=opts,
            job_id=job_id,
            a_versions=a_versions,
        )

    failure_code = "resolve_failed"
    try:
        check()
        resolution = _call_resolve(
            service,
            baseline_hlr_out=baseline_hlr_out,
            bundle=bundle,
            options=opts,
            invoke=invoke,
            check_cancel=check,
        )
        check()
        _validate_resolution_alignment(resolution, baseline_hlr_out, bundle)
        evidence_view = _build_evidence_view(resolution)
        statistics = _build_statistics(
            resolution=resolution,
            failure=None,
            parse_fingerprint=parse_fingerprint,
            resolution_fingerprint=resolution_fingerprint,
            options=opts,
            attachment_snapshots=snaps,
            bundle=bundle,
            a_versions=a_versions,
            baseline_hlr_out=baseline_hlr_out,
        )
        check()
    except JobCancelled:
        try:
            _safe_commit_failed("resolve_cancelled")
        except Exception:  # noqa: BLE001 — keep cancellation propagation
            pass
        raise
    except ReferenceAdapterError as exc:
        failure_code = exc.code
        try:
            _safe_commit_failed(failure_code)
        except Exception:  # noqa: BLE001 — keep original failure
            pass
        raise
    except Exception:
        try:
            _safe_commit_failed(failure_code)
        except Exception:  # noqa: BLE001 — keep original failure
            pass
        raise ReferenceAdapterError(failure_code) from None

    store.write_reference_artifacts(
        output_dir,
        bundle=bundle,
        resolution_state="complete",
        resolution=resolution,
        failure=None,
        evidence_view=evidence_view,
        statistics=statistics,
        parse_fingerprint=parse_fingerprint,
        resolution_fingerprint=resolution_fingerprint,
        baseline_hlr_out=baseline_hlr_out,
        options=opts,
        job_id=job_id,
        a_versions=a_versions,
    )
    return ReferenceStageResult(
        baseline_hlr_out=baseline_hlr_out,
        bundle=bundle,
        resolution=resolution,
        evidence_view=evidence_view,
        statistics=statistics,
        parse_fingerprint=parse_fingerprint,
        resolution_fingerprint=resolution_fingerprint,
        reused_parse=reused_parse,
        reused_resolution=reused_resolution,
    )

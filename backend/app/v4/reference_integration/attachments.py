# -*- coding: utf-8 -*-
"""Attachment option parsing, permission snapshots and safe service handoff.

B owns archive storage, normalization, content hashing and permission
enforcement for reverse-task attachments.  Paths never leave the process:
snapshot records store job-relative paths only; errors carry stable reason
codes and ``doc_id`` values, never file names or filesystem paths.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.auth.security_levels import VALID_SECURITY_LEVELS
from app.v4.parsers.zip_entry_normalize import ensure_standard_zip
from app.v4.reference_integration.options import (
    ReferenceValidationError,
    normalize_reference_options,
)

SUPPORTED_ATTACHMENT_EXTENSIONS = frozenset({".docx", ".xlsx"})

_OPTION_KEYS = ("selected", "model_allowed", "report_allowed")
_CHUNK_BYTES = 1024 * 1024


def _default_attachment_option() -> dict:
    return {"selected": False, "model_allowed": False, "report_allowed": False}


def _normalize_option_item(item: object) -> dict:
    if not isinstance(item, dict):
        raise ReferenceValidationError(
            "invalid_attachment_option_item",
            "each attachment option must be a JSON object",
        )
    for key in item:
        if not isinstance(key, str) or key not in _OPTION_KEYS:
            raise ReferenceValidationError(
                "unknown_attachment_option_key",
                f"unknown attachment option: {key!r}",
            )
    out = _default_attachment_option()
    for key, value in item.items():
        if type(value) is not bool:
            raise ReferenceValidationError(
                "invalid_attachment_option_type",
                f"{key} must be a boolean",
            )
        out[key] = value
    return out


def parse_attachment_options_form(raw: str | None, count: int) -> list[dict]:
    """Parse ``attachment_files_options`` (JSON list aligned with uploads).

    Missing/blank input means the legacy archive-only form: every uploaded
    attachment gets ``selected/model_allowed/report_allowed = false``.  When
    present, the list length must equal ``count`` and each item may only carry
    the three strict boolean keys.
    """
    if type(count) is not int or count < 0:
        raise ReferenceValidationError(
            "invalid_attachment_count", "attachment count must be a non-negative integer"
        )
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return [_default_attachment_option() for _ in range(count)]
    if not isinstance(raw, str):
        raise ReferenceValidationError(
            "invalid_attachment_options_payload",
            "attachment_files_options must be a JSON string",
        )
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ReferenceValidationError(
            "invalid_attachment_options_json",
            "attachment_files_options is not valid JSON",
        ) from exc
    if not isinstance(parsed, list):
        raise ReferenceValidationError(
            "invalid_attachment_options_object",
            "attachment_files_options must be a JSON list",
        )
    if len(parsed) != count:
        raise ReferenceValidationError(
            "attachment_options_count_mismatch",
            f"expected {count} attachment options, got {len(parsed)}",
        )
    return [_normalize_option_item(item) for item in parsed]


def validate_attachment_options_for_reference(
    option_items: list[dict], reference_options: dict
) -> list[dict]:
    """Reject explicit permissions while reference resolution is disabled."""
    options = normalize_reference_options(reference_options)
    normalized = [_normalize_option_item(item) for item in option_items]
    if not options["enabled"]:
        if any(
            item["selected"] or item["model_allowed"] or item["report_allowed"]
            for item in normalized
        ):
            raise ReferenceValidationError(
                "reference_disabled_permissions",
                "attachment permissions cannot be enabled when reference resolution is disabled",
            )
    return normalized


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _safe_sha256(path: Path) -> str | None:
    try:
        return _sha256_file(path)
    except OSError:
        return None


def _rel_path(job_dir: Path, path: Path) -> str:
    root = job_dir.resolve()
    resolved = path.resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def _in_job_dir(job_dir: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(job_dir.resolve())
        return True
    except ValueError:
        return False


def _normalize_supported(path: Path) -> tuple[Path, str | None, str, str | None]:
    """Normalize a supported OOXML file and hash the file actually parsed.

    Normalization failure is isolated: B keeps the original file as the service
    path, hashes its raw bytes when readable, and records a stable safe code.
    A will then see the original file and isolate its own attachment error.
    """
    try:
        actual, normalized = ensure_standard_zip(path)
        return actual, _sha256_file(actual), ("normalized" if normalized else "original"), None
    except Exception:  # noqa: BLE001 — isolate any normalization failure
        return path, _safe_sha256(path), "failed", "attachment_normalization_failed"


def build_main_snapshot(
    job_dir: Path,
    hlr_path: Path,
    *,
    reference_options: dict,
    enabled: bool,
) -> dict | None:
    """Snapshot/hash the main HLR file when reference resolution is enabled.

    Disabled runs keep the legacy behavior and return ``None``.
    """
    options = normalize_reference_options(reference_options)
    if not enabled or not options["enabled"]:
        return None
    original = Path(hlr_path)
    supported = original.suffix.lower() in SUPPORTED_ATTACHMENT_EXTENSIONS
    rel = _rel_path(job_dir, original)
    if supported:
        actual, sha, normalization, error = _normalize_supported(original)
        service_rel = _rel_path(job_dir, actual)
    else:
        sha = _safe_sha256(original)
        normalization = "unsupported_format"
        error = None
        service_rel = rel
    return {
        "doc_id": "main",
        "name": original.name,
        "path": rel,
        "service_path": service_rel,
        "size": original.stat().st_size if original.is_file() else 0,
        "sha256": sha,
        "supported": supported,
        "normalization": normalization,
        "normalization_error": error,
    }


def build_attachment_snapshots(
    *,
    job_dir: Path,
    uploaded: list[dict],
    option_items: list[dict] | None,
    security_levels: list[str],
    reference_options: dict,
    enabled: bool,
) -> list[dict]:
    """Build stable, ordered attachment snapshot records for the manifest.

    Original uploads stay in ``path`` for history/admin download.  The file
    actually handed to A is referenced by ``service_path`` (normalized copy
    for supported OOXML, original path for unsupported formats).
    """
    options = normalize_reference_options(reference_options)
    count = len(uploaded)
    if option_items is None:
        items = [_default_attachment_option() for _ in range(count)]
    else:
        items = [_normalize_option_item(item) for item in option_items]
        if len(items) != count:
            raise ReferenceValidationError(
                "attachment_options_count_mismatch",
                f"expected {count} attachment options, got {len(items)}",
            )
    if len(security_levels) != count:
        raise ReferenceValidationError(
            "attachment_security_levels_mismatch",
            f"expected {count} attachment security levels, got {len(security_levels)}",
        )
    for level in security_levels:
        if level not in VALID_SECURITY_LEVELS:
            raise ReferenceValidationError(
                "attachment_security_invalid",
                "attachment security_level is invalid",
            )

    is_enabled = bool(enabled)
    if not is_enabled and any(
        item["selected"] or item["model_allowed"] or item["report_allowed"]
        for item in items
    ):
        raise ReferenceValidationError(
            "reference_disabled_permissions",
            "attachment permissions cannot be enabled when reference resolution is disabled",
        )

    snapshots: list[dict] = []
    for index, (record, item, level) in enumerate(
        zip(uploaded, items, security_levels)
    ):
        doc_id = f"att-{index}"
        rel = str(record.get("path") or "")
        original = Path(job_dir) / rel
        supported = original.suffix.lower() in SUPPORTED_ATTACHMENT_EXTENSIONS
        selected = bool(item["selected"])
        model_allowed = bool(item["model_allowed"]) if selected else False
        report_allowed = bool(item["report_allowed"]) if selected else False
        size = record.get("size")
        if not isinstance(size, int) or isinstance(size, bool):
            size = original.stat().st_size if original.is_file() else 0

        sha256: str | None = None
        service_rel = rel
        normalization: str
        error: str | None = None

        if not is_enabled:
            normalization = "disabled"
        elif not selected:
            normalization = "unselected"
        elif supported:
            actual, sha256, normalization, error = _normalize_supported(original)
            service_rel = _rel_path(job_dir, actual)
        else:
            # Unsupported format (e.g. .pdf): no ZIP normalization; raw bytes
            # and original path are handed to A, which detects unsupported
            # before opening and isolates it as a warning/status.
            sha256 = _safe_sha256(original)
            normalization = "unsupported_format"

        snapshots.append(
            {
                "doc_id": doc_id,
                "index": index,
                "name": str(record.get("name") or original.name),
                "path": rel,
                "service_path": service_rel,
                "size": size,
                "sha256": sha256,
                "security_level": level,
                "selected": selected,
                "model_allowed": model_allowed,
                "report_allowed": report_allowed,
                "supported": supported,
                "normalization": normalization,
                "normalization_error": error,
            }
        )
    return snapshots


def approved_attachments_for_service(
    job_dir: Path, snapshots: list[dict], reference_options: dict
) -> list[dict]:
    """Return only enabled+selected attachments in A's in-process contract."""
    options = normalize_reference_options(reference_options)
    if not options["enabled"]:
        return []
    approved: list[dict] = []
    root = Path(job_dir).resolve()
    for snap in snapshots or []:
        if not isinstance(snap, dict) or snap.get("selected") is not True:
            continue
        service_rel = snap.get("service_path") or snap.get("path")
        if not isinstance(service_rel, str) or not service_rel:
            continue
        path = (root / service_rel).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            continue
        approved.append(
            {
                "doc_id": str(snap.get("doc_id") or ""),
                "name": str(snap.get("name") or ""),
                "path": path,
                "sha256": str(snap.get("sha256") or ""),
                "model_allowed": snap.get("model_allowed") is True,
                "report_allowed": snap.get("report_allowed") is True,
            }
        )
    return approved


def recheck_attachment_snapshot(
    job_dir: Path, snapshots: list[dict]
) -> tuple[list[dict], list[dict], bool]:
    """Re-verify snapshot files/permissions before resuming.

    Returns ``(valid_snapshots, safe_errors, invalidates_resolution)``.
    Errors only carry ``doc_id`` and a stable ``code``.  Unselected archive
    files are checked for existence but never opened/read; only selected
    attachment changes or failures invalidate previously resolved evidence.
    """
    root = Path(job_dir).resolve()
    valid: list[dict] = []
    errors: list[dict] = []
    invalidate = False

    def _err(doc_id: str, code: str) -> None:
        errors.append({"doc_id": doc_id, "code": code})

    for index, snap in enumerate(snapshots or []):
        if not isinstance(snap, dict):
            _err(f"att-{index}", "attachment_snapshot_invalid")
            invalidate = True
            continue
        doc_id = snap.get("doc_id")
        doc_label = doc_id if isinstance(doc_id, str) and doc_id else f"att-{index}"
        ok = True
        selected = snap.get("selected")
        model_allowed = snap.get("model_allowed")
        report_allowed = snap.get("report_allowed")
        if (
            type(selected) is not bool
            or type(model_allowed) is not bool
            or type(report_allowed) is not bool
            or (not selected and (model_allowed or report_allowed))
        ):
            _err(doc_label, "attachment_permissions_invalid")
            ok = False
            if selected is not False:
                invalidate = True

        level = snap.get("security_level")
        if level not in VALID_SECURITY_LEVELS:
            _err(doc_label, "attachment_security_invalid")
            ok = False
            if selected is True:
                invalidate = True

        service_rel = snap.get("service_path") or snap.get("path")
        if not isinstance(service_rel, str) or not service_rel:
            _err(doc_label, "attachment_path_invalid")
            ok = False
            if selected is True:
                invalidate = True
            continue
        path = (root / service_rel).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            _err(doc_label, "attachment_path_invalid")
            ok = False
            if selected is True:
                invalidate = True
            continue
        if not path.is_file():
            _err(doc_label, "attachment_missing")
            ok = False
            if selected is True:
                invalidate = True
            continue

        # Unselected/archive files are not read for hashing.
        if selected is True:
            try:
                actual_sha = _sha256_file(path)
            except OSError:
                _err(doc_label, "attachment_unreadable")
                ok = False
                invalidate = True
                continue
            expected = snap.get("sha256")
            if not isinstance(expected, str) or not expected:
                _err(doc_label, "attachment_sha_missing")
                ok = False
                invalidate = True
            elif actual_sha != expected:
                _err(doc_label, "attachment_sha_mismatch")
                ok = False
                invalidate = True
        if ok:
            valid.append(dict(snap))
    return valid, errors, invalidate

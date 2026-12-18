# -*- coding: utf-8 -*-
"""Atomic storage, validation and fingerprints for the four reference artifacts.

The four JSON files are internal task artifacts under ``output/``.  They are
never part of the public download list and must never be mixed across
commits: every document carries the same ``commit`` block, and the loader
recomputes the canonical payload digest before returning anything.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.v4.models import HLROutput
from app.v4.reference_integration.options import (
    normalize_reference_options,
    reference_options_digest,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1"
BASELINE_HLR_FILENAME = "hlr_requirements.json"

BLOCKS_FILENAME = "reference_document_blocks.json"
RESOLUTION_FILENAME = "reference_resolution.json"
EVIDENCE_FILENAME = "reference_evidence.json"
STATISTICS_FILENAME = "reference_statistics.json"

_ARTIFACT_ORDER = ("blocks", "resolution", "evidence", "statistics")
_ARTIFACT_FILENAMES = {
    "blocks": BLOCKS_FILENAME,
    "resolution": RESOLUTION_FILENAME,
    "evidence": EVIDENCE_FILENAME,
    "statistics": STATISTICS_FILENAME,
}
_VALID_STATES = frozenset({"complete", "failed"})

_PARSE_OPTION_KEYS = (
    "enabled",
    "same_document",
    "cross_document",
    "enable_rule_detection",
    "enable_llm_detection",
    "enable_semantic_search",
    "max_reference_depth",
    "max_candidate_blocks",
    "preserve_original_content",
)


class ReferenceStoreError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = str(code)
        super().__init__(self.code)


@dataclass(frozen=True)
class ReferenceCommit:
    schema_version: str
    version: str
    digest: str
    parse_fingerprint: str
    resolution_fingerprint: str
    state: str

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "version": self.version,
            "digest": self.digest,
            "parse_fingerprint": self.parse_fingerprint,
            "resolution_fingerprint": self.resolution_fingerprint,
            "state": self.state,
        }


@dataclass
class LoadedReferenceArtifacts:
    blocks_doc: dict
    resolution_doc: dict
    evidence_doc: dict
    statistics_doc: dict
    baseline_hlr_out: HLROutput
    baseline_text: str
    commit: dict
    parse_fingerprint: str
    resolution_fingerprint: str
    resolution_state: str
    bundle: dict
    parse_meta: dict
    resolution: dict | None
    failure: dict | None
    evidence_view: dict
    statistics: dict


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def serialize_hlr_output(result: HLROutput) -> str:
    """Serialize baseline HLR output exactly like the legacy ``_parse_hlr``.

    ``terms`` / ``parse_warnings`` are omitted only when empty so existing
    profile artifacts keep byte-identical shape.
    """
    exclude: set[str] = set()
    if not result.parse_warnings:
        exclude.add("parse_warnings")
    if not result.terms:
        exclude.add("terms")
    return result.model_dump_json(indent=2, ensure_ascii=False, exclude=exclude or None)


def _profile_digest(profile: Any) -> str:
    if profile is None:
        raw: Any = {"profile_id": None}
    elif isinstance(profile, dict):
        raw = profile
    else:
        raw = None
        try:
            if dataclasses.is_dataclass(profile):
                raw = dataclasses.asdict(profile)
        except Exception:  # noqa: BLE001 — fall back to stable attributes
            raw = None
        if raw is None:
            raw = {
                "profile_id": getattr(profile, "profile_id", None),
                "version": getattr(profile, "version", None),
                "repr": repr(profile),
            }
    return hashlib.sha256(
        json.dumps(raw, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _snapshot_fingerprint(snapshot: dict | None) -> dict | None:
    if not isinstance(snapshot, dict):
        return None
    keys = (
        "doc_id",
        "name",
        "sha256",
        "size",
        "supported",
        "normalization",
        "path",
        "service_path",
    )
    return {key: snapshot.get(key) for key in keys}


def _version_value(versions: dict | None, *keys: str) -> str | None:
    if not isinstance(versions, dict):
        return None
    for key in keys:
        value = versions.get(key)
        if value is not None:
            return str(value)
    return None


def _parse_versions(a_versions: dict | None, bundle_versions: dict | None) -> dict:
    return {
        "schema_version": _version_value(
            a_versions, "SCHEMA_VERSION", "schema_version", "schema"
        ),
        "parse_version": _version_value(
            a_versions, "PARSE_VERSION", "parse_version", "parse"
        ),
        "bundle_schema_version": _version_value(
            bundle_versions, "schema_version", "schema", "SCHEMA_VERSION"
        ),
        "bundle_parse_version": _version_value(
            bundle_versions, "parse_version", "parse", "PARSE_VERSION"
        ),
    }


def _resolve_versions(a_versions: dict | None, bundle_versions: dict | None) -> dict:
    return {
        "resolve_version": _version_value(
            a_versions, "RESOLVE_VERSION", "resolve_version", "resolve"
        ),
        "prompt_version": _version_value(
            a_versions, "PROMPT_VERSION", "prompt_version", "prompt"
        ),
        "bundle_resolve_version": _version_value(
            bundle_versions, "resolve_version", "resolve", "RESOLVE_VERSION"
        ),
        "bundle_prompt_version": _version_value(
            bundle_versions, "prompt_version", "prompt", "PROMPT_VERSION"
        ),
    }


def build_parse_fingerprint(
    *,
    job_id: str,
    options: dict,
    profile: Any,
    main_snapshot: dict | None,
    attachment_snapshots: list[dict] | None,
    a_versions: dict | None,
    bundle_versions: dict | None = None,
) -> str:
    normalized = normalize_reference_options(options)
    selected = [
        _snapshot_fingerprint(snap)
        for snap in (attachment_snapshots or [])
        if isinstance(snap, dict) and snap.get("selected") is True
    ]
    payload = {
        "domain": "reference_parse_fingerprint_v1",
        "job_id": str(job_id),
        "options": {key: normalized[key] for key in _PARSE_OPTION_KEYS},
        "profile": {
            "profile_id": (
                profile.get("profile_id")
                if isinstance(profile, dict)
                else getattr(profile, "profile_id", None)
            ),
            "version": (
                profile.get("version")
                if isinstance(profile, dict)
                else getattr(profile, "version", None)
            ),
            "digest": _profile_digest(profile),
        },
        "main": _snapshot_fingerprint(main_snapshot),
        "attachments": selected,
        "versions": _parse_versions(a_versions, bundle_versions),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def build_resolution_fingerprint(
    *,
    parse_fingerprint: str,
    options: dict,
    attachment_snapshots: list[dict] | None,
    a_versions: dict | None,
    bundle_versions: dict | None = None,
) -> str:
    normalized = normalize_reference_options(options)
    permissions = []
    for snap in attachment_snapshots or []:
        if not isinstance(snap, dict) or snap.get("selected") is not True:
            continue
        permissions.append(
            {
                "doc_id": snap.get("doc_id"),
                "selected": True,
                "model_allowed": snap.get("model_allowed") is True,
                "report_allowed": snap.get("report_allowed") is True,
                "security_level": snap.get("security_level"),
            }
        )
    payload = {
        "domain": "reference_resolution_fingerprint_v1",
        "parse_fingerprint": parse_fingerprint,
        "options": normalized,
        "security_policy_version": "1",
        "permissions": permissions,
        "versions": _resolve_versions(a_versions, bundle_versions),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _compute_commit_digest(payloads: dict[str, dict]) -> str:
    return hashlib.sha256(canonical_json(payloads).encode("utf-8")).hexdigest()


def _atomic_write_prepared(entries: list[tuple[Path, str]]) -> None:
    """Write every temp file first, fsync, then replace targets.

    Old files stay intact while temp preparation is in flight.  If the process
    dies between replacements the loader rejects the mixed versions through the
    commit version/digest checks.
    """
    prepared: list[tuple[Path, Path]] = []
    try:
        for target, text in entries:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            prepared.append((tmp, target))
        for tmp, target in prepared:
            os.replace(tmp, target)
    finally:
        for tmp, _target in prepared:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass


def write_reference_artifacts(
    output_dir: Path,
    *,
    bundle: dict,
    resolution_state: str,
    resolution: dict | None,
    failure: dict | None,
    evidence_view: dict,
    statistics: dict,
    parse_fingerprint: str,
    resolution_fingerprint: str,
    baseline_hlr_out: HLROutput,
    options: dict,
    job_id: str,
    a_versions: dict | None = None,
) -> ReferenceCommit:
    if resolution_state not in _VALID_STATES:
        raise ReferenceStoreError("reference_state_invalid")
    if not isinstance(bundle, dict):
        raise ReferenceStoreError("reference_bundle_invalid")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    baseline_text = serialize_hlr_output(baseline_hlr_out)
    bundle_versions = bundle.get("versions") if isinstance(bundle.get("versions"), dict) else {}
    parse_meta = {
        "schema_version": SCHEMA_VERSION,
        "parse_fingerprint": str(parse_fingerprint),
        "baseline_sha256": _sha256_text(baseline_text),
        "options_digest": reference_options_digest(options),
        "a_versions": dict(a_versions or {}),
        "bundle_versions": dict(bundle_versions),
    }
    evidence_view = evidence_view if isinstance(evidence_view, dict) else {}

    payloads: dict[str, dict] = {
        "blocks": {
            "schema_version": SCHEMA_VERSION,
            "bundle": bundle,
            "parse_meta": parse_meta,
        },
        "resolution": {
            "schema_version": SCHEMA_VERSION,
            "resolution_state": resolution_state,
            "resolution": resolution,
            "failure": failure,
        },
        "evidence": {
            "schema_version": SCHEMA_VERSION,
            "by_req_key": evidence_view.get("by_req_key", {}),
            "coverage": evidence_view.get("coverage", {}),
        },
        "statistics": {
            **{k: v for k, v in statistics.items() if k != "schema_version"},
            "schema_version": SCHEMA_VERSION,
        },
    }
    digest = _compute_commit_digest(payloads)
    commit = ReferenceCommit(
        schema_version=SCHEMA_VERSION,
        version=uuid.uuid4().hex,
        digest=digest,
        parse_fingerprint=str(parse_fingerprint),
        resolution_fingerprint=str(resolution_fingerprint),
        state=resolution_state,
    )
    commit_dict = commit.to_dict()

    entries: list[tuple[Path, str]] = []
    for name in _ARTIFACT_ORDER:
        doc = {**payloads[name], "commit": commit_dict}
        entries.append(
            (
                output_dir / _ARTIFACT_FILENAMES[name],
                json.dumps(doc, indent=2, ensure_ascii=False),
            )
        )
    entries.append((output_dir / BASELINE_HLR_FILENAME, baseline_text))
    _atomic_write_prepared(entries)
    return commit


def _load_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    return json.loads(text)


def load_reference_artifacts(
    output_dir: Path,
    *,
    errors: list[str] | None = None,
) -> LoadedReferenceArtifacts | None:
    """Load and fully validate one committed round of four artifacts.

    Any missing file, corrupt JSON, schema/version mismatch, digest mismatch
    or mixed commit round rejects the whole set (returns ``None``).  A safe
    reason code is appended to ``errors`` when provided and logged.
    """
    output_dir = Path(output_dir)

    def _reject(code: str) -> None:
        if errors is not None:
            errors.append(code)
        logger.info("[reference] artifacts rejected: %s", code)

    docs: dict[str, dict] = {}
    for name in _ARTIFACT_ORDER:
        path = output_dir / _ARTIFACT_FILENAMES[name]
        if not path.is_file():
            _reject("reference_artifact_missing")
            return None
        try:
            loaded = _load_json(path)
        except (OSError, UnicodeError, ValueError):
            _reject("reference_artifact_corrupt")
            return None
        if not isinstance(loaded, dict):
            _reject("reference_artifact_corrupt")
            return None
        if loaded.get("schema_version") != SCHEMA_VERSION:
            _reject("reference_schema_mismatch")
            return None
        docs[name] = loaded

    commits = [docs[name].get("commit") for name in _ARTIFACT_ORDER]
    if not all(isinstance(commit, dict) for commit in commits):
        _reject("reference_commit_invalid")
        return None
    commit = commits[0]
    if any(item != commit for item in commits[1:]):
        _reject("reference_commit_mismatch")
        return None
    required = (
        "schema_version",
        "version",
        "digest",
        "parse_fingerprint",
        "resolution_fingerprint",
        "state",
    )
    for key in required:
        value = commit.get(key)
        if not isinstance(value, str) or not value:
            _reject("reference_commit_invalid")
            return None
    if commit["schema_version"] != SCHEMA_VERSION:
        _reject("reference_schema_mismatch")
        return None
    if commit["state"] not in _VALID_STATES:
        _reject("reference_state_invalid")
        return None
    if len(commit["digest"]) != 64:
        _reject("reference_commit_invalid")
        return None

    payloads = {
        name: {k: v for k, v in docs[name].items() if k != "commit"}
        for name in _ARTIFACT_ORDER
    }
    if _compute_commit_digest(payloads) != commit["digest"]:
        _reject("reference_digest_mismatch")
        return None

    resolution_doc = docs["resolution"]
    resolution_state = resolution_doc.get("resolution_state")
    if resolution_state not in _VALID_STATES or resolution_state != commit["state"]:
        _reject("reference_state_invalid")
        return None
    resolution = resolution_doc.get("resolution")
    failure = resolution_doc.get("failure")
    if resolution_state == "complete":
        if not isinstance(resolution, dict) or failure is not None:
            _reject("reference_resolution_invalid")
            return None
        if str(resolution.get("schema_version", "")) != SCHEMA_VERSION:
            _reject("reference_resolution_invalid")
            return None
    else:
        if not isinstance(failure, dict):
            _reject("reference_failure_invalid")
            return None
        code = failure.get("code")
        if not isinstance(code, str) or not code:
            _reject("reference_failure_invalid")
            return None
        if resolution is not None and not isinstance(resolution, dict):
            _reject("reference_resolution_invalid")
            return None

    blocks_doc = docs["blocks"]
    bundle = blocks_doc.get("bundle")
    parse_meta = blocks_doc.get("parse_meta")
    if not isinstance(bundle, dict) or str(bundle.get("schema_version", "")) != SCHEMA_VERSION:
        _reject("reference_bundle_invalid")
        return None
    if not isinstance(bundle.get("anchors"), list):
        _reject("reference_bundle_invalid")
        return None
    if not isinstance(parse_meta, dict):
        _reject("reference_parse_meta_invalid")
        return None
    if parse_meta.get("parse_fingerprint") != commit["parse_fingerprint"]:
        _reject("reference_parse_meta_mismatch")
        return None
    a_versions = parse_meta.get("a_versions")
    if a_versions is not None and not isinstance(a_versions, dict):
        _reject("reference_parse_meta_invalid")
        return None

    evidence_doc = docs["evidence"]
    if not isinstance(evidence_doc.get("by_req_key"), dict) or not isinstance(
        evidence_doc.get("coverage"), dict
    ):
        _reject("reference_evidence_invalid")
        return None

    baseline_path = output_dir / BASELINE_HLR_FILENAME
    try:
        baseline_text = baseline_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        _reject("baseline_hlr_invalid")
        return None
    try:
        baseline_hlr_out = HLROutput.model_validate(json.loads(baseline_text))
    except Exception:  # noqa: BLE001 — invalid baseline rejects the round
        _reject("baseline_hlr_invalid")
        return None
    expected_baseline_sha = parse_meta.get("baseline_sha256")
    if not isinstance(expected_baseline_sha, str) or _sha256_text(baseline_text) != expected_baseline_sha:
        _reject("baseline_mismatch")
        return None

    statistics_doc = docs["statistics"]
    statistics = {
        k: v for k, v in statistics_doc.items() if k not in ("schema_version", "commit")
    }
    if not isinstance(statistics.get("summary"), dict):
        _reject("reference_statistics_invalid")
        return None

    evidence_view = {
        "by_req_key": evidence_doc["by_req_key"],
        "coverage": evidence_doc["coverage"],
    }
    return LoadedReferenceArtifacts(
        blocks_doc=blocks_doc,
        resolution_doc=resolution_doc,
        evidence_doc=evidence_doc,
        statistics_doc=statistics_doc,
        baseline_hlr_out=baseline_hlr_out,
        baseline_text=baseline_text,
        commit=dict(commit),
        parse_fingerprint=commit["parse_fingerprint"],
        resolution_fingerprint=commit["resolution_fingerprint"],
        resolution_state=resolution_state,
        bundle=bundle,
        parse_meta=parse_meta,
        resolution=resolution,
        failure=failure,
        evidence_view=evidence_view,
        statistics=statistics,
    )

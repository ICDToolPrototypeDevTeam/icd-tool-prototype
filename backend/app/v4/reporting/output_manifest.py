# -*- coding: utf-8 -*-
"""Immutable publication manifest for F3-05 reports (distinct from job.json).

Ordinary views and generic downloads consume only this bounded projection.
Legacy tasks without the publication marker remain read-only on old routes.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from app.v4.reporting.adoption_projection import (
    TaskUsageFacts,
    build_public_summary,
    project_public_artifacts,
)

OUTPUT_MANIFEST_FILENAME = "output_manifest.json"
PUBLISHER_MARKER = ".f3-05-publisher"
PUBLICATION = "f3-05"
_KEYS = ("schema_version", "task_id", "publication", "reports", "model_usage", "created_at")
_ARTIFACT_KEYS = ("key", "kind", "label", "filename", "exists", "display_name", "model_instance_id")
_KINDS = frozenset({
    "eoicd_xlsx",
    "consistency_single_xlsx",
    "single_models_xlsx",
    "consensus_xlsx",
    "analysis_xlsx",
})
_KEY_RE = re.compile(r"^[A-Za-z0-9_:-]{1,100}$")


class ManifestError(ValueError):
    pass


def _safe_xlsx_name(name: object) -> bool:
    return (
        isinstance(name, str) and 5 <= len(name) <= 180
        and name.endswith(".xlsx") and name not in (".", "..")
        and not any(c in name for c in '/\\\x00') and name == name.strip()
        and ".." not in name
    )


def _validate_artifact(raw: object) -> tuple[dict | None, str | None]:
    if not isinstance(raw, dict) or set(raw) != set(_ARTIFACT_KEYS):
        return None, None
    if not isinstance(raw["key"], str) or not _KEY_RE.fullmatch(raw["key"]):
        return None, None
    if raw["kind"] not in _KINDS or raw["exists"] is not True:
        return None, None
    if not isinstance(raw["label"], str) or not raw["label"].strip() or len(raw["label"]) > 200:
        return None, None
    if not _safe_xlsx_name(raw["filename"]):
        return None, None
    if raw["kind"] == "consistency_single_xlsx":
        did, dname = raw["model_instance_id"], raw["display_name"]
        if not isinstance(did, str) or not did or len(did) > 200:
            return None, None
        if not isinstance(dname, str) or not dname.strip() or len(dname) > 200:
            return None, None
    elif raw["model_instance_id"] is not None or raw["display_name"] is not None:
        return None, None
    return dict(raw), raw["key"]


def _validate_manifest(raw: object, task_id: str) -> dict | None:
    if not isinstance(raw, dict) or set(raw) != set(_KEYS):
        return None
    if raw["schema_version"] != 1 or raw["publication"] != PUBLICATION or raw["task_id"] != task_id:
        return None
    if not isinstance(raw["created_at"], str) or not raw["created_at"]:
        return None
    if not isinstance(raw["reports"], list) or not raw["reports"]:
        return None
    artifacts: list[dict] = []
    keys: set[str] = set()
    names: set[str] = set()
    for item in raw["reports"]:
        checked, key = _validate_artifact(item)
        if checked is None or key in keys or checked["filename"].casefold() in names:
            return None
        artifacts.append(checked)
        keys.add(key)
        names.add(checked["filename"].casefold())
    summary = raw["model_usage"]
    if not isinstance(summary, dict) or set(summary) != {
        "total_requirements", "adopted_models", "zero_adopted_requirements"
    }:
        return None
    try:
        total = summary["total_requirements"]
        zero = summary["zero_adopted_requirements"]
        if isinstance(total, bool) or isinstance(zero, bool):
            return None
        if not isinstance(total, int) or not isinstance(zero, int) or total < 0 or not 0 <= zero <= total:
            return None
        if not isinstance(summary["adopted_models"], list):
            return None
        seen: set[str] = set()
        # A requirement may adopt several models; per-model counts overlap.
        adopted_slots = total - zero
        if adopted_slots == 0 and summary["adopted_models"]:
            return None
        if adopted_slots > 0 and not summary["adopted_models"]:
            return None
        for model in summary["adopted_models"]:
            if not isinstance(model, dict) or set(model) != {
                "instance_id", "display_name", "adopted_requirement_count"
            }:
                return None
            iid, dname, count = model["instance_id"], model["display_name"], model["adopted_requirement_count"]
            if not isinstance(iid, str) or not iid or iid in seen:
                return None
            if not isinstance(dname, str) or not dname.strip() or len(dname) > 220:
                return None
            if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= adopted_slots:
                return None
            seen.add(iid)
    except (KeyError, TypeError):
        return None
    return {
        "schema_version": 1,
        "task_id": task_id,
        "publication": PUBLICATION,
        "reports": artifacts,
        "model_usage": dict(summary),
        "created_at": raw["created_at"],
    }


def manifest_path(output_dir: Path) -> Path:
    return Path(output_dir) / OUTPUT_MANIFEST_FILENAME


def read_manifest(output_dir: Path, task_id: str) -> tuple[dict | None, str]:
    """Return (manifest, status) where status is ok | absent | invalid."""
    path = manifest_path(output_dir)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        return None, "invalid"
    if not path.exists():
        return None, "absent"
    try:
        if path.stat().st_size > 2_000_000:
            return None, "invalid"
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None, "invalid"
    checked = _validate_manifest(raw, task_id)
    return (checked, "ok") if checked is not None else (None, "invalid")


def _contained_file(output_dir: Path, filename: str) -> Path | None:
    if not _safe_xlsx_name(filename):
        return None
    root = Path(output_dir).resolve()
    candidate = root / filename
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return None
        resolved = candidate.resolve(strict=True)
        if resolved.parent != root:
            return None
        if candidate.stat().st_size <= 0:
            return None
    except OSError:
        return None
    return candidate


def _public_artifact(artifact: dict, exists: bool) -> dict:
    return {
        "key": artifact["key"],
        "kind": artifact["kind"],
        "label": artifact["label"],
        "filename": artifact["filename"],
        "exists": bool(exists),
        "display_name": artifact["display_name"],
        "model_instance_id": artifact["model_instance_id"],
    }


def load_task_result_read_model(output_dir: Path, task_id: str) -> dict | None:
    """Public completed-result view; no internal field is ever added."""
    manifest, status = read_manifest(output_dir, task_id)
    if manifest is None:
        return None
    return {
        "overview": {
            "total_requirements": manifest["model_usage"]["total_requirements"],
            "adopted_models": [dict(m) for m in manifest["model_usage"]["adopted_models"]],
            "zero_adopted_requirements": manifest["model_usage"]["zero_adopted_requirements"],
        },
        "reports": [
            _public_artifact(item, _contained_file(output_dir, item["filename"]) is not None)
            for item in manifest["reports"]
        ],
    }


def resolve_manifest_download(output_dir: Path, task_id: str, key: str) -> tuple[Path, dict] | None:
    """Resolve a client opaque key against a valid manifest and contained file."""
    manifest, status = read_manifest(output_dir, task_id)
    if manifest is None or not isinstance(key, str):
        return None
    artifact = next((item for item in manifest["reports"] if item["key"] == key), None)
    if artifact is None:
        return None
    path = _contained_file(output_dir, artifact["filename"])
    if path is None:
        return None
    return path, dict(artifact)


def output_flags_from_manifest(read_model: dict | None) -> dict[str, bool]:
    flags = {
        "eoicd_xlsx": False, "consistency_deepseek_xlsx": False,
        "consistency_minimax_xlsx": False, "consistency_qwen_xlsx": False,
        "consensus_xlsx": False, "analysis_xlsx": False,
    }
    if read_model:
        for artifact in read_model["reports"]:
            key = artifact["key"]
            if artifact["exists"] and key in flags:
                flags[key] = True
    return flags


def publish_output_manifest(
    output_dir: Path, *, task_id: str, facts: TaskUsageFacts, include_analysis: bool
) -> dict:
    """Verify final reports then atomically publish the last commit marker."""
    output_dir = Path(output_dir)
    root = output_dir.resolve()
    artifacts = project_public_artifacts(facts, include_analysis=include_analysis)
    for artifact in artifacts:
        if _contained_file(output_dir, artifact["filename"]) is None:
            raise ManifestError(f"report unavailable: {artifact['key']}")
    manifest = {
        "schema_version": 1,
        "task_id": task_id,
        "publication": PUBLICATION,
        "reports": artifacts,
        "model_usage": build_public_summary(facts),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    checked = _validate_manifest(manifest, task_id)
    if checked is None:
        raise ManifestError("manifest validation failed")
    target = manifest_path(output_dir)
    if target.is_symlink():
        raise ManifestError("unsafe manifest path")
    fd, temp_name = tempfile.mkstemp(prefix=".output_manifest-", suffix=".tmp", dir=str(root))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(checked, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, target)
    finally:
        if temp.exists():
            temp.unlink(missing_ok=True)
    return checked

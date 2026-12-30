# -*- coding: utf-8 -*-
"""F3-05 public reporting contract, projected only from final canonical facts.

No I/O, no model calls and no knowledge of current configuration.  Public
labels use the display names frozen into the task snapshot.  Possibilities
such as candidates, attempts, failures and returned provider identities are
deliberately not represented here.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Mapping

NEUTRAL_ANALYSIS_TEXT = "本需求未提供模型生成的分析说明，请以结构化判定结果为准。"
ZERO_ADOPTED_TEXT = "无实际采用模型（保守处理）"
MOCK_SUFFIX = "（模拟）"
LEGACY_INSTANCE_ORDER = ("deepseek", "minimax", "qwen")
LEGACY_FILENAMES = {
    "deepseek": "EoICD与SWHLR单模型差异分析报告_DeepSeek.xlsx",
    "minimax": "EoICD与SWHLR单模型差异分析报告_MiniMax.xlsx",
    "qwen": "EoICD与SWHLR单模型差异分析报告_Qwen.xlsx",
}
EOICD_FILENAME = "EoICD条目化清单.xlsx"
CONSENSUS_FILENAME = "EoICD与SWHLR多模型差异分析报告.xlsx"
ANALYSIS_FILENAME = "EoICD与SWHLR不一致问题清单.xlsx"
ADOPTION_SHEET_TITLE = "模型采用情况"


class AdoptionFactsError(ValueError):
    """Final canonical adoption is absent or inconsistent; never guess."""


@dataclass(frozen=True)
class AdoptedJudge:
    instance_id: str
    display_name: str


@dataclass(frozen=True)
class RequirementAdoption:
    case_id: str | None          # None only for a match-layer row that never reached a judge
    requirement_id: str
    adopted_order: tuple[str, ...]
    adopted: tuple[AdoptedJudge, ...]


@dataclass(frozen=True)
class ModelUsageFact:
    instance_id: str
    display_name: str
    configured_model: str
    adopted_requirement_ids: tuple[str, ...]
    adopted_requirement_count: int


@dataclass(frozen=True)
class TaskUsageFacts:
    task_id: str
    total_requirements: int
    is_mock: bool
    models: tuple[ModelUsageFact, ...]
    requirements: tuple[RequirementAdoption, ...]

    def public_label(self, instance_id: str) -> str:
        model = next((m for m in self.models if m.instance_id == instance_id), None)
        if model is None:
            raise ValueError("only an actually adopted model can be rendered")
        base = model.display_name.strip()
        tail = ""
        # Two frozen instances may share a registration display name.  Only
        # those labels need the instance suffix; unique names stay untouched.
        if sum(1 for m in self.models if m.display_name.strip() == base) > 1:
            tail += f"（实例 {_instance_tag(instance_id)}）"
        if self.is_mock:
            tail += MOCK_SUFFIX
        room = max(1, _PUBLIC_LABEL_MAX - len(tail))
        if len(base) > room:
            base = base[: room - 1] + "…"
        return base + tail


_PUBLIC_LABEL_MAX = 180


def _instance_tag(instance_id: str) -> str:
    """A short printable instance tag for disambiguating duplicate labels."""
    if (
        len(instance_id) <= 48
        and instance_id.isprintable()
        and instance_id == instance_id.strip()
    ):
        return instance_id
    digest = hashlib.sha256(instance_id.encode("utf-8")).hexdigest()[:8]
    return f"{instance_id[:20]}…{digest}"


def _canonical_order(values: object, where: str) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        raise AdoptionFactsError(f"{where}: adopted_order is not authoritative")
    out = tuple(values)
    if any(not isinstance(v, str) or not v.strip() or len(v) > 200 for v in out):
        raise AdoptionFactsError(f"{where}: invalid adopted instance id")
    if len(set(out)) != len(out):
        raise AdoptionFactsError(f"{where}: duplicate adopted instance id")
    return out


def project_adoption_facts(
    *, task_id: str, snapshot, multi_out, cases=None, match_output=None
) -> TaskUsageFacts:
    """Project per-requirement adoption from the final frozen MultiJudgeOutput.

    Each judged case's frozen adopted_order and its live judgments map must
    agree exactly. Missing/legacy order fails closed; explicit empty is K=0.
    With the final match_output the universe is every unified requirement:
    match-layer rows that never reached a judge count as having no adopted
    judge, never attributed to a model. Without it, supplied cases (or final
    result order) are the universe. Requirement ids are presentation labels
    and may legally repeat; counts are per requirement occurrence.
    """
    results = getattr(multi_out, "results", None)
    if not isinstance(results, (list, tuple)):
        raise AdoptionFactsError("final judge results missing")
    top_order = _canonical_order(getattr(multi_out, "adopted_order", None), "task")
    models_by_id = getattr(snapshot, "models", None)
    if not isinstance(models_by_id, Mapping):
        raise AdoptionFactsError("frozen model roster missing")
    metadata = getattr(multi_out, "metadata", None)
    if not isinstance(metadata, Mapping):
        metadata = {}
    runtime_mode = metadata.get("mode")
    use_mock = metadata.get("use_mock")
    if runtime_mode is not None and runtime_mode not in ("mock", "llm"):
        raise AdoptionFactsError("unknown runtime mode")
    if not isinstance(use_mock, bool) and use_mock is not None:
        raise AdoptionFactsError("invalid mock marker")
    is_mock = bool(use_mock is True or runtime_mode == "mock")
    if use_mock is False and runtime_mode == "mock":
        raise AdoptionFactsError("inconsistent mock marker")

    case_list = list(cases or ())
    case_info: dict[str, str] = {}
    for case in case_list:
        cid = getattr(case, "case_id", None)
        req = getattr(case, "hlr_requirement", None)
        if not isinstance(cid, str) or not cid or cid in case_info:
            raise AdoptionFactsError("invalid or duplicate canonical case")
        rid = req.get("hlr_id") if isinstance(req, Mapping) else None
        if not isinstance(rid, str) or not rid.strip():
            rid = cid
        case_info[cid] = rid

    judged: dict[str, tuple[str, ...]] = {}
    displays: dict[str, str] = {}
    for result in results:
        case_id = getattr(result, "case_id", None)
        if not isinstance(case_id, str) or not case_id or case_id in judged:
            raise AdoptionFactsError("invalid or duplicate case id")
        order = _canonical_order(getattr(result, "adopted_order", None), case_id)
        judgments = getattr(result, "judgments", None)
        if not isinstance(judgments, Mapping) or set(judgments) != set(order):
            raise AdoptionFactsError(f"{case_id}: judgments differ from adopted_order")
        for instance_id in order:
            spec = models_by_id.get(instance_id)
            if spec is None:
                raise AdoptionFactsError(f"{case_id}: adopted instance absent from snapshot")
            display = getattr(spec, "display_name", None)
            if not isinstance(display, str) or not display.strip():
                raise AdoptionFactsError(f"{case_id}: invalid frozen display name")
            if instance_id in displays and displays[instance_id] != display:
                raise AdoptionFactsError(f"{case_id}: frozen display name changed")
            displays[instance_id] = display
        judged[case_id] = order

    # Canonical requirement order. A judged case is paired with its final
    # result by case_id, never by a display name or judgments key position.
    planned: list[tuple[str | None, str, tuple[str, ...]]] = []
    if match_output is not None:
        raw_matches = getattr(match_output, "results", None)
        if not isinstance(raw_matches, (list, tuple)):
            raise AdoptionFactsError("final match results missing")
        judged_count = 0
        for raw in raw_matches:
            match_type = getattr(raw, "match_type", None)
            if match_type == "无匹配":
                rid = getattr(raw, "hlr_id", None)
                if not isinstance(rid, str) or not rid.strip():
                    rid = f"NOMATCH-{len(planned) + 1:04d}"
                planned.append((None, rid, ()))
                continue
            if judged_count >= len(case_list):
                raise AdoptionFactsError("match result has no canonical judged case")
            case = case_list[judged_count]
            judged_count += 1
            cid = getattr(case, "case_id")
            if cid not in judged:
                raise AdoptionFactsError(f"{cid}: final judgment missing")
            raw_id = getattr(raw, "hlr_id", None)
            if isinstance(raw_id, str) and raw_id.strip() and raw_id != case_info[cid]:
                raise AdoptionFactsError("match and case requirement order differ")
            planned.append((cid, case_info[cid], judged[cid]))
        if judged_count != len(case_list) or judged_count != len(judged):
            raise AdoptionFactsError("final judged cases do not match canonical requirements")
    elif case_list:
        for case in case_list:
            cid = getattr(case, "case_id")
            if cid not in judged:
                raise AdoptionFactsError(f"{cid}: final judgment missing")
            planned.append((cid, case_info[cid], judged[cid]))
        if len(judged) != len(case_list):
            raise AdoptionFactsError("final judgments contain unknown cases")
    else:
        for result in results:
            cid = getattr(result, "case_id")
            planned.append((cid, cid, judged[cid]))

    requirements: list[RequirementAdoption] = []
    counts: dict[str, int] = {}
    flattened: list[str] = []
    for case_id, requirement_id, order in planned:
        adopted: list[AdoptedJudge] = []
        for instance_id in order:
            if instance_id not in flattened:
                flattened.append(instance_id)
            adopted.append(AdoptedJudge(instance_id=instance_id, display_name=displays[instance_id]))
            counts[instance_id] = counts.get(instance_id, 0) + 1
        requirements.append(
            RequirementAdoption(
                case_id=case_id,
                requirement_id=requirement_id,
                adopted_order=order,
                adopted=tuple(adopted),
            )
        )
    if flattened != list(top_order):
        raise AdoptionFactsError("task adopted_order differs from final case adoption")

    ordered_ids = [i for i in LEGACY_INSTANCE_ORDER if i in counts]
    ordered_ids += [i for i in models_by_id if i in counts and i not in ordered_ids]
    models: list[ModelUsageFact] = []
    for instance_id in ordered_ids:
        spec = models_by_id[instance_id]
        configured = getattr(spec, "model", None)
        if not isinstance(configured, str) or not configured:
            configured = ""
        models.append(
            ModelUsageFact(
                instance_id=instance_id,
                display_name=displays[instance_id],
                configured_model=configured,
                adopted_requirement_ids=tuple(
                    req.requirement_id
                    for req in requirements
                    if instance_id in req.adopted_order
                ),
                adopted_requirement_count=counts[instance_id],
            )
        )
    return TaskUsageFacts(
        task_id=task_id,
        total_requirements=len(requirements),
        is_mock=is_mock,
        models=tuple(models),
        requirements=tuple(requirements),
    )


def build_public_summary(facts: TaskUsageFacts) -> dict:
    """Whitelist DTO.  Mock synthetic counts stay neutral but are labelled."""
    return {
        "total_requirements": facts.total_requirements,
        "adopted_models": [
            {
                "instance_id": model.instance_id,
                "display_name": facts.public_label(model.instance_id),
                "adopted_requirement_count": model.adopted_requirement_count,
            }
            for model in facts.models
        ],
        "zero_adopted_requirements": sum(
            1 for req in facts.requirements if not req.adopted_order
        ),
    }


def safe_filename_part(value: str, *, max_length: int = 40) -> str:
    """Portable single path component only; never used as an identity."""
    cleaned = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', "_", value)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    cleaned = cleaned.replace("..", "_")
    if not cleaned:
        cleaned = "模型"
    if cleaned.upper().split(".")[0] in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        cleaned = "_" + cleaned
    return cleaned[:max_length].rstrip(" .") or "模型"


def _single_key(instance_id: str) -> str:
    if instance_id in LEGACY_INSTANCE_ORDER:
        return f"consistency_{instance_id}_xlsx"
    digest = hashlib.sha256(instance_id.encode("utf-8")).hexdigest()[:20]
    return f"consistency_single_{digest}"


def _single_filename(facts: TaskUsageFacts, instance_id: str) -> str:
    if instance_id in LEGACY_INSTANCE_ORDER:
        return LEGACY_FILENAMES[instance_id]
    digest = hashlib.sha256(instance_id.encode("utf-8")).hexdigest()[:8]
    display = facts.public_label(instance_id)
    return f"EoICD与SWHLR单模型差异分析报告_{safe_filename_part(display)}_{digest}.xlsx"


def project_public_artifacts(
    facts: TaskUsageFacts, *, include_analysis: bool = False
) -> list[dict]:
    """Stable report descriptors.  Caller verifies files before publication."""
    suffix = MOCK_SUFFIX if facts.is_mock else ""
    reports = [{
        "key": "eoicd_xlsx",
        "kind": "eoicd_xlsx",
        "label": "EoICD条目化清单" + suffix,
        "filename": EOICD_FILENAME,
        "exists": True,
        "display_name": None,
        "model_instance_id": None,
    }]
    for model in facts.models:
        reports.append({
            "key": _single_key(model.instance_id),
            "kind": "consistency_single_xlsx",
            "label": f"{facts.public_label(model.instance_id)} 单模型差异分析报告",
            "filename": _single_filename(facts, model.instance_id),
            "exists": True,
            "display_name": facts.public_label(model.instance_id),
            "model_instance_id": model.instance_id,
        })
    reports.append({
        "key": "consensus_xlsx",
        "kind": "consensus_xlsx",
        "label": "多模型差异分析报告" + suffix,
        "filename": CONSENSUS_FILENAME,
        "exists": True,
        "display_name": None,
        "model_instance_id": None,
    })
    if include_analysis:
        reports.append({
            "key": "analysis_xlsx",
            "kind": "analysis_xlsx",
            "label": "不一致问题清单" + suffix,
            "filename": ANALYSIS_FILENAME,
            "exists": True,
            "display_name": None,
            "model_instance_id": None,
        })
    return reports

# -*- coding: utf-8 -*-
"""Review agent: consensus review of multi-agent judgment results.

F3-04 W3a adds the authoritative reviewer path used when a frozen
``TaskModelSnapshot`` is supplied (``snapshot is not None``):

* judges/head-count are projected strictly from the authoritative
  ``adopted_order`` resolved by :mod:`app.v4.comparison.panel_contract`;
  K=0 never calls any reviewer model or touches the reviewer result cache;
* the reviewer is executed along ``snapshot.roles["reviewer"]`` with each
  candidate's own frozen binding (``snapshot.resolve_client`` →
  ``get_llm(instance_id, binding=...)``); failures fall through the chain and
  every real attempt/settlement is returned as a redacted role-usage event;
* new-namespace cache keys bind the frozen instance/model/thinking, the full
  rendered system+user prompt, params and prompt version; only substantively
  valid successful reviewer output is cached, and caps + the ADR-015 reference
  gate are always recomputed from the current input.

The old call (``snapshot is None``) keeps its legacy behavior, prompt bytes,
cache key format and output semantics untouched.
"""

from __future__ import annotations

import copy
import json
import math
import re
import sys
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from app.job_manager import raise_if_cancelled
from app.v4.comparison import panel_contract as pc
from app.v4.concurrency import DynamicConcurrency, run_parallel_ordered
from app.v4.degradation.config import DegradationConfig
from app.v4.llm import get_llm, use_mock_llm
from app.v4.llm_cache import KIND_CONSENSUS, compute_key, resolve_model
from app.v4.models import (
    ConsensusOutput,
    ConsensusResult,
    FieldDisagreement,
    InconsistentAttribute,
    MultiJudgeResult,
    ReferenceConflict,
)
from app.v4.prompts import load_prompt
from app.v4.reference_integration.prompt_section import render_reference_prompt_section
from app.v4.reference_integration.reference_verdict import (
    apply_reference_conflict_gate,
    parse_reference_conflicts,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.model_snapshot import TaskModelSnapshot


# ADR-004 v2: 12 个关键字段，minority 涉及则触发 2★
KEY_FIELDS = frozenset({
    "Direction", "DataFormatType", "BitOffset", "ParameterSize",
    "OneState", "ZeroState", "Label", "FuncRngMin", "FuncRngMax",
    "Units", "Period", "SDIExpected",
})

CONSENSUS_PROVIDER = "deepseek"

# 调用参数指纹：既用于实际调用，也编入缓存 key（llm_cache.compute_key）。
REVIEW_PARAMS = {"temperature": 0.1, "max_tokens": 8192}

# 重试耗尽后的占位文案。带此文案的结果是「假成功」（star=1 的兜底对象），
# 绝不能写入缓存，否则一次网络抖动会被固化进 llm_cache.jsonl。
REVIEW_FAILURE_ANALYSIS = "Review API error after retries"

# ---------------------------------------------------------------------------
# F3-04 W3a authoritative reviewer constants
# ---------------------------------------------------------------------------
#: Cache namespace / prompt-structure version for the new reviewer path.
#: Changing the dynamic prompt structure or cached result semantics requires
#: bumping this namespace so old reviewer cache seeds can never be reused.
#: v2 (R3a): actual attribution is provider-returned only; missing/invalid
#: provenance is "unknown".  v1 entries (which could label configured models
#: as actual) are intentionally unreachable.
REVIEW_CACHE_NAMESPACE = "f3-04.consensus.dynamic-panel.v3"
#: Self-describing envelope schema stored in the new-namespace cache payload.
REVIEW_CACHE_SCHEMA = "f3-04.consensus.reviewer-result.v2"
#: Role / stage names used in role_usage events.
REVIEW_ROLE = "reviewer"
REVIEW_STAGE = "review"
#: Factual conservative text for K=0 (no reviewer was called; never blames a model).
CONSERVATIVE_NO_JUDGE_ANALYSIS = (
    "无实际采用的有效裁判（0 位）：未调用评审模型，保守降级为待确认（no_consensus）；"
    "裁判失败诊断见 judge_failures。"
)
#: Legacy K=3 roster used only to render the historical prompt bytes for the
#: untouched legacy path (keeps old consensus cache keys valid).
_LEGACY_CONSENSUS_ROSTER = ("deepseek", "minimax", "qwen")


def review_judgments(
    multi_results: list[MultiJudgeResult],
    cache=None,
    tag: str = "consensus",
    tracker=None,
    case_concurrency: int | None = None,
    dynamic: DynamicConcurrency | None = None,
    reference_context_by_case_id: dict[str, dict] | None = None,
    *,
    snapshot: "TaskModelSnapshot | None" = None,
    degradation_config: DegradationConfig | None = None,
    judge_model_names_by_case_id: Mapping[str, Mapping[str, str]] | None = None,
) -> ConsensusOutput:
    """Review per-case multi-agent judgments and produce consensus.

    Each case with N judgments is sent to the review LLM for
    agreement assessment, star rating, and final coverage status.

    ``cache``（可选 LLMCache）按内容寻址复用已完成的共识判定；``tag`` 只用于
    日志区分（Step 5 全量共识 / Step 5.6 复查后的局部共识），不参与 key。

    ``case_concurrency`` 为同时送审的 case 数；None 时读
    ``REVERSE_CASE_CONCURRENCY``（缺省 1 = 保持原串行行为）。结果顺序恒与入参
    一致，调用方仍可按下标对齐。

    ``dynamic``（ADR-012）非空时使用运行中可伸缩的全局额度，忽略
    ``case_concurrency``；线程池上限取 ``dynamic.max_workers``。

    F3-04 keyword-only parameters:

    * ``snapshot=None`` (default) → legacy path, behavior/prompt/cache/output
      semantics unchanged.
    * ``snapshot`` is a frozen ``TaskModelSnapshot`` → authoritative path:
      every input ``MultiJudgeResult`` must carry ``adopted_order`` (new-path
      metadata) and the reviewer runs through ``snapshot.roles["reviewer"]``.
    * ``degradation_config=None`` → defaults equal ``DegradationConfig()``;
      caps are derived from the actual adopted head-count K only.
    """
    if snapshot is not None:
        return _review_judgments_authoritative(
            multi_results,
            cache=cache,
            tag=tag,
            tracker=tracker,
            case_concurrency=case_concurrency,
            dynamic=dynamic,
            reference_context_by_case_id=reference_context_by_case_id,
            snapshot=snapshot,
            degradation_config=degradation_config,
            judge_model_names_by_case_id=judge_model_names_by_case_id,
        )
    return _review_judgments_legacy(
        multi_results,
        cache=cache,
        tag=tag,
        tracker=tracker,
        case_concurrency=case_concurrency,
        dynamic=dynamic,
        reference_context_by_case_id=reference_context_by_case_id,
    )


def _review_judgments_legacy(
    multi_results: list[MultiJudgeResult],
    cache=None,
    tag: str = "consensus",
    tracker=None,
    case_concurrency: int | None = None,
    dynamic: DynamicConcurrency | None = None,
    reference_context_by_case_id: dict[str, dict] | None = None,
) -> ConsensusOutput:
    """Frozen legacy reviewer path (serves historical data; no new semantics)."""
    if dynamic is not None:
        workers = max(1, int(dynamic.max_workers))
        serial_delay = 0.0
    else:
        if case_concurrency is None:
            case_concurrency = DegradationConfig.from_env().case_concurrency
        workers = max(1, int(case_concurrency))
        # 0.3s 间隔只为串行时给模型服务留呼吸；并行时每个 worker 各睡一次只会
        # 把并行收益吃回去，故只在串行路径保留。
        serial_delay = 0.3 if workers <= 1 else 0.0

    llm = get_llm("deepseek")
    system_prompt = _load_consensus_prompt()
    total = len(multi_results)
    model = resolve_model(CONSENSUS_PROVIDER) if cache is not None else ""

    def _review_one(mr: MultiJudgeResult) -> tuple[ConsensusResult, bool]:
        ref_ctx = (
            reference_context_by_case_id.get(mr.case_id)
            if reference_context_by_case_id
            else None
        )
        user_prompt = _build_review_user_prompt(mr, reference_context=ref_ctx)
        key = (
            compute_key(
                kind=KIND_CONSENSUS,
                provider=CONSENSUS_PROVIDER,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                params=REVIEW_PARAMS,
            )
            if cache is not None
            else ""
        )
        cached = cache.get(key) if cache is not None else None

        if cached is not None:
            consensus = ConsensusResult(**cached)
            # 存的是上一轮的对象：强制换回本轮入参，保证命中/未命中的产物逐字节一致
            # （agent_name / raw_response 不参与 prompt，理论上可能不同）
            consensus.model_results = mr.judgments
            consensus = apply_reference_conflict_gate(consensus, ref_ctx)
            return consensus, True

        consensus = _call_review_api(
            llm=llm,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            case_id=mr.case_id,
            model_results=mr.judgments,
        )
        consensus = apply_reference_conflict_gate(consensus, ref_ctx)
        if cache is not None and consensus.final_analysis != REVIEW_FAILURE_ANALYSIS:
            cache.put(
                key,
                kind=KIND_CONSENSUS,
                provider=CONSENSUS_PROVIDER,
                model=model,
                case_id=mr.case_id,
                payload=consensus.model_dump(),
                params=REVIEW_PARAMS,
            )
        return consensus, False

    def _on_reviewed(pos: int, mr: MultiJudgeResult, outcome: tuple[ConsensusResult, bool]) -> None:
        consensus, cached = outcome
        if tracker is not None:
            if cached:
                tracker.add(reused=1)
            else:
                tracker.add(rerun=1)
        print(
            f"  [review] {mr.case_id} ({pos + 1}/{total}) {tag} "
            f"{'HIT ' if cached else ''}"
            f"stars={consensus.star_rating} agreement={consensus.agreement_level} "
            f"→ {consensus.final_coverage_status}",
            file=sys.stderr,
        )

    outcomes = run_parallel_ordered(
        multi_results,
        _review_one,
        max_workers=workers,
        thread_name_prefix="consensus-review",
        serial_delay=serial_delay,
        on_result=_on_reviewed,
        limit_provider=dynamic.limit_provider if dynamic else None,
        acquire_lease=dynamic.acquire_lease if dynamic else None,
        release_lease=dynamic.release_lease if dynamic else None,
    )
    results = [consensus for consensus, _ in outcomes]

    summary = _build_summary(results)
    return ConsensusOutput(
        total_cases=total,
        summary=summary,
        results=results,
    )


def _build_review_user_prompt(
    mr: MultiJudgeResult,
    reference_context: dict | None = None,
) -> str:
    """Present all judgments for one case to the review agent."""
    parts = []
    parts.append(f"## 案例: {mr.case_id}")
    parts.append("")
    parts.append("以下是对同一需求案例的多份裁判结果：")
    parts.append("")

    for i, (provider, judgment) in enumerate(mr.judgments.items(), 1):
        parts.append(f"### 裁判 {i}: {provider}")
        parts.append(f"- coverage_status: {judgment.get('coverage_status', 'N/A')}")
        parts.append(f"- difference_type: {judgment.get('difference_type', 'N/A')}")
        parts.append(f"- confidence: {judgment.get('confidence', 0):.2f}")
        parts.append(f"- analysis: {judgment.get('analysis', 'N/A')}")
        missing = judgment.get("missing_points", [])
        if missing:
            parts.append(f"- missing_points: {', '.join(missing)}")
        inconsistent = judgment.get("inconsistent_points", [])
        if inconsistent:
            parts.append(f"- inconsistent_points: {', '.join(inconsistent)}")
        parts.append(f"- suggested_action: {judgment.get('suggested_action', 'N/A')}")
        parts.append("")

    parts.append("请综合以上结果，输出共识判定 JSON。")
    prompt = "\n".join(parts)
    section = render_reference_prompt_section(reference_context, for_consensus=True)
    if section:
        return prompt + "\n\n" + section
    return prompt


def _call_review_api(
    llm,
    system_prompt: str,
    user_prompt: str,
    case_id: str,
    model_results: dict[str, dict],
    max_retries: int = 2,
) -> ConsensusResult:
    """Call LLM and parse JSON response for consensus review.

    5 星体系（ADR-004 v3 fusion）：star_rating 由 agreement_level +
    field_disagreements 联合映射。LLM 另行输出 inconsistent_attributes
    （HLR 与 ICD 的事实差异，主字段，供 Word 报告渲染），与
    field_disagreements（provider 间字段级分歧，辅助字段）互相独立。
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    for attempt in range(max_retries + 1):
        try:
            from app.v4.comparison.semantic_judge import _extract_json
            response = llm.chat(messages=messages, **REVIEW_PARAMS)
            content = _extract_json(response["content"])
            data = json.loads(content)
            consistent, divergent = _derive_consensus_details(data, model_results)
            # Weak models sometimes capitalize the level ("Full"). The star
            # mapper already lowercases, but the final-status branch below
            # compares literally — normalize once so both paths agree.
            agreement = str(
                data.get("agreement_level", "split") or "split"
            ).strip().lower()
            inconsistent_attributes = _parse_inconsistent_attributes(
                data.get("inconsistent_attributes", [])
            )
            field_disagreements = _parse_field_disagreements(
                data.get("field_disagreements", [])
            )
            star = _map_star_rating(agreement, field_disagreements)
            # 5★/4★/3★/2★ → 取多数 provider 的 coverage_status；1★ → 待确认
            if agreement in ("full", "majority") and star >= 2:
                final_status = _majority_status(model_results)
            else:
                final_status = "待确认"
            return ConsensusResult(
                case_id=case_id,
                model_results=model_results,
                agreement_level=agreement,
                star_rating=star,
                inconsistent_attributes=inconsistent_attributes,
                reference_conflicts=parse_reference_conflicts(
                    data.get("reference_conflicts", [])
                ),
                field_disagreements=field_disagreements,
                final_coverage_status=final_status,
                final_analysis=data.get("final_analysis", ""),
                confidence=float(data.get("confidence", 0.5)),
                consistent_agents=consistent,
                divergent_agents=divergent,
            )
        except (json.JSONDecodeError, KeyError, IndexError, ValueError):
            if attempt < max_retries:
                time.sleep(1.0)
                continue
        except Exception:
            if attempt < max_retries:
                time.sleep(2.0)
                continue

    return ConsensusResult(
        case_id=case_id,
        model_results=model_results,
        agreement_level="split",
        star_rating=1,
        inconsistent_attributes=[],
        field_disagreements=[],
        final_coverage_status="待确认",
        final_analysis=REVIEW_FAILURE_ANALYSIS,
        confidence=0.0,
        consistent_agents=[],
        divergent_agents=[],
    )


def _parse_inconsistent_attributes(raw: list) -> list[InconsistentAttribute]:
    """Parse inconsistent_attributes (EoICD-HLR 事实差异) with defensive coercion.

    LLM may return entries as dicts ({"attribute", "detail", "providers"}) or
    bare attribute-name strings. Malformed entries are dropped silently.
    """
    out: list[InconsistentAttribute] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, dict):
            try:
                out.append(InconsistentAttribute(**item))
            except Exception:
                continue
        elif isinstance(item, str) and item.strip():
            out.append(InconsistentAttribute(attribute=item.strip()))
    return out


def _parse_field_disagreements(raw: list) -> list[FieldDisagreement]:
    """Parse field_disagreements from LLM JSON response with defensive coercion.

    LLM may return entries as:
    - dicts: {"field": "Direction", "category": "key", ...}  → FieldDisagreement
    - strings: "Direction"  → converted to vague FieldDisagreement (legacy/edge case)
    Invalid entries are dropped silently.
    """
    category_aliases = {
        "key": "key",
        "关键": "key",
        "non_key": "non_key",
        "nonkey": "non_key",
        "非关键": "non_key",
        "vague": "vague",
        "模糊": "vague",
    }
    out: list[FieldDisagreement] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, dict):
            normalized = dict(item)
            category = (
                str(normalized.get("category", "") or "")
                .strip()
                .lower()
                .replace("-", "_")
            )
            # Literal 校验会在 "Key" / "关键" 上抛错并静默丢条目；先归一。
            normalized["category"] = category_aliases.get(category, "vague")
            try:
                out.append(FieldDisagreement(**normalized))
            except Exception:
                # Skip malformed entries; do not fail the whole response
                continue
        elif isinstance(item, str) and item.strip():
            # Legacy/edge: LLM returned bare field name string
            out.append(FieldDisagreement(field=item.strip(), category="vague"))
    return out


def _map_star_rating(agreement: str, field_disagreements: list) -> int:
    """Map (agreement_level, field_disagreements) to a 1-5 star rating (ADR-004 v2).

    Mapping table:
        5★: agreement=full,                  field_disagreements 为空
        4★: agreement=full,                  field_disagreements 非空（含 key/non_key/vague）
        3★: agreement=majority,              field_disagreements 无 key 字段
        2★: agreement=majority,              field_disagreements 含 ≥1 个 key 字段
        1★: agreement ∈ {split, single_source, no_consensus}

    The function never raises: an unrecognised agreement_level defaults to 1★
    so a malformed LLM response can never inflate the rating.
    """
    a = (agreement or "").lower()
    has_key = any(getattr(f, "category", "") == "key" for f in field_disagreements)
    has_any = bool(field_disagreements)
    if a in ("split", "single_source", "no_consensus"):
        return 1
    if a == "full":
        return 4 if has_any else 5
    if a == "majority":
        return 2 if has_key else 3
    return 1


_STATUS_ALIASES = {
    "covered": "covered",
    "已覆盖": "covered",
    "一致": "covered",
    "inconsistent": "inconsistent",
    "不一致": "inconsistent",
    "needs_review": "needs_review",
    "needsreview": "needs_review",
    "待确认": "needs_review",
    "需确认": "needs_review",
}


def _normalize_coverage_status(value) -> str:
    """Normalize provider status spellings to the three canonical values.

    Weak models occasionally echo ``Covered`` / ``已覆盖`` / ``需确认`` or
    use a hyphen/space instead of ``_``. Without normalization the same
    semantic status is counted as separate votes and can flip the final
    result. ``error`` and unknown values return "" (excluded from voting).
    Delegates to the shared pure helper (identical rules).
    """
    return pc.normalize_coverage_status(value)


def _majority_status(judgments: dict[str, dict]) -> str:
    """Return the strict-majority coverage_status across valid providers.

    The previous implementation returned the *first* agent listed in the
    review LLM's ``consistent_agents``. The review prompt asks the model to
    judge semantic agreement (not literal status equality), so on weaker
    models a semantically-consistent case can list a provider whose literal
    status differs first — flipping a 2-covered-1-inconsistent case to
    ``inconsistent``. Voting on the actual provider statuses fixes that.

    Ties (no strict majority) return ``needs_review``: the inputs disagree
    at the status level, so the safe display value is 待确认, not an
    arbitrary first vote. ``error`` votes are excluded.
    """
    from collections import Counter

    statuses: list[str] = []
    for judgment in judgments.values():
        if not isinstance(judgment, dict):
            continue
        normalized = _normalize_coverage_status(
            judgment.get("coverage_status")
        )
        if normalized:
            statuses.append(normalized)
    if not statuses:
        return "needs_review"
    counts = Counter(statuses)
    top_status, top_count = counts.most_common(1)[0]
    if top_count * 2 > len(statuses):
        return top_status
    return "needs_review"


def _derive_consensus_details(
    data: dict,
    judgments: dict[str, dict],
) -> tuple[list[str], list[str]]:
    """Derive consistent/divergent agents from LLM response or majority vote.

    Prefers explicit fields from LLM; falls back to majority voting on coverage_status.
    """
    consistent = list(data.get("consistent_agents", []))
    divergent = list(data.get("divergent_agents", []))

    if not consistent and not divergent:
        # Fallback: majority vote by coverage_status
        from collections import Counter
        statuses = [
            j.get("coverage_status", "") for j in judgments.values()
        ]
        counts = Counter(statuses)
        majority_status = counts.most_common(1)[0][0] if counts else ""
        for provider, j in judgments.items():
            if j.get("coverage_status", "") == majority_status:
                consistent.append(provider)
            else:
                divergent.append(provider)

    return consistent, divergent


_STATUS_CN = {"covered": "已覆盖", "inconsistent": "不一致", "needs_review": "待确认", "待确认": "待确认"}


def _build_summary(results: list[ConsensusResult]) -> dict:
    """Aggregate review statistics (5-key star_distribution, ADR-004)."""
    star_dist = {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0}
    agreement_dist: dict[str, int] = {}
    status_dist: dict[str, int] = {}

    for r in results:
        key = str(r.star_rating) if r.star_rating in (1, 2, 3, 4, 5) else "1"
        star_dist[key] += 1
        agreement_dist[r.agreement_level] = agreement_dist.get(r.agreement_level, 0) + 1
        cn = _STATUS_CN.get(r.final_coverage_status, r.final_coverage_status)
        status_dist[cn] = status_dist.get(cn, 0) + 1

    avg_stars = (
        sum(r.star_rating for r in results) / len(results)
        if results else 0.0
    )

    return {
        "total": len(results),
        "star_distribution": star_dist,
        "agreement_distribution": agreement_dist,
        "status_distribution": status_dist,
        "average_star_rating": round(avg_stars, 2),
    }


_consensus_template: str | None = None
_consensus_prompt: str | None = None
_consensus_sections: dict[int, str] | None = None

_PANEL_MARKER_RE = re.compile(r"^<!--\s*PANEL\s+K=(\d+)\s*-->\s*$", re.MULTILINE)
_TEMPLATE_TOKEN_RE = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")


def _load_consensus_template() -> str:
    """Raw dynamic prompt template text (three K variants with {{tokens}})."""
    global _consensus_template
    if _consensus_template is None:
        _consensus_template = load_prompt("consensus")
    return _consensus_template


def _consensus_section_map() -> dict[int, str]:
    global _consensus_sections
    if _consensus_sections is None:
        template = _load_consensus_template()
        matches = list(_PANEL_MARKER_RE.finditer(template))
        if not matches:
            raise pc.PanelContractError("consensus prompt template has no PANEL K sections")
        sections: dict[int, str] = {}
        for idx, match in enumerate(matches):
            k = int(match.group(1))
            start = match.end()
            # skip the single newline directly after the marker line
            if template.startswith("\r\n", start):
                start += 2
            elif start < len(template) and template[start] == "\n":
                start += 1
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(template)
            body = template[start:end]
            # Drop the single structural newline that precedes the next
            # marker / the end of the template file.
            if body.endswith("\n"):
                body = body[:-1]
            sections[k] = body
        _consensus_sections = sections
    return _consensus_sections


def render_consensus_system_prompt(
    k: int,
    judge_names: Sequence[str],
    *,
    model_names: Sequence[str] | None = None,
) -> str:
    """Render the dynamic reviewer system prompt for actual adopted panel K.

    Only the K-matching template section is used and the actual adopted
    instance ids (in adopted order) are substituted for ``{{judgeN}}``;
    ``{{judgeN_model}}`` receives the actual model name (for prose fields) and
    falls back to the instance id when ``model_names`` is omitted so legacy
    rendering stays byte-identical.  When model names are supplied, a naming
    convention block is appended: structured provider fields keep instance
    ids, prose uses actual model names.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k not in (1, 2, 3):
        raise pc.PanelContractError(f"unsupported reviewer panel size K={k!r}")
    names = tuple(judge_names)
    if len(names) != k:
        raise pc.PanelContractError(f"panel size K={k} requires exactly {k} judge names, got {len(names)}")
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise pc.PanelContractError("judge names must be non-empty strings")
    if len(set(names)) != len(names):
        raise pc.PanelContractError("judge names must be unique")
    if model_names is None:
        models = names
    else:
        models = tuple(model_names)
        if len(models) != k:
            raise pc.PanelContractError(
                f"panel size K={k} requires exactly {k} model names, got {len(models)}"
            )
        for label in models:
            if not isinstance(label, str) or not label.strip():
                raise pc.PanelContractError("judge model names must be non-empty strings")
    section = _consensus_section_map().get(k)
    if section is None:
        raise pc.PanelContractError(f"consensus prompt template has no K={k} section")
    values: dict[str, str] = {
        "count": str(k),
        "count_cn": {1: "一", 2: "两", 3: "三"}[k],
    }
    for idx, name in enumerate(names, 1):
        model_label = models[idx - 1]
        values[f"judge{idx}"] = name
        values[f"judge{idx}_cap"] = name[:1].upper() + name[1:]
        values[f"judge{idx}_model"] = model_label
        values[f"judge{idx}_model_cap"] = model_label[:1].upper() + model_label[1:]

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise pc.PanelContractError(f"unknown/unfilled consensus template token: {key!r}")
        return values[key]

    rendered = _TEMPLATE_TOKEN_RE.sub(_sub, section)
    if model_names is not None:
        mapping = "\n".join(
            f"- 裁判标识 `{name}` → 实际模型名 `{models[idx]}`"
            for idx, name in enumerate(names)
        )
        ids_example = "、".join(f"`{name}`" for name in names)
        models_example = "、".join(f"`{models[idx]}`" for idx in range(k))
        rendered += (
            "\n\n## 裁判标识与实际模型名（必须遵守）\n"
            f"{mapping}\n\n"
            f"1. 结构化字段 `providers`、`consistent_agents`、`divergent_agents` "
            f"必须填写裁判标识（{ids_example}），不得改写为模型名。\n"
            f"2. `final_analysis` 以及 `detail`、`values` 等自然语言文字中引用裁判时，"
            f"必须使用对应的实际模型名（{models_example}），不要只写裁判标识。\n"
        )
    return rendered


def _load_consensus_prompt() -> str:
    """Legacy system prompt (byte-identical to the historical consensus.md)."""
    global _consensus_prompt
    if _consensus_prompt is None:
        _consensus_prompt = render_consensus_system_prompt(3, _LEGACY_CONSENSUS_ROSTER)
    return _consensus_prompt


# ===========================================================================
# F3-04 W3a authoritative reviewer implementation
# ===========================================================================

_VALID_AGREEMENTS = frozenset({"full", "majority", "split"})
_TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens", "max_output_tokens", "max_output"})
#: Base fields of ConsensusResult produced from reviewer output.  The whole
#: pre-cap/pre-gate snapshot is stored in the new cache envelope for audit;
#: on read only the reviewer-output fields are re-validated and star/status
#: are recomputed against the current panel, caps and gate.
_RAW_RESULT_FIELDS = (
    "agreement_level",
    "star_rating",
    "inconsistent_attributes",
    "reference_conflicts",
    "field_disagreements",
    "final_coverage_status",
    "final_analysis",
    "confidence",
    "consistent_agents",
    "divergent_agents",
)


def _review_judgments_authoritative(
    multi_results: list[MultiJudgeResult],
    *,
    cache,
    tag: str,
    tracker,
    case_concurrency: int | None,
    dynamic: DynamicConcurrency | None,
    reference_context_by_case_id: dict[str, dict] | None,
    snapshot: "TaskModelSnapshot",
    degradation_config: DegradationConfig | None,
    judge_model_names_by_case_id: Mapping[str, Mapping[str, str]] | None = None,
) -> ConsensusOutput:
    # Authoritative reviewer path only (legacy snapshot=None path untouched).
    raise_if_cancelled()
    cfg = degradation_config if degradation_config is not None else DegradationConfig()
    if dynamic is not None:
        workers = max(1, int(dynamic.max_workers))
    else:
        concurrency = case_concurrency if case_concurrency is not None else cfg.case_concurrency
        workers = max(1, int(concurrency))

    roles = getattr(snapshot, "roles", None)
    if not isinstance(roles, Mapping) or "reviewer" not in roles:
        raise pc.PanelContractError("frozen snapshot has no roles['reviewer'] chain")
    reviewer_chain = tuple(roles["reviewer"])
    if not reviewer_chain:
        raise pc.PanelContractError("frozen snapshot roles['reviewer'] chain is empty")
    for instance_id in reviewer_chain:
        if not isinstance(instance_id, str) or not instance_id.strip():
            raise pc.PanelContractError("reviewer chain entries must be non-empty instance ids")
    if len(set(reviewer_chain)) != len(reviewer_chain):
        raise pc.PanelContractError("reviewer chain must not contain duplicate instance ids")

    raw_frozen = getattr(snapshot, "judge_candidates", None)
    if isinstance(raw_frozen, (str, bytes)) or not isinstance(raw_frozen, Sequence) or not raw_frozen:
        raise pc.PanelContractError("frozen snapshot has no non-empty judge_candidates sequence")
    frozen_candidates: list[str] = []
    for candidate in raw_frozen:
        if not isinstance(candidate, str) or not candidate.strip():
            raise pc.PanelContractError("frozen snapshot judge_candidates entries must be non-empty instance ids")
        if candidate in frozen_candidates:
            raise pc.PanelContractError("frozen snapshot judge_candidates must not contain duplicates")
        frozen_candidates.append(candidate)
    frozen_models = getattr(snapshot, "models", None)
    if not isinstance(frozen_models, Mapping):
        raise pc.PanelContractError("frozen snapshot has no models mapping")
    for candidate in frozen_candidates:
        if candidate not in frozen_models:
            raise pc.PanelContractError(
                f"frozen snapshot judge candidate {candidate!r} is not a selected snapshot model"
            )
    frozen_target = min(pc.MAX_ADOPTED_JUDGES, len(frozen_candidates))

    # Validate every input panel against the frozen snapshot BEFORE any model
    # call: self-declared adopted IDs, incomplete metadata, masked judge error
    # placeholders or malformed judge field types fail explicitly and cleanly
    # instead of reaching prompts/model_results or being counted as successes.
    items: list[tuple[MultiJudgeResult, pc.CasePanel]] = []
    for mr in multi_results:
        panel = pc.resolve_case_panel(mr, require_authoritative=True)
        if not panel.authoritative:
            raise pc.PanelContractError(f"case {panel.case_id!r}: legacy/unknown metadata cannot use the frozen reviewer path")
        if tuple(panel.candidates) != tuple(frozen_candidates):
            raise pc.PanelContractError(
                f"case {panel.case_id!r}: authoritative candidate_providers must equal the frozen snapshot judge_candidates in order"
            )
        if panel.target != frozen_target:
            raise pc.PanelContractError(
                f"case {panel.case_id!r}: authoritative target {panel.target!r} must equal frozen target {frozen_target}"
            )
        for provider in panel.adopted_order:
            if provider not in frozen_candidates:
                raise pc.PanelContractError(
                    f"case {panel.case_id!r}: adopted provider {provider!r} is not a frozen snapshot judge candidate"
                )
        items.append((mr, panel))

    mock_runtime = bool(use_mock_llm())
    _consensus_section_map()  # fail early on a broken prompt template
    total = len(items)

    def _review_one(item: tuple[MultiJudgeResult, pc.CasePanel]) -> ConsensusResult:
        mr, panel = item
        ref_ctx = (
            reference_context_by_case_id.get(mr.case_id)
            if reference_context_by_case_id
            else None
        )
        return _review_case_authoritative(
            mr=mr,
            panel=panel,
            snapshot=snapshot,
            reviewer_chain=reviewer_chain,
            cache=cache,
            cfg=cfg,
            reference_context=ref_ctx,
            mock_runtime=mock_runtime,
            judge_model_names=(
                judge_model_names_by_case_id.get(mr.case_id)
                if judge_model_names_by_case_id
                else None
            ),
        )

    def _on_reviewed(pos: int, item, result: ConsensusResult) -> None:
        mr, _panel = item
        if tracker is not None:
            if result.review_source == "cache":
                tracker.add(reused=1)
            elif result.review_source in ("fresh", "fallback", "mock"):
                tracker.add(rerun=1)
        print(
            f"  [review] {mr.case_id} ({pos + 1}/{total}) {tag} "
            f"{'HIT ' if result.review_source == 'cache' else ''}"
            f"stars={result.star_rating} agreement={result.agreement_level} "
            f"→ {result.final_coverage_status} "
            f"[source={result.review_source} k={result.adopted_count}]",
            file=sys.stderr,
        )

    results = list(
        run_parallel_ordered(
            items,
            _review_one,
            max_workers=workers,
            thread_name_prefix="consensus-review",
            serial_delay=0.0,
            on_result=_on_reviewed,
            limit_provider=dynamic.limit_provider if dynamic else None,
            acquire_lease=dynamic.acquire_lease if dynamic else None,
            release_lease=dynamic.release_lease if dynamic else None,
        )
    )
    # Cancellation observed after workers finish also wins over returning any
    # authoritative results (late cancelled work never becomes a stage output).
    raise_if_cancelled()
    summary = _build_summary(results)
    output = _build_authoritative_output(results, summary)
    raise_if_cancelled()
    return output


def _build_authoritative_output(results: list[ConsensusResult], summary: dict) -> ConsensusOutput:
    actual_reviewers: list[str] = []
    role_usage: list[dict] = []
    sources = {"fresh": 0, "cache": 0, "fallback": 0, "conservative": 0, "mock": 0}
    k_distribution = {"0": 0, "1": 0, "2": 0, "3": 0}
    failed_role_attempts = 0
    for result in results:
        role_usage.extend(copy.deepcopy(ev) for ev in result.role_usage)
        source = result.review_source
        if source in sources:
            sources[source] += 1
        if source in ("fresh", "cache") and result.reviewer_instance_id:
            if result.reviewer_instance_id not in actual_reviewers:
                actual_reviewers.append(result.reviewer_instance_id)
        k_key = str(result.adopted_count) if result.adopted_count is not None else "0"
        if k_key in k_distribution:
            k_distribution[k_key] += 1
        failed_role_attempts += sum(
            1 for ev in result.role_usage if ev.get("event") == pc.EVENT_ATTEMPT and ev.get("outcome") == pc.OUTCOME_FAILED
        )
    metadata = {
        "namespace": REVIEW_CACHE_NAMESPACE,
        "payload_schema": REVIEW_CACHE_SCHEMA,
        "role": REVIEW_ROLE,
        "stage": REVIEW_STAGE,
        "sources": sources,
        "k_distribution": k_distribution,
        "actual_reviewers": list(actual_reviewers),
        "failed_role_attempts": failed_role_attempts,
    }
    return ConsensusOutput(
        total_cases=len(results),
        summary=summary,
        results=results,
        authoritative=True,
        actual_reviewers=actual_reviewers,
        role_usage=role_usage,
        metadata=metadata,
    )


_AUTHORITATIVE_REVIEW_SOURCES = frozenset({"fresh", "cache", "fallback", "conservative", "mock"})


def _validate_authoritative_consensus_result(result: Any, *, where: str) -> None:
    """Strictly validate one new-path authoritative ``ConsensusResult`` row.

    Used by the public pure partial-reconsensus merge.  Legacy/default rows
    (review_source/adopted_order/adopted_count missing or inconsistent) are
    rejected; attribution must match its source; role events must use the
    exact public role-usage schema for the reviewer/review stage.
    """
    prefix = f"{where}: "
    if not isinstance(result, ConsensusResult):
        raise pc.PanelContractError(prefix + "expected a ConsensusResult instance")
    case_id = result.case_id
    if not isinstance(case_id, str) or not case_id.strip():
        raise pc.PanelContractError(prefix + "case_id must be a non-empty string")
    source = result.review_source
    if source not in _AUTHORITATIVE_REVIEW_SOURCES:
        raise pc.PanelContractError(prefix + "legacy/non-authoritative result (review_source missing or unknown)")
    adopted = result.adopted_order
    if not isinstance(adopted, list) or any(not isinstance(p, str) or not p.strip() for p in adopted) or len(set(adopted)) != len(adopted):
        raise pc.PanelContractError(prefix + "adopted_order must be an explicit list of unique non-empty judge ids")
    adopted_count = result.adopted_count
    if isinstance(adopted_count, bool) or not isinstance(adopted_count, int) or adopted_count != len(adopted):
        raise pc.PanelContractError(prefix + "adopted_count must equal len(adopted_order)")
    model_results = result.model_results
    if not isinstance(model_results, Mapping) or list(model_results.keys()) != list(adopted):
        raise pc.PanelContractError(prefix + "model_results keys must exactly equal adopted_order")
    for provider in adopted:
        if not pc.is_live_judgment(model_results[provider]):
            raise pc.PanelContractError(prefix + f"model_results[{provider!r}] is not a live valid judge success")
    if not isinstance(result.judge_failures, list):
        raise pc.PanelContractError(prefix + "judge_failures must be a list")
    role_usage = result.role_usage
    if not isinstance(role_usage, list):
        raise pc.PanelContractError(prefix + "role_usage must be a list")
    for idx, event in enumerate(role_usage):
        if not isinstance(event, Mapping) or set(event.keys()) != set(pc.ROLE_USAGE_KEYS):
            raise pc.PanelContractError(prefix + f"role_usage[{idx}] does not match the public role usage event schema")
        if event.get("role") != REVIEW_ROLE or event.get("stage") != REVIEW_STAGE:
            raise pc.PanelContractError(prefix + f"role_usage[{idx}] must be reviewer/review role events")

    def _reject(msg: str) -> None:
        raise pc.PanelContractError(prefix + msg)

    inst = result.reviewer_instance_id
    configured = result.reviewer_configured_model
    returned = result.reviewer_returned_model
    attributed = result.reviewer_model
    model_source = result.reviewer_model_source
    mock = result.reviewer_mock
    if source == "conservative":
        if adopted or model_results or any(v is not None for v in (inst, configured, returned, attributed, model_source)) or mock:
            _reject("conservative result must have no judges, model_results or reviewer attribution")
        if not role_usage:
            _reject("conservative result requires its skipped settlement role event")
    elif source == "fallback":
        if not adopted:
            _reject("fallback result requires actual adopted judges (K=0 must use conservative)")
        if any(v is not None for v in (inst, configured, returned, attributed, model_source)) or mock:
            _reject("terminal fallback must not carry successful reviewer attribution")
        if not role_usage:
            _reject("fallback result requires role usage events")
    elif source == "mock":
        if not adopted:
            _reject("synthetic mock result requires actual adopted judges")
        if not mock or inst is not None or configured is not None or returned is not None or attributed != "mock" or model_source != "synthetic":
            _reject("mock result attribution must be synthetic with reviewer identity/configured/returned fields None")
        if not role_usage:
            _reject("mock result requires role usage events")
    else:  # fresh / cache real reviewer success
        if not adopted:
            _reject("fresh/cache reviewer success requires actual adopted judges (K=0 must use conservative)")
        if mock:
            _reject("fresh/cache real reviewer success cannot be marked mock")
        if not isinstance(inst, str) or not inst.strip():
            _reject("fresh/cache requires a real reviewer_instance_id")
        if not isinstance(configured, str) or not configured.strip():
            _reject("fresh/cache requires reviewer_configured_model audit identity")
        if model_source == "returned":
            if not isinstance(returned, str) or not returned.strip() or attributed != returned:
                _reject("returned attribution requires reviewer_model == non-empty reviewer_returned_model")
        elif model_source == "unknown":
            if returned is not None or attributed is not None:
                _reject("unknown attribution requires reviewer_returned_model=None and reviewer_model=None")
        else:
            _reject("fresh/cache reviewer_model_source must be 'returned' or 'unknown'")
        if not role_usage:
            _reject("fresh/cache result requires role usage events")


def merge_authoritative_consensus(
    original: ConsensusOutput,
    replacements: Sequence[ConsensusResult] | ConsensusOutput,
) -> ConsensusOutput:
    """Pure additive helper: rebuild an authoritative ``ConsensusOutput`` after
    selective Step 5.6 re-review / re-consensus.

    ``original`` must be an authoritative new-path output (legacy outputs and
    legacy/result rows are rejected with :class:`PanelContractError`).
    ``replacements`` is either a sequence of authoritative ``ConsensusResult``
    rows or an authoritative ``ConsensusOutput`` (e.g. the direct return of
    ``review_judgments([mr_for_case], snapshot=..., ...)``).  Each replacement
    must carry unique valid authoritative metadata and target an existing
    ``case_id`` of ``original`` (no additions/deletions, duplicates or unknown
    cases).  Original result order is preserved; matching positions are
    replaced by deep copies.  Inputs are never mutated.

    The returned output is freshly built through ``_build_authoritative_output``:
    ``authoritative=True``; ``summary`` recomputed from merged results;
    ``actual_reviewers``, flattened ``role_usage``, ``metadata`` (namespace,
    sources counts, k_distribution, actual_reviewers, failed_role_attempts)
    recomputed; ``generated_at`` preserved from ``original``.  This function
    performs zero model, network or cache operations.
    """
    if not isinstance(original, ConsensusOutput):
        raise pc.PanelContractError("original must be an authoritative ConsensusOutput")
    if original.authoritative is not True:
        raise pc.PanelContractError("original ConsensusOutput is legacy/non-authoritative; partial reconsensus merge refuses it")
    original_results = list(original.results)
    if isinstance(original.total_cases, bool) or not isinstance(original.total_cases, int) or original.total_cases != len(original_results):
        raise pc.PanelContractError("original ConsensusOutput total_cases does not match its results")
    index: dict[str, int] = {}
    for pos, result in enumerate(original_results):
        _validate_authoritative_consensus_result(result, where=f"original.result[{pos}]")
        if result.case_id in index:
            raise pc.PanelContractError(f"original ConsensusOutput contains duplicate case_id {result.case_id!r}")
        index[result.case_id] = pos

    if isinstance(replacements, ConsensusOutput):
        if replacements.authoritative is not True:
            raise pc.PanelContractError("replacement ConsensusOutput is legacy/non-authoritative; merge refuses it")
        if isinstance(replacements.total_cases, bool) or not isinstance(replacements.total_cases, int) or replacements.total_cases != len(replacements.results):
            raise pc.PanelContractError("replacement ConsensusOutput total_cases does not match its results")
        replacement_results = list(replacements.results)
    elif isinstance(replacements, (str, bytes, Mapping)) or not isinstance(replacements, Sequence):
        raise pc.PanelContractError("replacements must be a sequence of authoritative ConsensusResult or an authoritative ConsensusOutput")
    else:
        replacement_results = list(replacements)

    selected: dict[str, ConsensusResult] = {}
    for pos, replacement in enumerate(replacement_results):
        _validate_authoritative_consensus_result(replacement, where=f"replacement[{pos}]")
        if replacement.case_id in selected:
            raise pc.PanelContractError(f"replacements contain duplicate case_id {replacement.case_id!r}")
        if replacement.case_id not in index:
            raise pc.PanelContractError(f"replacement case_id {replacement.case_id!r} does not exist in the original ConsensusOutput")
        selected[replacement.case_id] = replacement

    merged_results = [
        (selected.get(result.case_id, result)).model_copy(deep=True)
        for result in original_results
    ]
    summary = _build_summary(merged_results)
    output = _build_authoritative_output(merged_results, summary)
    output.generated_at = original.generated_at
    return output


def _adopted_judgments(mr: MultiJudgeResult, panel: pc.CasePanel) -> dict[str, dict]:
    return {provider: copy.deepcopy(mr.judgments[provider]) for provider in panel.adopted_order}


def _configured_model_of(snapshot: "TaskModelSnapshot", instance_id: str) -> str:
    try:
        selected = snapshot.models[instance_id]
        model = getattr(selected, "model", "")
        return model if isinstance(model, str) else ""
    except Exception:  # noqa: BLE001 — audit fallback only
        return ""


def _clean_model_label(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127).strip()
    return cleaned[:120]


def _review_judge_model_labels(
    snapshot: "TaskModelSnapshot",
    panel_order: tuple[str, ...],
    overrides: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Actual model label per adopted judge for prose; unique per panel."""
    raw: list[str] = []
    for instance_id in panel_order:
        label = ""
        if isinstance(overrides, Mapping):
            label = _clean_model_label(overrides.get(instance_id))
        if not label:
            label = _clean_model_label(_configured_model_of(snapshot, instance_id))
        if not label:
            try:
                selected = snapshot.models[instance_id]
                label = _clean_model_label(getattr(selected, "display_name", ""))
            except Exception:  # noqa: BLE001 — prompt fallback only
                label = ""
        raw.append(label or instance_id)
    counts: dict[str, int] = {}
    for label in raw:
        counts[label] = counts.get(label, 0) + 1
    return tuple(
        f"{label}（{instance_id}）" if counts[label] > 1 else label
        for label, instance_id in zip(raw, panel_order)
    )


def _build_authoritative_review_user_prompt(
    *,
    case_id: str,
    panel_order: tuple[str, ...],
    adopted_judgments: dict[str, dict],
    reference_context: dict | None = None,
    judge_model_names: Mapping[str, str] | None = None,
) -> str:
    """Project only the actual adopted judgments to the reviewer (dynamic K)."""
    k = len(panel_order)
    parts: list[str] = []
    parts.append(f"## 案例: {case_id}")
    parts.append("")
    if k == 1:
        parts.append(f"以下是该需求案例仅有的一位实际裁判结果（实际裁判实例：{panel_order[0]}）：")
    else:
        parts.append(f"以下是对同一需求案例实际采用的 {k} 份裁判结果（按实际采用顺序列出）：")
    parts.append("")
    for i, provider in enumerate(panel_order, 1):
        judgment = adopted_judgments.get(provider) or {}
        model_label = ""
        if isinstance(judge_model_names, Mapping):
            model_label = _clean_model_label(judge_model_names.get(provider))
        heading = f"### 裁判 {i}: {provider}"
        if model_label:
            heading += f"（实际模型：{model_label}）"
        parts.append(heading)
        parts.append(f"- coverage_status: {judgment.get('coverage_status', 'N/A')}")
        parts.append(f"- difference_type: {judgment.get('difference_type', 'N/A')}")
        parts.append(f"- confidence: {judgment.get('confidence', 0):.2f}")
        parts.append(f"- analysis: {judgment.get('analysis', 'N/A')}")
        missing = judgment.get("missing_points", [])
        if missing:
            parts.append(f"- missing_points: {', '.join(missing)}")
        inconsistent = judgment.get("inconsistent_points", [])
        if inconsistent:
            parts.append(f"- inconsistent_points: {', '.join(inconsistent)}")
        parts.append(f"- suggested_action: {judgment.get('suggested_action', 'N/A')}")
        parts.append("")
    if k == 1:
        parts.append("请整理并校验以上这一份实际裁判结果，输出评审 JSON。")
    else:
        parts.append(f"请综合以上 {k} 位实际采用裁判的结果，输出评审 JSON。")
    prompt = "\n".join(parts)
    section = render_reference_prompt_section(reference_context, for_consensus=True)
    if section:
        return prompt + "\n\n" + section
    return prompt


def _current_job_chat_cancel_token():
    """Return a cooperative ``CancelToken`` backed by the trusted bound Job root.

    Wraps the real ``Job.cancel_event`` via the public externally-backed
    ``CancelToken(event=...)`` form, so in-flight reviewer clients can abort
    cooperatively and raw ``Event.set()`` / ``Job.request_cancel()`` are
    observed immediately.  Returns ``None`` when no Job is bound (CLI/legacy
    test paths), preserving the historical reviewer chat call shape; every
    authoritative checkpoint still runs (no-op unbound).  The legacy
    ``snapshot=None`` path never calls this bridge.
    """
    try:
        from app.job_log import current_job

        job = current_job()
        if job is None:
            return None
        event = getattr(job, "cancel_event", None)
        if event is None:
            return None
        from app.v4.orchestration.cancellation import CancelToken

        return CancelToken(event=event)
    except Exception:  # noqa: BLE001 — checkpoints still guard the call
        return None


def _review_case_authoritative(
    *,
    mr: MultiJudgeResult,
    panel: pc.CasePanel,
    snapshot: "TaskModelSnapshot",
    reviewer_chain: tuple[str, ...],
    cache,
    cfg: DegradationConfig,
    reference_context: dict | None,
    mock_runtime: bool,
    judge_model_names: Mapping[str, str] | None = None,
) -> ConsensusResult:
    # Authoritative reviewer path only (legacy snapshot=None untouched).
    # Cancellation root of the trusted bound Job wins over any late success.
    raise_if_cancelled()
    chat_cancel = _current_job_chat_cancel_token()
    k = panel.k
    if k == 0:
        # Never call a reviewer model, never read/write reviewer result cache.
        result = _build_conservative_no_judge_result(
            mr=mr, panel=panel, cfg=cfg, reference_context=reference_context
        )
        raise_if_cancelled()
        return result

    adopted = _adopted_judgments(mr, panel)
    judge_labels = _review_judge_model_labels(snapshot, panel.adopted_order, judge_model_names)
    judge_label_map = dict(zip(panel.adopted_order, judge_labels))
    judge_alias_map = {label: provider for provider, label in judge_label_map.items()}
    system_prompt = render_consensus_system_prompt(
        k, panel.adopted_order, model_names=judge_labels
    )
    user_prompt = _build_authoritative_review_user_prompt(
        case_id=mr.case_id,
        panel_order=panel.adopted_order,
        adopted_judgments=adopted,
        reference_context=reference_context,
        judge_model_names=judge_label_map,
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    events: list[dict] = []
    attempt_counter = 0

    for candidate_index, instance_id in enumerate(reviewer_chain, 1):
        # Cancellation stops starting any new candidate (binding/cache/chat).
        raise_if_cancelled()
        # ---- resolve frozen process-local binding -------------------------
        try:
            binding = snapshot.resolve_client(instance_id)
            configured_model = str(getattr(binding, "model", "") or "")
            frozen_thinking = bool(getattr(binding, "thinking", False))
        except Exception as exc:  # noqa: BLE001 — config/binding failure is a candidate failure
            category, failure_type = pc.classify_role_failure(exc)
            attempt_counter += 1
            events.append(
                pc.build_role_usage_event(
                    role=REVIEW_ROLE,
                    stage=REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="mock" if mock_runtime else "llm",
                    instance_id=instance_id,
                    configured_model=_configured_model_of(snapshot, instance_id),
                    case_id=mr.case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category,
                    failure_type=failure_type,
                    failure_stage="call",
                )
            )
            raise_if_cancelled()
            continue

        # ---- new-namespace cache lookup (one key per candidate identity) ---
        key = ""
        if cache is not None and not mock_runtime:
            key = compute_key(
                kind=KIND_CONSENSUS,
                provider=instance_id,
                model=configured_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                params=dict(REVIEW_PARAMS),
                thinking=frozen_thinking,
                namespace=REVIEW_CACHE_NAMESPACE,
            )
            hit = _read_review_cache(
                cache,
                key,
                instance_id=instance_id,
                configured_model=configured_model,
                thinking=frozen_thinking,
                adopted_order=panel.adopted_order,
                k=k,
                model_results=adopted,
                case_id=mr.case_id,
            )
            if hit is not None:
                raw, attribution = hit
                # Cancellation observed during lookup/validation wins over the hit.
                raise_if_cancelled()
                events.append(
                    pc.build_role_usage_event(
                        role=REVIEW_ROLE,
                        stage=REVIEW_STAGE,
                        event=pc.EVENT_SETTLEMENT,
                        outcome=pc.OUTCOME_SUCCEEDED,
                        source="cache",
                        attribution=attribution,
                        case_id=mr.case_id,
                    )
                )
                raise_if_cancelled()
                result = _finalize_reviewer_success(
                    raw=raw,
                    mr=mr,
                    panel=panel,
                    cfg=cfg,
                    reference_context=reference_context,
                    attribution=attribution,
                    source="cache",
                    role_usage=events,
                )
                raise_if_cancelled()
                return result

        # Cancellation may have been requested during cache lookup/validation:
        # never start a new model call after it was observed.
        raise_if_cancelled()

        # ---- one real attempt on this candidate ---------------------------
        attempt_counter += 1
        source_kind = "mock" if mock_runtime else "llm"
        chat_kwargs: dict[str, Any] = dict(REVIEW_PARAMS)
        if chat_cancel is not None:
            # Cooperative child token bridged from the trusted bound Job root
            # (unbound CLI/tests keep the historical call shape without cancel=).
            chat_kwargs["cancel"] = chat_cancel
        try:
            llm = get_llm(instance_id, binding=binding)
            response = llm.chat(messages=messages, **chat_kwargs)
        except Exception as exc:  # noqa: BLE001 — JobCancelled/CallCancelled are BaseException and propagate
            category, failure_type = pc.classify_role_failure(exc)
            events.append(
                pc.build_role_usage_event(
                    role=REVIEW_ROLE,
                    stage=REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source=source_kind,
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=mr.case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category,
                    failure_type=failure_type,
                    failure_stage="call",
                )
            )
            # A cancellation requested during the failing call also stops the
            # chain: never fall through to the next candidate after cancel.
            raise_if_cancelled()
            continue

        # Cancellation requested while the call was in flight wins over any
        # late reply (valid or otherwise).  Checked outside except Exception so
        # JobCancelled / any BaseException propagate unchanged.
        raise_if_cancelled()

        if not isinstance(response, Mapping):
            events.append(
                pc.build_role_usage_event(
                    role=REVIEW_ROLE,
                    stage=REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source=source_kind,
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=mr.case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category="invalid_output",
                    failure_type="invalid_response_shape",
                    failure_stage="validation",
                )
            )
            raise_if_cancelled()
            continue

        attribution = pc.attribute_chat_response(
            response,
            instance_id=instance_id,
            configured_model=configured_model,
            mock=mock_runtime,
        )
        content = response.get("content")
        finish_reason = response.get("finish_reason")
        is_mock_reply = mock_runtime or attribution.synthetic_mock

        if is_mock_reply:
            # Synthetic mock replies are labelled mock, never cached and never
            # attributed to a real provider model.  Parsing is the legacy
            # lenient shape (mock preset is a reverse-judgment style object).
            raw = _normalize_mock_reviewer_reply(
                content,
                model_results=adopted,
                panel_order=panel.adopted_order,
                k=k,
            )
            if raw is None:
                events.append(
                    pc.build_role_usage_event(
                        role=REVIEW_ROLE,
                        stage=REVIEW_STAGE,
                        event=pc.EVENT_ATTEMPT,
                        outcome=pc.OUTCOME_FAILED,
                        source="mock",
                        instance_id=instance_id,
                        configured_model=configured_model,
                        attribution=attribution,
                        case_id=mr.case_id,
                        attempt=attempt_counter,
                        candidate_index=candidate_index,
                        failure_category="invalid_output",
                        failure_type="mock_reply_unparseable",
                        failure_stage="validation",
                    )
                )
                raise_if_cancelled()
                continue
            events.append(
                pc.build_role_usage_event(
                    role=REVIEW_ROLE,
                    stage=REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_SUCCEEDED,
                    source="mock",
                    attribution=attribution,
                    case_id=mr.case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                )
            )
            events.append(
                pc.build_role_usage_event(
                    role=REVIEW_ROLE,
                    stage=REVIEW_STAGE,
                    event=pc.EVENT_SETTLEMENT,
                    outcome=pc.OUTCOME_SUCCEEDED,
                    source="mock",
                    attribution=attribution,
                    case_id=mr.case_id,
                )
            )
            raise_if_cancelled()
            result = _finalize_reviewer_success(
                raw=raw,
                mr=mr,
                panel=panel,
                cfg=cfg,
                reference_context=reference_context,
                attribution=attribution,
                source="mock",
                role_usage=events,
            )
            raise_if_cancelled()
            return result

        # ---- strict substantive validation of real reviewer output --------
        raw, error_code = _parse_and_validate_reviewer_output(
            content,
            finish_reason=finish_reason,
            k=k,
            panel_order=panel.adopted_order,
            model_results=adopted,
            case_id=mr.case_id,
            provider_aliases=judge_alias_map,
        )
        if raw is None:
            events.append(
                pc.build_role_usage_event(
                    role=REVIEW_ROLE,
                    stage=REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="llm",
                    instance_id=instance_id,
                    configured_model=configured_model,
                    attribution=attribution,
                    case_id=mr.case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category="invalid_output",
                    failure_type=error_code or "invalid_output",
                    failure_stage="validation",
                )
            )
            raise_if_cancelled()
            continue

        events.append(
            pc.build_role_usage_event(
                role=REVIEW_ROLE,
                stage=REVIEW_STAGE,
                event=pc.EVENT_ATTEMPT,
                outcome=pc.OUTCOME_SUCCEEDED,
                source="llm",
                attribution=attribution,
                case_id=mr.case_id,
                attempt=attempt_counter,
                candidate_index=candidate_index,
            )
        )
        # Only a substantively valid live success is cached; raw pre-cap /
        # pre-gate output + provenance are stored under the new namespace.
        # Cancellation observed before the write must prevent any cache mutation.
        raise_if_cancelled()
        if cache is not None and key:
            envelope = {
                "schema": REVIEW_CACHE_SCHEMA,
                "namespace": REVIEW_CACHE_NAMESPACE,
                "case_id": mr.case_id,
                "identity": {
                    "instance_id": instance_id,
                    "configured_model": configured_model,
                    "thinking": frozen_thinking,
                    "adopted_order": list(panel.adopted_order),
                },
                "provenance": attribution.to_dict(),
                "result": raw.model_dump(mode="json", include=set(_RAW_RESULT_FIELDS)),
            }
            cache.put(
                key,
                kind=KIND_CONSENSUS,
                provider=instance_id,
                model=configured_model,
                case_id=mr.case_id,
                payload=envelope,
                params=dict(REVIEW_PARAMS),
            )
        # Cancellation raised while/after the write also wins: no settlement
        # or result is returned after cancellation was observed.
        raise_if_cancelled()
        events.append(
            pc.build_role_usage_event(
                role=REVIEW_ROLE,
                stage=REVIEW_STAGE,
                event=pc.EVENT_SETTLEMENT,
                outcome=pc.OUTCOME_SUCCEEDED,
                source="llm",
                attribution=attribution,
                case_id=mr.case_id,
            )
        )
        raise_if_cancelled()
        result = _finalize_reviewer_success(
            raw=raw,
            mr=mr,
            panel=panel,
            cfg=cfg,
            reference_context=reference_context,
            attribution=attribution,
            source="fresh",
            role_usage=events,
        )
        raise_if_cancelled()
        return result

    # ---- every reviewer candidate failed: factual terminal fallback --------
    # Cancellation always wins over the factual terminal fallback settlement.
    raise_if_cancelled()
    events.append(
        pc.build_role_usage_event(
            role=REVIEW_ROLE,
            stage=REVIEW_STAGE,
            event=pc.EVENT_SETTLEMENT,
            outcome=pc.OUTCOME_FAILED,
            source="fallback",
            case_id=mr.case_id,
            failure_type="all_candidates_failed",
        )
    )
    raise_if_cancelled()
    result = _build_terminal_reviewer_fallback(
        mr=mr,
        panel=panel,
        cfg=cfg,
        reference_context=reference_context,
        role_usage=events,
    )
    raise_if_cancelled()
    return result


# ---------------------------------------------------------------------------
# Reviewer output parsing / validation (strict real path; lenient mock path)
# ---------------------------------------------------------------------------

def _strict_extract_reviewer_json(content: Any) -> tuple[dict | None, str | None]:
    """Extract a JSON object without any truncation repair."""
    if not isinstance(content, str) or not content.strip():
        return None, "empty_content"
    text = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    text = text.strip()
    if not text:
        return None, "empty_content"
    if text.startswith("```"):
        lines = text.split("\n")
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    else:
        fence = re.search(r"```(?:json)?\s*\n?(\{.*?\})\s*\n?```", text, flags=re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        else:
            brace_idx = text.find("{")
            if brace_idx > 0:
                text = text[brace_idx:]
    if not text.startswith("{"):
        return None, "json_parse_error"
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None, "json_parse_error"
    if not isinstance(data, dict):
        return None, "schema_invalid"
    return data, None


_STRICT_AGREEMENTS_BY_K = {
    1: frozenset({"full", "split"}),
    2: frozenset({"full", "split"}),
    3: frozenset({"full", "majority", "split"}),
}
_STRICT_REVIEWER_FIELDS = frozenset(
    {
        "agreement_level",
        "inconsistent_attributes",
        "field_disagreements",
        "reference_conflicts",
        "final_coverage_status",
        "final_analysis",
        "confidence",
        "consistent_agents",
        "divergent_agents",
        "star_rating",
    }
)
_STRICT_ATTR_FIELDS = frozenset({"attribute", "detail", "providers", "origin"})
_STRICT_FIELD_DISAGREEMENT_FIELDS = frozenset({"field", "category", "providers", "values", "detail"})
_STRICT_CONFLICT_FIELDS = frozenset({"attribute", "detail", "providers", "origin"})
_STRICT_FD_CATEGORIES = frozenset({"key", "non_key", "vague"})


def _filter_providers_to_panel(providers: Any, panel_order: tuple[str, ...]) -> list[str]:
    """Lenient (mock/legacy-shape) filter; exact IDs first, unique case-fold aliases only."""
    out: list[str] = []
    if not isinstance(providers, (list, tuple)):
        return out
    for raw in providers:
        canonical = pc.resolve_panel_provider(raw, panel_order)
        if canonical is not None and canonical not in out:
            out.append(canonical)
    return out


def _filter_attributes_to_panel(
    attributes: list[InconsistentAttribute], panel_order: tuple[str, ...]
) -> list[InconsistentAttribute]:
    out: list[InconsistentAttribute] = []
    for attr in attributes:
        copied = attr.model_copy(deep=True)
        if copied.providers:
            copied.providers = _filter_providers_to_panel(copied.providers, panel_order)
        out.append(copied)
    return out


def _filter_field_disagreements_to_panel(
    disagreements: list[FieldDisagreement], panel_order: tuple[str, ...]
) -> list[FieldDisagreement]:
    out: list[FieldDisagreement] = []
    for item in disagreements:
        copied = item.model_copy(deep=True)
        original_providers = list(copied.providers or [])
        values = list(copied.values or [])
        aligned = len(values) == len(original_providers)
        new_providers: list[str] = []
        new_values: list[str] = []
        seen: set[str] = set()
        for idx, raw in enumerate(original_providers):
            canonical = pc.resolve_panel_provider(raw, panel_order)
            if canonical is None or canonical in seen:
                continue
            seen.add(canonical)
            new_providers.append(canonical)
            if aligned:
                new_values.append(values[idx])
        copied.providers = new_providers
        if aligned:
            copied.values = new_values
        out.append(copied)
    return out


def _reconcile_agents_lenient(
    consistent_raw: list[str],
    divergent_raw: list[str],
    panel_order: tuple[str, ...],
    model_results: Mapping[str, dict],
    k: int,
) -> tuple[list[str], list[str]]:
    """Legacy-shape (mock only) agent grouping: filter to actual exact IDs."""
    if k == 1:
        return [panel_order[0]], []

    def _canon(items: Sequence[str]) -> list[str]:
        out: list[str] = []
        for item in items:
            canonical = pc.resolve_panel_provider(item, panel_order)
            if canonical is not None and canonical not in out:
                out.append(canonical)
        return out

    consistent = _canon(consistent_raw)
    divergent = [p for p in _canon(divergent_raw) if p not in consistent]
    if not consistent and not divergent:
        majority = _majority_status(dict(model_results))
        for provider in panel_order:
            judgment = model_results.get(provider) or {}
            normalized = _normalize_coverage_status(judgment.get("coverage_status"))
            if normalized and normalized == majority:
                consistent.append(provider)
            else:
                divergent.append(provider)
    else:
        for provider in panel_order:
            if provider not in consistent and provider not in divergent:
                divergent.append(provider)
    consistent = [p for p in panel_order if p in consistent]
    divergent = [p for p in panel_order if p in divergent and p not in consistent]
    return consistent, divergent


def _strict_provider_list(
    raw: Any,
    panel_order: tuple[str, ...],
    *,
    code: str,
    require_non_empty: bool,
    min_items: int = 0,
) -> tuple[list[str] | None, str | None]:
    """Resolve a model-emitted provider list strictly to exact actual IDs.

    Unknown or ambiguous names, wrong types and duplicates (after exact /
    unique-alias resolution) reject the whole reviewer response.  Exact IDs
    are preserved; a case-fold alias is accepted only when unique.
    """
    if not isinstance(raw, list):
        return None, code
    if require_non_empty and not raw:
        return None, code
    if len(raw) < min_items:
        return None, code
    resolved: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            return None, code
        canonical = pc.resolve_panel_provider(item, panel_order)
        if canonical is None or canonical in resolved:
            return None, code
        resolved.append(canonical)
    return resolved, None


def _strict_validate_inconsistent_attributes(
    raw: Any, panel_order: tuple[str, ...]
) -> tuple[list[InconsistentAttribute] | None, str | None]:
    if not isinstance(raw, list):
        return None, "invalid_inconsistent_attributes"
    out: list[InconsistentAttribute] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None, "invalid_inconsistent_attribute"
        if set(item.keys()) - _STRICT_ATTR_FIELDS:
            return None, "invalid_inconsistent_attribute"
        attribute = item.get("attribute")
        if not isinstance(attribute, str) or not attribute.strip():
            return None, "invalid_inconsistent_attribute"
        detail = item.get("detail", "")
        if not isinstance(detail, str):
            return None, "invalid_inconsistent_attribute"
        origin = item.get("origin", "")
        if not isinstance(origin, str):
            return None, "invalid_inconsistent_attribute"
        if "providers" not in item:
            return None, "invalid_inconsistent_attribute"
        providers, code = _strict_provider_list(
            item.get("providers"), panel_order, code="invalid_inconsistent_attribute", require_non_empty=True
        )
        if code is not None:
            return None, code
        out.append(
            InconsistentAttribute(attribute=attribute, detail=detail, providers=providers, origin=origin)
        )
    return out, None


def _strict_validate_field_disagreements(
    raw: Any, panel_order: tuple[str, ...], *, k: int
) -> tuple[list[FieldDisagreement] | None, str | None]:
    if not isinstance(raw, list):
        return None, "invalid_field_disagreements"
    if k == 1 and raw:
        # The K=1 prompt schema requires field_disagreements == []; entries are
        # not silently dropped/coerced for a single actual judge.
        return None, "invalid_field_disagreements_for_single_judge"
    out: list[FieldDisagreement] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None, "invalid_field_disagreement"
        if set(item.keys()) - _STRICT_FIELD_DISAGREEMENT_FIELDS:
            return None, "invalid_field_disagreement"
        field = item.get("field")
        if not isinstance(field, str) or not field.strip():
            return None, "invalid_field_disagreement"
        category = item.get("category")
        if not isinstance(category, str) or category not in _STRICT_FD_CATEGORIES:
            return None, "invalid_field_disagreement_category"
        raw_providers = item.get("providers")
        raw_values = item.get("values")
        if not isinstance(raw_providers, list) or not isinstance(raw_values, list):
            return None, "invalid_field_disagreement"
        if len(raw_providers) != len(raw_values):
            return None, "misaligned_field_disagreement"
        providers, code = _strict_provider_list(
            raw_providers, panel_order, code="invalid_field_disagreement", require_non_empty=True, min_items=2
        )
        if code is not None:
            return None, code
        values: list[str] = []
        for value in raw_values:
            if not isinstance(value, str):
                return None, "invalid_field_disagreement"
            values.append(value)
        detail = item.get("detail", "")
        if not isinstance(detail, str):
            return None, "invalid_field_disagreement"
        out.append(
            FieldDisagreement(
                field=field,
                category=category,
                providers=providers,
                values=values,
                detail=detail,
            )
        )
    return out, None


def _strict_validate_reference_conflicts(
    raw: Any, panel_order: tuple[str, ...]
) -> tuple[list[ReferenceConflict] | None, str | None]:
    if not isinstance(raw, list):
        return None, "invalid_reference_conflicts"
    out: list[ReferenceConflict] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None, "invalid_reference_conflict"
        if set(item.keys()) - _STRICT_CONFLICT_FIELDS:
            return None, "invalid_reference_conflict"
        attribute = item.get("attribute")
        detail = item.get("detail")
        if not isinstance(attribute, str) or not attribute.strip():
            return None, "invalid_reference_conflict"
        if not isinstance(detail, str) or not detail.strip():
            return None, "invalid_reference_conflict"
        origin = item.get("origin", "")
        if not isinstance(origin, str):
            return None, "invalid_reference_conflict"
        raw_providers = item.get("providers")
        if not isinstance(raw_providers, list) or not raw_providers:
            return None, "invalid_reference_conflict"
        providers: list[str] = []
        for provider in raw_providers:
            if not isinstance(provider, str) or not provider.strip():
                return None, "invalid_reference_conflict"
            if provider.strip() in providers:
                return None, "invalid_reference_conflict"
            # Provider names are validated against surviving real judges by
            # the deterministic ADR-015 gate; schema/types are strict here.
            providers.append(provider.strip())
        out.append(
            ReferenceConflict(attribute=attribute, detail=detail, providers=providers, origin=origin)
        )
    return out, None


def _strict_validate_agents(
    consistent_raw: Any,
    divergent_raw: Any,
    panel_order: tuple[str, ...],
    *,
    k: int,
) -> tuple[tuple[list[str], list[str]] | None, str | None]:
    for raw in (consistent_raw, divergent_raw):
        if not isinstance(raw, list) or not all(isinstance(item, str) and item.strip() for item in raw):
            return None, "invalid_agent_lists"
    consistent, code = _strict_provider_list(
        consistent_raw, panel_order, code="invalid_agent_lists", require_non_empty=False
    )
    if code is not None:
        return None, code
    divergent, code = _strict_provider_list(
        divergent_raw, panel_order, code="invalid_agent_lists", require_non_empty=False
    )
    if code is not None:
        return None, code
    overlap = set(consistent) & set(divergent)
    if overlap:
        return None, "invalid_agent_lists"
    if not consistent and not divergent:
        # Both empty is the explicitly supported deterministic majority fallback.
        return None, "empty_agents_marker"
    if k == 1:
        if divergent:
            return None, "invalid_agent_lists"
        if consistent != [panel_order[0]]:
            return None, "invalid_agent_lists"
        return ([panel_order[0]], []), None
    listed = set(consistent) | set(divergent)
    if listed != set(panel_order):
        # Explicit lists must be an exact complete partition of the actual panel.
        return None, "invalid_agent_lists"
    return ([p for p in panel_order if p in consistent], [p for p in panel_order if p in divergent]), None


def _deterministic_agents(
    panel_order: tuple[str, ...], model_results: Mapping[str, dict]
) -> tuple[list[str], list[str]]:
    majority = _majority_status(dict(model_results))
    consistent: list[str] = []
    divergent: list[str] = []
    for provider in panel_order:
        judgment = model_results.get(provider) or {}
        normalized = _normalize_coverage_status(judgment.get("coverage_status"))
        if normalized and normalized == majority:
            consistent.append(provider)
        else:
            divergent.append(provider)
    return consistent, divergent


def _validate_strict_reviewer_data(
    data: Mapping[str, Any],
    *,
    k: int,
    panel_order: tuple[str, ...],
    model_results: Mapping[str, dict],
) -> tuple[dict[str, Any] | None, str | None]:
    """Full strict schema validation for real reviewer output (no silent drops/coercion).

    Deliberately accepted compatible forms:
      * canonical agreement tokens case-insensitively / outer-whitespace trimmed,
        restricted by the actual prompt schema: K=1/K=2 ``full|split`` only,
        K=3 ``full|majority|split``;
      * JSON numbers (int/float, not bool/str) for confidence in [0,1];
      * omitted optional collections default to empty; explicit null/wrong
        types are rejected;
      * a unique case-insensitive alias of an actual frozen provider ID is
        canonicalised to that exact ID (exact IDs always win; ambiguity rejects);
      * optional valid self-reported ``final_coverage_status`` / ``star_rating``
        are type/enum-validated but never used for scoring (backend computes
        status/star from actual votes + caps).
    Everything else malformed/unknown/dropped/misaligned rejects the whole
    response as invalid_output.
    """
    if not isinstance(data, Mapping):
        return None, "schema_invalid"
    if any(not isinstance(key, str) for key in data.keys()):
        return None, "unexpected_field"
    if set(data.keys()) - _STRICT_REVIEWER_FIELDS:
        return None, "unexpected_field"

    raw_agreement = data.get("agreement_level")
    if not isinstance(raw_agreement, str) or not raw_agreement.strip():
        return None, "invalid_agreement_level"
    agreement = raw_agreement.strip().lower()
    allowed_agreements = _STRICT_AGREEMENTS_BY_K.get(k, frozenset({"full", "majority", "split"}))
    if agreement not in allowed_agreements:
        return None, "invalid_agreement_level"

    if "final_analysis" not in data:
        return None, "missing_final_analysis"
    raw_analysis = data.get("final_analysis")
    if not isinstance(raw_analysis, str):
        return None, "invalid_final_analysis"
    if not raw_analysis.strip():
        return None, "missing_final_analysis"
    if raw_analysis.strip() == REVIEW_FAILURE_ANALYSIS:
        return None, "placeholder_final_analysis"

    if "confidence" not in data:
        return None, "missing_confidence"
    conf_raw = data.get("confidence")
    if isinstance(conf_raw, bool) or not isinstance(conf_raw, (int, float)):
        return None, "invalid_confidence"
    confidence = float(conf_raw)
    if not math.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        return None, "invalid_confidence"

    if "final_coverage_status" in data:
        raw_status = data.get("final_coverage_status")
        if not isinstance(raw_status, str) or not _normalize_coverage_status(raw_status):
            return None, "invalid_final_coverage_status"
    if "star_rating" in data:
        raw_star = data.get("star_rating")
        if isinstance(raw_star, bool) or not isinstance(raw_star, int) or not (1 <= raw_star <= 5):
            return None, "invalid_star_rating"

    raw_attrs = data.get("inconsistent_attributes", [])
    raw_fd = data.get("field_disagreements", [])
    raw_conflicts = data.get("reference_conflicts", [])
    raw_consistent = data.get("consistent_agents", [])
    raw_divergent = data.get("divergent_agents", [])
    if "inconsistent_attributes" in data and raw_attrs is None:
        return None, "invalid_inconsistent_attributes"
    if "field_disagreements" in data and raw_fd is None:
        return None, "invalid_field_disagreements"
    if "reference_conflicts" in data and raw_conflicts is None:
        return None, "invalid_reference_conflicts"
    if "consistent_agents" in data and raw_consistent is None:
        return None, "invalid_agent_lists"
    if "divergent_agents" in data and raw_divergent is None:
        return None, "invalid_agent_lists"

    inconsistent, code = _strict_validate_inconsistent_attributes(raw_attrs, panel_order)
    if code is not None:
        return None, code
    field_disagreements, code = _strict_validate_field_disagreements(raw_fd, panel_order, k=k)
    if code is not None:
        return None, code
    conflicts, code = _strict_validate_reference_conflicts(raw_conflicts, panel_order)
    if code is not None:
        return None, code
    agents, code = _strict_validate_agents(raw_consistent, raw_divergent, panel_order, k=k)
    if code == "empty_agents_marker":
        consistent, divergent = _deterministic_agents(panel_order, model_results)
    elif code is not None:
        return None, code
    else:
        consistent, divergent = agents

    star = _map_star_rating(agreement, field_disagreements)
    if agreement in ("full", "majority") and star >= 2:
        final_status = _majority_status(dict(model_results))
    else:
        final_status = "待确认"
    return {
        "agreement_level": agreement,
        "star_rating": star,
        "inconsistent_attributes": inconsistent,
        "reference_conflicts": conflicts,
        "field_disagreements": field_disagreements,
        "final_coverage_status": final_status,
        "final_analysis": raw_analysis,
        "confidence": confidence,
        "consistent_agents": consistent,
        "divergent_agents": divergent,
    }, None


def _validate_lenient_mock_data(
    data: Mapping[str, Any],
    *,
    k: int,
    panel_order: tuple[str, ...],
    model_results: Mapping[str, dict],
) -> tuple[dict[str, Any] | None, str | None]:
    """Legacy defensive coercion for synthetic mock presets only (not real scoring)."""
    if not isinstance(data, Mapping):
        return None, "schema_invalid"
    raw_agreement = data.get("agreement_level")
    agreement = str(raw_agreement if raw_agreement not in (None, "") else "split").strip().lower()
    raw_analysis = data.get("final_analysis", "")
    if raw_analysis is None:
        raw_analysis = ""
    if not isinstance(raw_analysis, str):
        return None, "invalid_final_analysis"
    try:
        confidence = float(data.get("confidence", 0.5))
    except (TypeError, ValueError):
        return None, "invalid_confidence"
    if not math.isfinite(confidence):
        return None, "invalid_confidence"
    inc_raw = data.get("inconsistent_attributes", [])
    fd_raw = data.get("field_disagreements", [])
    rc_raw = data.get("reference_conflicts", [])
    cons_raw = data.get("consistent_agents", [])
    div_raw = data.get("divergent_agents", [])
    inc_raw = inc_raw if isinstance(inc_raw, list) else []
    fd_raw = fd_raw if isinstance(fd_raw, list) else []
    cons_raw = [x for x in cons_raw if isinstance(x, str)] if isinstance(cons_raw, list) else []
    div_raw = [x for x in div_raw if isinstance(x, str)] if isinstance(div_raw, list) else []
    inconsistent = _parse_inconsistent_attributes(inc_raw)
    field_disagreements = _parse_field_disagreements(fd_raw)
    if k == 1:
        field_disagreements = []
    inconsistent = _filter_attributes_to_panel(inconsistent, panel_order)
    field_disagreements = _filter_field_disagreements_to_panel(field_disagreements, panel_order)
    # Synthetic mock replies are never authoritative reference evidence:
    # they can never force the deterministic ADR-015 conflict gate.
    conflicts: list = []
    star = _map_star_rating(agreement, field_disagreements)
    if agreement in ("full", "majority") and star >= 2:
        final_status = _majority_status(dict(model_results))
    else:
        final_status = "待确认"
    consistent, divergent = _reconcile_agents_lenient(
        cons_raw, div_raw, panel_order, model_results, k
    )
    return {
        "agreement_level": agreement,
        "star_rating": star,
        "inconsistent_attributes": inconsistent,
        "reference_conflicts": conflicts,
        "field_disagreements": field_disagreements,
        "final_coverage_status": final_status,
        "final_analysis": raw_analysis,
        "confidence": confidence,
        "consistent_agents": consistent,
        "divergent_agents": divergent,
    }, None


def _normalize_reviewer_data(
    data: Mapping[str, Any],
    *,
    k: int,
    panel_order: tuple[str, ...],
    model_results: Mapping[str, dict],
    lenient: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    """Dispatch strict real validation vs lenient synthetic-mock coercion."""
    if lenient:
        return _validate_lenient_mock_data(
            data, k=k, panel_order=panel_order, model_results=model_results
        )
    return _validate_strict_reviewer_data(
        data, k=k, panel_order=panel_order, model_results=model_results
    )


def _build_raw_consensus(fields: dict[str, Any], *, case_id: str, model_results: Mapping[str, dict]) -> ConsensusResult:
    return ConsensusResult(
        case_id=case_id,
        model_results=copy.deepcopy(dict(model_results)),
        agreement_level=fields["agreement_level"],
        star_rating=fields["star_rating"],
        inconsistent_attributes=fields["inconsistent_attributes"],
        reference_conflicts=fields["reference_conflicts"],
        field_disagreements=fields["field_disagreements"],
        final_coverage_status=fields["final_coverage_status"],
        final_analysis=fields["final_analysis"],
        confidence=fields["confidence"],
        consistent_agents=fields["consistent_agents"],
        divergent_agents=fields["divergent_agents"],
    )


def _apply_reviewer_provider_aliases(
    data: Any,
    panel_order: tuple[str, ...],
    aliases: Mapping[str, str] | None,
) -> Any:
    """Map actual-model-name aliases to canonical panel instance ids.

    Only provider-list fields (``providers`` / ``consistent_agents`` /
    ``divergent_agents``) are rewritten; prose values and judgment values are
    untouched.  Exact instance ids always win; alias mapping is only applied
    when the alias is unique for this panel.
    """
    if not isinstance(aliases, Mapping) or not aliases or not isinstance(data, Mapping):
        return data
    exact_panel = set(panel_order)
    exact_alias: dict[str, str] = {}
    folded: dict[str, set[str]] = {}
    for alias, canonical in aliases.items():
        if not isinstance(alias, str) or not isinstance(canonical, str):
            continue
        cleaned = alias.strip()
        if not cleaned or canonical not in exact_panel:
            continue
        exact_alias[cleaned] = canonical
        folded.setdefault(cleaned.casefold(), set()).add(canonical)

    def _map_one(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if text in exact_panel:
            return text
        if text in exact_alias:
            return exact_alias[text]
        matches = folded.get(text.casefold())
        if matches is not None and len(matches) == 1:
            return next(iter(matches))
        return value

    _PROVIDER_LIST_KEYS = ("providers", "consistent_agents", "divergent_agents")

    def _walk(obj: Any) -> Any:
        if isinstance(obj, Mapping):
            out: dict[Any, Any] = {}
            for key, value in obj.items():
                if key in _PROVIDER_LIST_KEYS and isinstance(value, list):
                    out[key] = [_map_one(item) for item in value]
                else:
                    out[key] = _walk(value)
            return out
        if isinstance(obj, list):
            return [_walk(item) for item in obj]
        return obj

    return _walk(data)


def _parse_and_validate_reviewer_output(
    content: Any,
    *,
    finish_reason: Any,
    k: int,
    panel_order: tuple[str, ...],
    model_results: Mapping[str, dict],
    case_id: str,
    provider_aliases: Mapping[str, str] | None = None,
) -> tuple[ConsensusResult | None, str | None]:
    if isinstance(finish_reason, str) and finish_reason.strip().lower() in _TRUNCATED_FINISH_REASONS:
        return None, "truncated_output"
    data, code = _strict_extract_reviewer_json(content)
    if data is None:
        return None, code
    data = _apply_reviewer_provider_aliases(data, panel_order, provider_aliases)
    fields, code = _normalize_reviewer_data(
        data, k=k, panel_order=panel_order, model_results=model_results, lenient=False
    )
    if fields is None:
        return None, code
    return _build_raw_consensus(fields, case_id=case_id, model_results=model_results), None


def _normalize_mock_reviewer_reply(
    content: Any,
    *,
    model_results: Mapping[str, dict],
    panel_order: tuple[str, ...],
    k: int,
) -> ConsensusResult | None:
    if not isinstance(content, str) or not content.strip():
        return None
    try:
        from app.v4.comparison.semantic_judge import _extract_json

        data = json.loads(_extract_json(content))
    except Exception:  # noqa: BLE001 — unparseable synthetic reply
        return None
    if not isinstance(data, dict):
        return None
    fields, _code = _normalize_reviewer_data(
        data, k=k, panel_order=panel_order, model_results=model_results, lenient=True
    )
    if fields is None:
        return None
    return _build_raw_consensus(fields, case_id=str(data.get("case_id", "") or ""), model_results=model_results)


# ---------------------------------------------------------------------------
# Cache read validation + finalization (caps + ADR-015 gate)
# ---------------------------------------------------------------------------

def _attribution_from_provenance(
    provenance: Any,
    *,
    instance_id: str,
    configured_model: str,
) -> pc.ModelAttribution | None:
    """Re-validate cached attribution provenance (never trust stored metadata blindly)."""
    if not isinstance(provenance, Mapping):
        return None
    if provenance.get("instance_id") != instance_id:
        return None
    if provenance.get("configured_model") != configured_model:
        return None
    raw_returned = provenance.get("returned_model")
    if raw_returned is None:
        returned = None
    else:
        if not isinstance(raw_returned, str):
            return None
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_returned):
            return None
        returned = raw_returned.strip()
        if not returned or len(returned) > 256:
            return None
    source = provenance.get("model_source")
    attributed = provenance.get("attributed_model")
    if source == "returned":
        # A real provider may legitimately declare any valid model string
        # (even the literal "mock"); synthetic replies are never cached.
        if returned is None or attributed != returned:
            return None
    elif source == "unknown":
        # Missing/invalid/conflicting provider declaration: actual is unknown.
        # v1 configured-fallback provenance is never accepted in v2.
        if returned is not None or attributed is not None:
            return None
    else:
        # configured / synthetic / any unknown enum is not valid real provenance.
        return None
    synthetic = provenance.get("synthetic_mock", False)
    if synthetic is not False:
        return None
    usage_raw = provenance.get("usage", {})
    if not isinstance(usage_raw, Mapping):
        return None
    try:
        usage = json.loads(json.dumps(dict(usage_raw), ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError):
        return None
    if not isinstance(usage, dict):
        return None
    return pc.ModelAttribution(
        instance_id=instance_id,
        configured_model=configured_model,
        returned_model=returned,
        model_source=source,
        attributed_model=attributed,
        synthetic_mock=False,
        usage=usage,
    )


def _read_review_cache(
    cache,
    key: str,
    *,
    instance_id: str,
    configured_model: str,
    thinking: bool,
    adopted_order: tuple[str, ...],
    k: int,
    model_results: Mapping[str, dict],
    case_id: str,
) -> tuple[ConsensusResult, pc.ModelAttribution] | None:
    """Validate a new-namespace cache entry; any damage/mismatch -> miss."""
    try:
        cached = cache.get(key)
    except Exception:  # noqa: BLE001 — cache read failure must never break review
        return None
    if not isinstance(cached, Mapping):
        return None
    try:
        if cached.get("schema") != REVIEW_CACHE_SCHEMA:
            return None
        if cached.get("namespace") != REVIEW_CACHE_NAMESPACE:
            return None
        if cached.get("case_id") != case_id:
            return None
        identity = cached.get("identity")
        if not isinstance(identity, Mapping):
            return None
        if identity.get("instance_id") != instance_id:
            return None
        if identity.get("configured_model") != configured_model:
            return None
        stored_thinking = identity.get("thinking")
        if not isinstance(stored_thinking, bool) or stored_thinking is not thinking:
            return None
        stored_adopted = identity.get("adopted_order")
        if not isinstance(stored_adopted, list) or tuple(stored_adopted) != tuple(adopted_order):
            return None
        attribution = _attribution_from_provenance(
            cached.get("provenance"), instance_id=instance_id, configured_model=configured_model
        )
        if attribution is None:
            return None
        stored_result = cached.get("result")
        if not isinstance(stored_result, Mapping):
            return None
        # Treat cached raw fields as untrusted input: re-run strict validation
        # and panel reconciliation against the CURRENT panel/K/votes, then caps
        # and gate are recomputed by the caller.  Stale/cross-K metadata cannot
        # improve this run's actual K, star, agreement or status.
        data = {
            "agreement_level": stored_result.get("agreement_level"),
            "inconsistent_attributes": stored_result.get("inconsistent_attributes", []),
            "reference_conflicts": stored_result.get("reference_conflicts", []),
            "field_disagreements": stored_result.get("field_disagreements", []),
            "final_analysis": stored_result.get("final_analysis"),
            "confidence": stored_result.get("confidence"),
            "consistent_agents": stored_result.get("consistent_agents", []),
            "divergent_agents": stored_result.get("divergent_agents", []),
        }
        fields, _code = _normalize_reviewer_data(
            data, k=k, panel_order=adopted_order, model_results=model_results, lenient=False
        )
        if fields is None:
            return None
        raw = _build_raw_consensus(fields, case_id=case_id, model_results=model_results)
        return raw, attribution
    except Exception:  # noqa: BLE001 — malformed cache entry is a miss, never a crash
        return None


def _finalize_reviewer_success(
    *,
    raw: ConsensusResult,
    mr: MultiJudgeResult,
    panel: pc.CasePanel,
    cfg: DegradationConfig,
    reference_context: dict | None,
    attribution: pc.ModelAttribution,
    source: str,
    role_usage: list[dict],
) -> ConsensusResult:
    k = panel.k
    caps = pc.resolve_panel_caps(k, cfg)
    capped = pc.apply_panel_caps(
        star_rating=raw.star_rating,
        agreement_level=raw.agreement_level,
        final_coverage_status=raw.final_coverage_status,
        confidence=raw.confidence,
        caps=caps,
    )
    synthetic = source == "mock" or attribution.synthetic_mock
    result = ConsensusResult(
        case_id=mr.case_id,
        model_results=_adopted_judgments(mr, panel),
        agreement_level=capped.agreement_level,
        star_rating=capped.star_rating,
        inconsistent_attributes=[copy.deepcopy(a) for a in raw.inconsistent_attributes],
        reference_conflicts=[copy.deepcopy(c) for c in raw.reference_conflicts],
        field_disagreements=[copy.deepcopy(f) for f in raw.field_disagreements],
        final_coverage_status=capped.final_coverage_status,
        final_analysis=raw.final_analysis,
        confidence=capped.confidence,
        consistent_agents=list(raw.consistent_agents),
        divergent_agents=list(raw.divergent_agents),
        adopted_order=list(panel.adopted_order),
        adopted_count=k,
        judge_failures=[copy.deepcopy(dict(f)) for f in panel.failures],
        role_usage=[copy.deepcopy(ev) for ev in role_usage],
    )
    if synthetic:
        result.review_source = "mock"
        result.reviewer_mock = True
        result.reviewer_model = "mock"
        result.reviewer_model_source = "synthetic"
        result.reviewer_instance_id = None
        result.reviewer_configured_model = None
        result.reviewer_returned_model = None
    else:
        result.review_source = source
        result.reviewer_mock = False
        result.reviewer_instance_id = attribution.instance_id
        result.reviewer_configured_model = attribution.configured_model
        result.reviewer_returned_model = attribution.returned_model
        result.reviewer_model = attribution.attributed_model
        result.reviewer_model_source = attribution.model_source
    # ADR-015 deterministic gate runs on fresh, cache hit, mock and role fallback.
    return apply_reference_conflict_gate(result, reference_context)


def _build_conservative_no_judge_result(
    *,
    mr: MultiJudgeResult,
    panel: pc.CasePanel,
    cfg: DegradationConfig,
    reference_context: dict | None,
) -> ConsensusResult:
    caps = pc.resolve_panel_caps(0, cfg)
    capped = pc.apply_panel_caps(
        star_rating=1,
        agreement_level="split",
        final_coverage_status="待确认",
        confidence=0.0,
        caps=caps,
    )
    events = [
        pc.build_role_usage_event(
            role=REVIEW_ROLE,
            stage=REVIEW_STAGE,
            event=pc.EVENT_SETTLEMENT,
            outcome=pc.OUTCOME_SKIPPED,
            source="conservative",
            case_id=mr.case_id,
        )
    ]
    result = ConsensusResult(
        case_id=mr.case_id,
        model_results={},
        agreement_level=capped.agreement_level,
        star_rating=capped.star_rating,
        inconsistent_attributes=[],
        reference_conflicts=[],
        field_disagreements=[],
        final_coverage_status=capped.final_coverage_status,
        final_analysis=CONSERVATIVE_NO_JUDGE_ANALYSIS,
        confidence=capped.confidence,
        consistent_agents=[],
        divergent_agents=[],
        review_source="conservative",
        reviewer_instance_id=None,
        reviewer_configured_model=None,
        reviewer_returned_model=None,
        reviewer_model=None,
        reviewer_model_source=None,
        reviewer_mock=False,
        adopted_order=[],
        adopted_count=0,
        judge_failures=[copy.deepcopy(dict(f)) for f in panel.failures],
        role_usage=events,
    )
    return apply_reference_conflict_gate(result, reference_context)


def _build_terminal_reviewer_fallback(
    *,
    mr: MultiJudgeResult,
    panel: pc.CasePanel,
    cfg: DegradationConfig,
    reference_context: dict | None,
    role_usage: list[dict],
) -> ConsensusResult:
    k = panel.k
    caps = pc.resolve_panel_caps(k, cfg)
    capped = pc.apply_panel_caps(
        star_rating=1,
        agreement_level="split",
        final_coverage_status="待确认",
        confidence=0.0,
        caps=caps,
    )
    result = ConsensusResult(
        case_id=mr.case_id,
        model_results=_adopted_judgments(mr, panel),
        agreement_level=capped.agreement_level,
        star_rating=capped.star_rating,
        inconsistent_attributes=[],
        reference_conflicts=[],
        field_disagreements=[],
        final_coverage_status=capped.final_coverage_status,
        final_analysis=REVIEW_FAILURE_ANALYSIS,
        confidence=capped.confidence,
        consistent_agents=[],
        divergent_agents=[],
        review_source="fallback",
        reviewer_instance_id=None,
        reviewer_configured_model=None,
        reviewer_returned_model=None,
        reviewer_model=None,
        reviewer_model_source=None,
        reviewer_mock=False,
        adopted_order=list(panel.adopted_order),
        adopted_count=k,
        judge_failures=[copy.deepcopy(dict(f)) for f in panel.failures],
        role_usage=[copy.deepcopy(ev) for ev in role_usage],
    )
    return apply_reference_conflict_gate(result, reference_context)

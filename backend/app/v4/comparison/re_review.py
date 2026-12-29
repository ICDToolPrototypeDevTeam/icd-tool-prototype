# -*- coding: utf-8 -*-
"""One-star re-review: Step 7.5 of the V4 pipeline.

Reviews the cases that the consensus step (Step 8) flagged with low
confidence (``star_rating in {1, 2}`` in the 5-star system, ADR-004;
previously ``star_rating == 1`` in the 3-star system) by re-querying each
of the three judging providers with a peer-aware prompt: each provider
sees its own previous judgment labeled as "Judgment A" and the other two
as "Judgment B" / "Judgment C", then reconsiders the case and outputs a
fresh structured JSON.

The re-reviewed judgments replace the originals in the
``MultiJudgeResult.judgments`` dict; the original judgments are preserved
under ``re_review_results.json`` (one entry per re-reviewed case) for
auditability. The updated ``MultiJudgeOutput`` is also written back to
``multi_judge_results.json`` so downstream steps (report generation) see
the post-review state.

F3-04 W3b adds the authoritative path used when a frozen
``TaskModelSnapshot`` is supplied (``snapshot is not None``):

* the re-review targets are exactly the actual adopted live judges resolved
  through :mod:`app.v4.comparison.panel_contract` (never the candidate list,
  ``providers`` argument, error placeholders or late/unadopted outputs);
* every actual judge re-reviews itself through its own frozen binding
  (``snapshot.resolve_client(instance_id)`` → ``get_llm(instance_id,
  binding=...)``) with a dynamic prompt that projects only the real adopted
  panel (K=1 self-check, K=2 one peer, K=3 two peers);
* K=0 never calls any model and never reads/writes the re-review cache or
  invents judges; failures keep the frozen original judgment in place and
  never add votes or error placeholders;
* real model attribution and per-judge role-usage events follow the W3a
  ``panel_contract`` schema and are returned in the artifact and in
  ``multi_out.metadata["re_review"]`` for the ledger writer;
* a new explicit cache namespace binds instance id, frozen configured model,
  frozen thinking flag, full rendered system+user prompt, params and version;
  only substantively valid real successes are cached.

``snapshot=None`` keeps the legacy implementation (old providers argument,
old prompt bytes, old cache seed and old failure behavior) untouched.
"""

from __future__ import annotations

import concurrent.futures
import copy
import json
import math
import re
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests

from app.v4.comparison.semantic_judge import (
    _append_bit_assembly_derivation,
    _append_bit_range_derivation,
    _append_sdi_layout_note,
    _append_side_views,
    _extract_json,
    _http_error_type,
)
from app.v4.comparison.ssm_knowledge import append_ssm_knowledge
from app.v4.reference_integration.prompt_section import (
    reference_context_for_case,
    render_reference_prompt_section,
)
from app.v4.matching.glossary_index import append_glossary_section
from app.v4.config import JUDGE_PROVIDERS
from app.v4.concurrency import DynamicConcurrency, run_parallel_ordered
from app.v4.degradation.budget import CaseBudget
from app.v4.degradation.config import DegradationConfig
from app.v4.degradation.concurrency import (
    _get_drain_executor,
    _submit_with_gate,
)
from app.v4.degradation.fallback import classify_exception, make_error_judgment
from app.job_manager import Job, raise_if_cancelled, report_progress
from app.v4.comparison import panel_contract as pc
from app.v4.llm import get_llm, use_mock_llm
from app.v4.llm.deadline import Deadline
from app.v4.llm.streaming import (
    StreamAborted,
    StreamHTTPError,
    StreamInterrupted,
)
from app.v4.llm_cache import KIND_RE_REVIEW, compute_key, resolve_model
from app.v4.models import (
    ConsensusOutput,
    MultiJudgeOutput,
    MultiJudgeResult,
    ReverseCase,
)
from app.v4.prompts import load_prompt

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.model_snapshot import TaskModelSnapshot

# 调用参数指纹：既用于实际调用，也编入缓存 key（llm_cache.compute_key）。
RE_REVIEW_PARAMS = {"temperature": 0.1, "max_tokens": 8192}

# ---------------------------------------------------------------------------
# F3-04 W3b authoritative re-review constants
# ---------------------------------------------------------------------------
#: Cache namespace / prompt-structure version for the new actual-adopter path.
#: Never shared with the legacy re_review seed (which has no namespace and no
#: frozen thinking identity).  ``v2`` follows the corrected truthful
#: attribution contract: a real response whose provider-returned model is
#: absent/conflicting is ``unknown`` (never ``configured``); only an actually
#: returned model is attributed as the actual model.
RE_REVIEW_CACHE_NAMESPACE = "f3-04.re-review.dynamic-panel.v2"
#: Self-describing envelope schema stored in the new-namespace cache payload.
RE_REVIEW_CACHE_SCHEMA = "f3-04.re-review.judge-result.v2"
#: Role / stage names used in role_usage events (same schema as W3a reviewer).
RE_REVIEW_ROLE = "re_review"
RE_REVIEW_STAGE = "re_review"
#: ``MultiJudgeOutput.metadata`` key under which additive W3b audit data is exposed.
RE_REVIEW_METADATA_KEY = "re_review"

#: Finish reasons that mean the output was cut off and is not a valid judgment.
_TRUNCATED_FINISH_REASONS = frozenset(
    {"length", "max_tokens", "max_output_tokens", "max_output"}
)


# ============================================================
# 1. Identify low-confidence cases (5-star system, ADR-004)
# ============================================================


def _resolve_low_confidence_case_ids(
    consensus_out: ConsensusOutput | None,
    output_dir: Path,
) -> set[str]:
    """Return the set of case_id values whose star_rating is 1 or 2.

    5 星体系（ADR-004）：触发条件从 1★ 扩展到 ≤2★。peer-aware 复查给
    1★（三方分歧/仅单源/全部失效）一个升到 2★ 的机会，给 2★（多数共识·关键异议）
    一个升到 3★ 的机会。

    Uses ``consensus_out`` when provided; otherwise reads
    ``output_dir / "consensus_results.json"`` if it exists. Returns an
    empty set when neither source yields any low-confidence cases.
    """
    if consensus_out is not None:
        return {r.case_id for r in consensus_out.results if r.star_rating in (1, 2)}

    consensus_path = output_dir / "consensus_results.json"
    if not consensus_path.exists():
        return set()

    try:
        data = json.loads(consensus_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()

    return {
        r["case_id"]
        for r in data.get("results", [])
        if isinstance(r, dict) and r.get("star_rating") in (1, 2)
    }


# ============================================================
# 2. Build the per-provider user prompt
# ============================================================


def _build_re_review_case_facts(case: ReverseCase) -> list[str]:
    """Case facts shared verbatim by the legacy and authoritative prompts.

    Structure: HLR (system intent) → ICD Block (benchmark evidence), ending
    with one empty separator line exactly as the historical builder did.
    """
    parts: list[str] = []
    hlr = case.hlr_requirement

    # ── HLR (implementation to check) ──
    parts.append("## 软件高层需求 (SWHLR)")
    parts.append(f"- ID: {hlr.get('hlr_id', 'N/A')}")
    parts.append(f"- 内容: {hlr.get('content', 'N/A')}")
    if hlr.get("rationale"):
        parts.append(f"- 基本原理: {hlr.get('rationale', '')}")
    _append_bit_assembly_derivation(
        parts, hlr.get('content', ''), case.matched_profiles
    )
    _append_bit_range_derivation(parts, hlr.get('content', ''))
    append_ssm_knowledge(
        parts, hlr.get('content', ''), case.matched_profiles
    )
    append_glossary_section(parts, case.glossary_hits)
    parts.append("")

    # ── ICD Block (benchmark) ──
    if case.matched_profiles:
        parts.append("## EoICD 信号块（基准定义）")
        for i, blk in enumerate(case.matched_profiles, 1):
            parts.append(f"### EoICD Block {i}: {blk.get('signal_family', 'N/A')}")
            merged = blk.get("merged_attributes", {}) or {}
            label = blk.get("label") or merged.get("Label", "N/A")
            direction = (
                blk.get("direction")
                or merged.get("方向", merged.get("Direction", "N/A"))
            )
            parts.append(f"- Label号: {label}")
            parts.append(f"- 方向: {direction}")
            sources = blk.get("sources") or []
            if sources:
                parts.append(f"- 数据来源表: {', '.join(sources)}")
            words = blk.get("words") or []
            if words:
                parts.append(f"- 所属 A429 word: {', '.join(words)}")
            parts.append(f"- 数据类型: {merged.get('DataFormatType', 'N/A')}")
            parts.append(
                f"- Bit 偏移/宽度: {merged.get('BitOffsetWithinDS', 'N/A')}"
                f"/{merged.get('ParameterSize', 'N/A')}"
            )
            parts.append(
                f"- 取值范围: {merged.get('FullScaleRngMin', 'N/A')}"
                f"~{merged.get('FullScaleRngMax', 'N/A')}"
            )
            parts.append(f"- 单位: {merged.get('Units', 'N/A')}")

            # 分侧原始定义：初判 prompt 已给出，复查必须同样可见，否则
            # 复查模型会把合并值误当成单侧定义而翻转结论。
            _append_side_views(parts, blk.get("side_views") or [])

            # 状态/编码与子信号明细：初判时裁判能看到 OneState/ZeroState，
            # 复查 prompt 原先只列 Label/方向/类型/位/范围/单位，导致复查
            # 模型在缺少状态定义的情况下重判（如把 有效/无效 判成不一致）。
            sub_signals = blk.get("sub_signals", []) or []
            if sub_signals:
                parts.append(
                    "- 上述数据类型/位偏移/宽度/取值范围/单位为信号级公共属性"
                    "（Block 内合并参考值），针对某个子信号的声明以子信号明细为准。"
                )
                parts.append("- 字内子信号明细:")
                for ss in sub_signals:
                    details = []
                    if ss.get("coded_set"):
                        details.append(f"CodedSet={ss['coded_set']}")
                    if (
                        ss.get("one_state") is not None
                        or ss.get("zero_state") is not None
                    ):
                        details.append(
                            f"OneState={ss.get('one_state', '—')} / "
                            f"ZeroState={ss.get('zero_state', '—')}"
                        )
                    detail_suffix = f"（{'；'.join(details)}）" if details else ""
                    parts.append(
                        f"  - {ss.get('dp_name', '?')}: "
                        f"bit{ss.get('bit_offset', '?')}, "
                        f"{ss.get('size', '?')}bit, "
                        f"{ss.get('dtype', '?')}{detail_suffix}"
                    )
            for attr in ("OneState", "ZeroState", "CodedSet", "SDIExpected"):
                if attr in merged:
                    parts.append(f"- {attr}: {merged.get(attr)}")

            # 同 word 协议字段（初判 prompt 已给出，复查也必须看到，否则
            # 复查模型会因缺少 SDI/LABEL 位布局而把 SDI 位判成缺失）。
            proto_fields = blk.get("word_protocol_fields", []) or []
            if proto_fields:
                parts.append("- 同 word 协议字段（EoICD 位偏移锚点，仅作比对上下文）:")
                for pf in proto_fields:
                    name = pf.get("name", "?")
                    attrs = pf.get("attrs", {}) or {}
                    parts.append(
                        f"  - {name}: "
                        + ", ".join(f"{k} = {v}" for k, v in attrs.items())
                    )
            _append_sdi_layout_note(parts, merged, proto_fields)
            parts.append("")
    else:
        parts.append("## EoICD 信号块")
        parts.append("（无匹配信号）")
        parts.append("")

    return parts


def _append_reference_section_to_prompt(prompt: str, case: ReverseCase) -> str:
    """Append the full reference section (for_consensus=False) when present."""
    section = render_reference_prompt_section(reference_context_for_case(case))
    if section:
        return prompt + "\n\n" + section
    return prompt


def _build_re_review_user_prompt(
    case: ReverseCase,
    my_judgment: dict,
    other_judgments: list[dict],
    *,
    self_name: str | None = None,
    other_names: Sequence[str] | None = None,
) -> str:
    """Serialize a ReverseCase with its (actual) peer judgments.

    With ``self_name``/``other_names`` omitted the historical three-peer
    template is reproduced byte-for-byte (``snapshot=None`` legacy path).

    The authoritative path passes the frozen actual adopted identities:
    ``self_name`` is the re-reviewing judge, ``other_names`` are exactly the
    other actually adopted judges in adopted order (empty for K=1, one for
    K=2, two for K=3).  Only those judgments are serialized; the wording
    never claims peers that do not exist.
    """
    if self_name is None and other_names is None:
        return _build_legacy_re_review_user_prompt(case, my_judgment, other_judgments)

    if not isinstance(self_name, str) or not self_name.strip():
        raise pc.PanelContractError("self_name must be a non-empty instance id")
    if isinstance(other_names, (str, bytes)) or not isinstance(other_names, Sequence):
        raise pc.PanelContractError("other_names must be a sequence of instance ids")
    names = tuple(other_names)
    if len(names) != len(other_judgments):
        raise pc.PanelContractError("other_names must match other_judgments one-to-one")
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise pc.PanelContractError("other_names entries must be non-empty instance ids")
    if len(set(names)) != len(names) or self_name in names:
        raise pc.PanelContractError("self_name and other_names must be unique actual judges")

    k = len(names) + 1
    parts = _build_re_review_case_facts(case)
    parts.append("## 复查规则")
    parts.append("")
    if k == 1:
        parts.append(
            f"**你是唯一实际裁判 `{self_name}`**：你之前的原判是 "
            f"{my_judgment.get('coverage_status', 'N/A')}，"
            f"分析：{my_judgment.get('analysis', 'N/A')}"
        )
        parts.append("")
        parts.append(
            f"本案实际采用的裁判实例只有 `{self_name}` 这一位；以上是本次唯一可依据的原判，请自查并决定维持或修正该结论。"
        )
    else:
        parts.append(
            f"**你是实际裁判 `{self_name}`**：你自己的原判是 "
            f"{my_judgment.get('coverage_status', 'N/A')}，"
            f"分析：{my_judgment.get('analysis', 'N/A')}"
        )
        parts.append("")
        for name, oj in zip(names, other_judgments):
            parts.append(
                f"**实际同行 `{name}` 的原判**：{oj.get('coverage_status', 'N/A')}，"
                f"分析：{oj.get('analysis', 'N/A')}"
            )
            parts.append("")

    parts.append("## 反思引导")
    if k == 1:
        parts.append(
            "- 反思你之前的原判：是否存在对 SWHLR 属性的误解？是否忽略了 EoICD 中的某些关键定义？"
        )
        parts.append(
            "- 逐项核对原判所依据的 EoICD 属性与 SWHLR 声明；如无充分理由，不要推翻原判。"
        )
        parts.append("- 这一份原判识别出的差异点是什么？结论是否需要修正？依据是什么？")
    else:
        peer_text = "、".join(f"`{name}`" for name in names)
        all_text = "、".join(f"`{name}`" for name in (self_name, *names))
        parts.append(
            "- 反思你之前的判断：是否存在对 SWHLR 属性的误解？是否忽略了 EoICD 中的某些关键定义？"
        )
        parts.append(
            f"- 实际同行 {peer_text} 的分析中，是否有你之前没有考虑到的关键证据？"
        )
        label = "两" if k == 2 else "三"
        parts.append(
            f"- 本案{label}位实际裁判（{all_text}）识别的差异点分别是什么？核心分歧在哪里？"
        )
    parts.append("")
    parts.append("请重新评估并输出 JSON。")
    return _append_reference_section_to_prompt("\n".join(parts), case)


def _build_legacy_re_review_user_prompt(
    case: ReverseCase,
    my_judgment: dict,
    other_judgments: list[dict],
) -> str:
    """Frozen historical three-peer prompt (snapshot=None legacy path)."""
    parts = _build_re_review_case_facts(case)

    # ── Judgment A (self) and B / C (peers) ──
    parts.append("## 复查规则")
    parts.append("")
    parts.append(
        "**你是判断 A**：你之前的判断是 "
        f"{my_judgment.get('coverage_status', 'N/A')}，"
        f"分析：{my_judgment.get('analysis', 'N/A')}"
    )
    parts.append("")
    for i, oj in enumerate(other_judgments, 1):
        label = "B" if i == 1 else "C"
        parts.append(
            f"**判断 {label}**：{oj.get('coverage_status', 'N/A')}，"
            f"分析：{oj.get('analysis', 'N/A')}"
        )
        parts.append("")

    # ── Reflection guidance (generic, no agent-specific failure analysis) ──
    parts.append("## 反思引导")
    parts.append(
        "- 反思你之前的判断：是否存在对 SWHLR 属性的误解？是否忽略了 EoICD 中的某些关键定义？"
    )
    parts.append("- 判断 B 和 C 的分析中，是否有你没有考虑到的关键证据？")
    parts.append("- 三个判断识别的差异点分别是什么？核心分歧在哪里？")
    parts.append("")
    parts.append("请重新评估并输出 JSON。")
    return _append_reference_section_to_prompt("\n".join(parts), case)


# ============================================================
# 2b. Dynamic system prompt (actual adopted panel only)
# ============================================================

_RE_REVIEW_MARKER_RE = re.compile(r"^<!--\s*([A-Z0-9 =]+?)\s*-->\s*$", re.MULTILINE)
_RE_REVIEW_TOKEN_RE = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")
_re_review_sections: dict[str, str] | None = None
_legacy_re_review_prompt: str | None = None


def _re_review_template_sections() -> dict[str, str]:
    """Parse re_review.md into marker-named sections (cached, read-only)."""
    global _re_review_sections
    if _re_review_sections is None:
        template = load_prompt("re_review")
        matches = list(_RE_REVIEW_MARKER_RE.finditer(template))
        if not matches:
            raise pc.PanelContractError("re_review prompt template has no marker sections")
        sections: dict[str, str] = {}
        for idx, match in enumerate(matches):
            name = match.group(1).strip()
            start = match.end()
            if template.startswith("\r\n", start):
                start += 2
            elif start < len(template) and template[start] == "\n":
                start += 1
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(template)
            if name in sections:
                raise pc.PanelContractError(f"duplicate re_review template section: {name!r}")
            sections[name] = template[start:end]
        _re_review_sections = sections
    return _re_review_sections


def _load_legacy_re_review_system_prompt() -> str:
    """Historical system prompt bytes (legacy snapshot=None path only)."""
    global _legacy_re_review_prompt
    if _legacy_re_review_prompt is None:
        sections = _re_review_template_sections()
        if "LEGACY FULL" not in sections:
            raise pc.PanelContractError("re_review prompt template has no LEGACY FULL section")
        _legacy_re_review_prompt = sections["LEGACY FULL"]
    return _legacy_re_review_prompt


def render_re_review_system_prompt(
    k: int,
    judge_names: Sequence[str],
    self_name: str | None = None,
) -> str:
    """Render the dynamic re-review system prompt for the actual adopted panel.

    ``judge_names`` are the actual adopted judge instance ids in adopted
    order; ``self_name`` is the actual judge whose own judgment is being
    re-reviewed (defaults to the first adopted judge).  Only the K-matching
    template section is used; the K=1 section never mentions peers, the K=2
    section only the other single actual peer and K=3 the other two.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k not in (1, 2, 3):
        raise pc.PanelContractError(f"unsupported re-review panel size K={k!r}")
    names = tuple(judge_names)
    if len(names) != k:
        raise pc.PanelContractError(f"panel size K={k} requires exactly {k} judge names, got {len(names)}")
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise pc.PanelContractError("judge names must be non-empty instance ids")
    if len(set(names)) != len(names):
        raise pc.PanelContractError("judge names must be unique")
    self_id = names[0] if self_name is None else self_name
    if not isinstance(self_id, str) or self_id not in names:
        raise pc.PanelContractError("self_name must be one of the actual adopted judge instance ids")

    sections = _re_review_template_sections()
    section = sections.get(f"PANEL K={k}")
    if section is None:
        raise pc.PanelContractError(f"re_review prompt template has no PANEL K={k} section")
    shared_key = "SHARED RULES SINGLE" if k == 1 else "SHARED RULES MULTI"
    shared = sections.get(shared_key)
    if shared is None:
        raise pc.PanelContractError(f"re_review prompt template has no {shared_key} section")

    peers = [name for name in names if name != self_id]
    values: dict[str, str] = {
        "count": str(k),
        "count_cn": {1: "一", 2: "两", 3: "三"}[k],
        "self": self_id,
        "shared_rules": shared.strip("\n"),
    }
    for idx, name in enumerate(names, 1):
        values[f"judge{idx}"] = name
    for idx, name in enumerate(peers, 1):
        values[f"peer{idx}"] = name

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise pc.PanelContractError(f"unknown/unfilled re_review template token: {key!r}")
        return values[key]

    rendered = _RE_REVIEW_TOKEN_RE.sub(_sub, section.strip("\n"))
    if "{{" in rendered:
        raise pc.PanelContractError("unfilled re_review template token remains")
    return rendered + "\n"


# ============================================================
# 3. Per-provider re-review LLM call
# ============================================================


def _re_review_error(agent_name: str, error_type: str, message: str) -> dict:
    return {
        "agent_name": agent_name,
        "coverage_status": "error",
        "difference_type": "",
        "missing_points": [],
        "inconsistent_points": [],
        "analysis": f"[{error_type}] {message}",
        "suggested_action": "",
        "confidence": 0.0,
        "raw_response": "",
        "error_type": error_type,
    }


def _call_re_review_api(
    llm,
    system_prompt: str,
    user_prompt: str,
    agent_name: str,
    *,
    budget: Deadline | None = None,
    json_max_retries: int = 1,
) -> dict:
    """Call the re-review LLM and return a fresh judgment dict.

    Transport retries live in ``chat_with_retry``; this layer retries only
    invalid JSON. On terminal failure the returned dict is marked with
    ``coverage_status == "error"`` and carries ``error_type`` so the caller
    can still write it back without breaking the overall flow.
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    for attempt in range(json_max_retries + 1):
        try:
            response = llm.chat(
                messages=messages, deadline=budget, **RE_REVIEW_PARAMS
            )
        except StreamHTTPError as exc:
            return _re_review_error(
                agent_name, _http_error_type(exc.status_code), str(exc)
            )
        except StreamAborted as exc:
            return _re_review_error(agent_name, "STREAM_ABORTED", str(exc))
        except StreamInterrupted as exc:
            return _re_review_error(agent_name, exc.error_type, str(exc))
        except requests.Timeout as exc:
            return _re_review_error(agent_name, "TIMEOUT", str(exc))
        except requests.RequestException as exc:
            return _re_review_error(agent_name, "NETWORK", str(exc))
        except Exception as exc:  # noqa: BLE001 — broad on purpose: re-review
            # is best-effort per provider; we never want one bad provider to
            # abort the whole re-review loop.
            return _re_review_error(agent_name, "UNKNOWN", str(exc))

        try:
            content = _extract_json(response["content"])
            data = json.loads(content)
        except (
            json.JSONDecodeError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
        ) as exc:
            if response.get("finish_reason") == "length":
                return _re_review_error(
                    agent_name,
                    "TRUNCATED",
                    f"finish_reason=length: {exc}",
                )
            if attempt < json_max_retries and (
                budget is None or not budget.hard_expired()
            ):
                time.sleep(1.0)
                continue
            return _re_review_error(
                agent_name, "BAD_OUTPUT", f"JSON parse error: {exc}"
            )

        return {
            "agent_name": agent_name,
            "coverage_status": data.get("coverage_status", "needs_review"),
            "difference_type": data.get("difference_type", "需确认"),
            "missing_points": data.get("missing_points", []) or [],
            "inconsistent_points": data.get("inconsistent_points", []) or [],
            "analysis": data.get("analysis", ""),
            "suggested_action": data.get("suggested_action", ""),
            "confidence": float(data.get("confidence", 0.5)),
            "raw_response": "",
            "error_type": "",
        }

    # Unreachable in practice — the loop above returns on every path — but
    # kept for type-checker happiness.
    return _re_review_error(agent_name, "UNKNOWN", "Max retries exceeded")


def _make_re_review_prompt(
    case: ReverseCase,
    original_judgments: dict[str, dict],
    provider: str,
    *,
    adopted_order: Sequence[str] | None = None,
) -> str:
    """构造某实际裁判的复查 user prompt。

    查缓存与实际调用共用这一条构造路径：一旦两处各自拼接，key 就会与真正
    发给模型的载荷漂移，缓存要么永不命中、要么命中错误结果。

    ``adopted_order=None`` keeps the legacy behavior (all other keys of the
    original mapping are peers).  With ``adopted_order`` supplied (frozen
    authoritative actual adopted order) only those actual judges are
    projected: self is ``provider`` and peers are exactly
    ``adopted_order \\ {provider}`` in adopted order; any other mapping entry
    is ignored.
    """
    if adopted_order is None:
        my_judgment = original_judgments.get(provider, {}) or {}
        other_judgments = [
            j for p, j in original_judgments.items() if p != provider
        ]
        return _build_re_review_user_prompt(
            case=case,
            my_judgment=my_judgment,
            other_judgments=other_judgments,
        )

    if isinstance(adopted_order, (str, bytes)) or not isinstance(adopted_order, Sequence):
        raise pc.PanelContractError("adopted_order must be a sequence of actual judge instance ids")
    ordered = tuple(adopted_order)
    if not ordered:
        raise pc.PanelContractError("adopted_order is empty: no judge may be re-reviewed")
    for p in ordered:
        if not isinstance(p, str) or not p.strip():
            raise pc.PanelContractError("adopted_order entries must be non-empty instance ids")
    if len(set(ordered)) != len(ordered):
        raise pc.PanelContractError("adopted_order must not contain duplicate judges")
    if provider not in ordered:
        raise pc.PanelContractError("provider is not an actual adopted judge")
    peer_names = [p for p in ordered if p != provider]
    my_judgment = original_judgments.get(provider, {}) or {}
    peer_judgments = [original_judgments.get(p, {}) or {} for p in peer_names]
    return _build_re_review_user_prompt(
        case=case,
        my_judgment=my_judgment,
        other_judgments=peer_judgments,
        self_name=provider,
        other_names=peer_names,
    )


def _call_one_re_review(
    case: ReverseCase,
    original_judgments: dict[str, dict],
    provider: str,
    system_prompt: str,
    deadline: Deadline | None = None,
) -> dict:
    """Sync wrapper for one provider's re-review call.

    Thread-pool-friendly: pure function over its inputs, no shared mutable
    state. The caller (re_review_judgments) submits this via _submit_with_gate
    so concurrent invocations of the same provider LLM client are safe.
    """
    user_prompt = _make_re_review_prompt(case, original_judgments, provider)
    llm = get_llm(provider)
    return _call_re_review_api(
        llm=llm,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        agent_name=provider,
        budget=deadline,
    )


# ============================================================
# 4. Top-level entry point
# ============================================================


def re_review_judgments(
    multi_out: MultiJudgeOutput,
    consensus_out: ConsensusOutput | None,
    cases: list[ReverseCase],
    output_dir: Path,
    providers: list[str] | None = None,
    cache=None,
    tracker=None,
    dynamic: DynamicConcurrency | None = None,
    *,
    snapshot: "TaskModelSnapshot | None" = None,
) -> tuple[MultiJudgeOutput, set[str]]:
    """Re-review low-confidence (1★/2★) cases.

    ``snapshot=None`` (default) keeps the legacy implementation unchanged:
    every provider in ``providers`` that has a non-error judgment entry is
    re-queried, failures become error placeholders and the old prompt/cache
    seed is used.

    ``snapshot`` is a frozen ``TaskModelSnapshot`` → authoritative F3-04
    path: only the actual adopted valid judges of each authoritative
    ``MultiJudgeResult`` are re-reviewed through their own frozen bindings
    with the dynamic actual-panel prompt.  See the module docstring.
    """
    if snapshot is not None:
        return _re_review_judgments_authoritative(
            multi_out=multi_out,
            consensus_out=consensus_out,
            cases=cases,
            output_dir=output_dir,
            cache=cache,
            tracker=tracker,
            dynamic=dynamic,
            snapshot=snapshot,
        )
    return _re_review_judgments_legacy(
        multi_out=multi_out,
        consensus_out=consensus_out,
        cases=cases,
        output_dir=output_dir,
        providers=providers,
        cache=cache,
        tracker=tracker,
        dynamic=dynamic,
    )


def _re_review_judgments_legacy(
    multi_out: MultiJudgeOutput,
    consensus_out: ConsensusOutput | None,
    cases: list[ReverseCase],
    output_dir: Path,
    providers: list[str] | None = None,
    cache=None,
    tracker=None,
    dynamic: DynamicConcurrency | None = None,
) -> tuple[MultiJudgeOutput, set[str]]:
    """Re-review every low-confidence (1★/2★) case with each judging provider.

    5 星体系（ADR-004 v3 fusion）：触发条件从 star_rating == 1 扩展到
    star_rating ∈ {1, 2}。peer-aware 复查给 1★ 一个升 2★ 的机会，
    给 2★（多数共识但有关键异议）一个升 3★ 的机会。

    For each case in ``consensus_out`` (or ``output_dir /
    consensus_results.json``) with ``star_rating in {1, 2}``, query every
    provider in ``providers`` (default :data:`JUDGE_PROVIDERS`) with a
    peer-aware user prompt and replace that provider's entry in the
    case's ``judgments`` dict. Original judgments are preserved under
    ``output_dir / re_review_results.json``; the updated
    ``MultiJudgeOutput`` is also written to
    ``output_dir / multi_judge_results.json``.

    Returns the updated ``multi_out`` (the same object passed in, mutated
    in place) so callers can chain it with downstream steps.

    A no-op when no low-confidence cases are present.
    """
    if providers is None:
        providers = JUDGE_PROVIDERS

    low_confidence_ids = _resolve_low_confidence_case_ids(consensus_out, output_dir)
    if not low_confidence_ids:
        return multi_out, set()

    # 当 multi_out=None 时从 output_dir 加载
    if multi_out is None:
        multi_path = output_dir / "multi_judge_results.json"
        if multi_path.exists():
            multi_data = json.loads(multi_path.read_text(encoding="utf-8"))
            multi_out = MultiJudgeOutput(**multi_data)

    case_map: dict[str, ReverseCase] = {c.case_id: c for c in cases}
    mjr_map: dict[str, MultiJudgeResult] = {r.case_id: r for r in multi_out.results}

    system_prompt = _load_legacy_re_review_system_prompt()

    # case 维度并行：同一任务同一时刻只处于一个阶段，峰值只取决于
    # case_concurrency。每个 case 内部仍沿用「每 provider 一个 future + 共享
    # inflight 信号量」的既有背压，因此并发 case 共享同一份预算。
    cfg = DegradationConfig.from_env()
    # ADR-012：Celery 模式下使用全局公平分配的动态额度；inline / CLI 仍用 env。
    workers = (
        max(1, int(dynamic.max_workers))
        if dynamic is not None
        else max(1, int(cfg.case_concurrency))
    )
    ordered_ids = sorted(low_confidence_ids)
    case_total = len(ordered_ids)
    completed = 0

    def _re_review_one(case_id: str) -> dict | None:
        mjr = mjr_map.get(case_id)
        case = case_map.get(case_id)
        if mjr is None or case is None:
            # Nothing to re-review — likely a stale consensus entry. Skip
            # silently so a partial pipeline state does not break the run.
            return None

        original_judgments: dict[str, dict] = dict(mjr.judgments or {})

        # Re-query every provider (or the subset that has a recorded
        # judgment in this case). A provider missing from
        # ``original_judgments`` is skipped — it was never part of this
        # case's panel. Providers whose original judgment errored are
        # also skipped — their error status is meaningful and should not
        # be overwritten.
        active_providers: list[str] = [
            p for p in providers
            if p in original_judgments
            and (original_judgments.get(p, {}) or {}).get("coverage_status") != "error"
        ]

        # 先查缓存：命中的 provider 不占 executor / gate 名额，直接落位；
        # key 与真正发给模型的载荷同源（_make_re_review_prompt）。
        hit: dict[str, dict] = {}
        keys: dict[str, str] = {}
        models: dict[str, str] = {}
        if cache is not None:
            for p in active_providers:
                models[p] = resolve_model(p)
                keys[p] = compute_key(
                    kind=KIND_RE_REVIEW,
                    provider=p,
                    model=models[p],
                    system_prompt=system_prompt,
                    user_prompt=_make_re_review_prompt(case, original_judgments, p),
                    params=RE_REVIEW_PARAMS,
                )
                cached = cache.get(keys[p])
                if cached is not None:
                    hit[p] = cached
        miss = [p for p in active_providers if p not in hit]

        if tracker is not None:
            tracker.add(reused=len(hit), rerun=len(miss))

        # Per-case parallel submit (ADR-perf: re-review 3 provider wall
        # time dropped from sum → max). Reuses the Step 4 executor +
        # inflight semaphore so concurrent re-review tasks share the same
        # backpressure gate as multi-agent.
        futures: dict[Future, str] = {}
        # Per-case budget: re-review has no drain, so hard == wait — a worker
        # that outlives the case self-stops instead of running unattended.
        now = time.monotonic()
        budget = CaseBudget(
            start=now,
            wait_deadline=now + cfg.case_total_timeout,
            hard_deadline=now + cfg.case_total_timeout,
        )
        if miss:
            executor = _get_drain_executor()
            call = partial(_call_one_re_review, deadline=budget)
            futures = {
                _submit_with_gate(
                    executor,
                    call,
                    case,
                    original_judgments,
                    p,
                    system_prompt,
                ): p
                for p in miss
            }

        # Fixed ceiling per case (no adaptive "wait for 2 valid then
        # extra" — re-review needs every provider's fresh judgment to
        # replace the original, so timeout should force-quit stragglers
        # rather than hold the case hostage).
        deadline = budget.wait_deadline
        # dict(original_judgments) 已含全部 provider 键，后续赋值只覆盖不改序
        new_judgments: dict[str, dict] = dict(original_judgments)
        for p, j in hit.items():
            nj = dict(j)
            nj["agent_name"] = p
            new_judgments[p] = nj

        pending = set(futures.keys())
        ok_count = timeout_count = error_count = 0
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timeout_count = len(pending)
                for f in pending:
                    p = futures[f]
                    new_judgments[p] = make_error_judgment(
                        p, "re-review timeout", "TIMEOUT"
                    )
                break
            done, pending = concurrent.futures.wait(
                pending, timeout=remaining, return_when=FIRST_COMPLETED
            )
            for f in done:
                p = futures[f]
                try:
                    nj = f.result()
                except Exception as exc:  # noqa: BLE001 — broad on purpose
                    error_count += 1
                    new_judgments[p] = make_error_judgment(
                        p, f"re-review error: {exc}", classify_exception(exc)
                    )
                else:
                    if not isinstance(nj, dict) or nj.get("coverage_status") == "error":
                        error_count += 1
                    else:
                        ok_count += 1
                    # Always stamp the provider name explicitly — guards
                    # against an LLM echoing a different ``agent_name``.
                    nj["agent_name"] = p
                    new_judgments[p] = nj
                    if cache is not None and nj.get("coverage_status") != "error":
                        cache.put(
                            keys[p],
                            kind=KIND_RE_REVIEW,
                            provider=p,
                            model=models[p],
                            case_id=case_id,
                            payload=nj,
                            params=RE_REVIEW_PARAMS,
                        )

        mjr.judgments = new_judgments

        cache_note = f" (hit={len(hit)}/{len(active_providers)})" if hit else ""
        print(
            f"  [re-review] {case_id}: attempted={len(futures)} "
            f"ok={ok_count} timeout={timeout_count} error={error_count}"
            f"{cache_note}",
            file=sys.stderr,
        )
        return {
            "case_id": case_id,
            "original_judgments": original_judgments,
            "re_review_judgments": new_judgments,
        }

    def _on_re_reviewed(_pos: int, _case_id: str, _entry: dict | None) -> None:
        # 进度按「已完成 case 数」上报；回调在主线程执行，串行/并行语义一致。
        nonlocal completed
        completed += 1
        report_progress(case_index=completed, case_total=case_total)

    entries = run_parallel_ordered(
        ordered_ids,
        _re_review_one,
        max_workers=workers,
        thread_name_prefix="re-review-case",
        on_result=_on_re_reviewed,
        limit_provider=dynamic.limit_provider if dynamic else None,
        acquire_lease=dynamic.acquire_lease if dynamic else None,
        release_lease=dynamic.release_lease if dynamic else None,
    )
    # 结果已按输入顺序归位，meta 顺序与 sorted(low_confidence_ids) 一致
    re_review_meta = [entry for entry in entries if entry is not None]
    re_reviewed_count = len(re_review_meta)

    if re_reviewed_count == 0:
        # No actionable cases — write nothing and leave files untouched.
        return multi_out, set()

    # Persist audit trail.
    re_review_path = output_dir / "re_review_results.json"
    re_review_path.write_text(
        json.dumps(
            {
                "total_low_confidence_cases": len(low_confidence_ids),
                "re_reviewed_cases": re_reviewed_count,
                "results": re_review_meta,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Persist updated multi-judge output so downstream steps see the
    # post-review state.
    multi_path = output_dir / "multi_judge_results.json"
    multi_path.write_text(
        multi_out.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    re_reviewed_ids = {entry["case_id"] for entry in re_review_meta}
    return multi_out, re_reviewed_ids


# ===========================================================================
# F3-04 W3b authoritative re-review implementation (snapshot is not None)
# ===========================================================================

_REREVIEW_STATUS_DIFF = {
    "covered": "无差异",
    "inconsistent": "不一致",
    "needs_review": "需确认",
}

#: Exact key order of a normalized re-review judgment dict (same schema as
#: the legacy ``_call_re_review_api`` / ``_re_review_error`` returns).
_REREVIEW_JUDGMENT_KEYS = (
    "agent_name",
    "coverage_status",
    "difference_type",
    "missing_points",
    "inconsistent_points",
    "analysis",
    "suggested_action",
    "confidence",
    "raw_response",
    "error_type",
)


def _configured_model_of(snapshot: "TaskModelSnapshot", instance_id: str) -> str:
    """Frozen configured model of an instance for audit-only failure events."""
    try:
        selected = snapshot.models[instance_id]
        model = getattr(selected, "model", "")
        return model if isinstance(model, str) else ""
    except Exception:  # noqa: BLE001 — diagnostic only
        return ""


def _strict_extract_rereview_json(content: Any) -> tuple[dict | None, str | None]:
    """Extract a JSON object without truncation repair."""
    if not isinstance(content, str) or not content.strip():
        return None, "empty_content"
    text = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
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


def _normalize_rereview_data(
    data: Mapping[str, Any],
    *,
    agent_name: str,
    lenient: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate/parse a re-review judgment JSON object.

    Strict mode (real providers) accepts only a substantive live judgment:
    a canonical live ``coverage_status`` (covered/inconsistent/needs_review,
    never ``error``), non-empty ``analysis``, finite numeric ``confidence``
    within [0, 1], list-of-str point lists and string action fields.  Lenient
    mode is used only for synthetic mock replies (explicit mock runtime) and
    mirrors the historical defaulting while still requiring a live status.
    """
    if not isinstance(data, Mapping):
        return None, "schema_invalid"

    if lenient:
        raw_status = data.get("coverage_status", "needs_review")
        status = pc.normalize_coverage_status(raw_status)
        if status not in pc.LIVE_COVERAGE_STATUSES:
            return None, "mock_reply_unparseable"
        raw_analysis = data.get("analysis", "")
        if raw_analysis is None:
            raw_analysis = ""
        if not isinstance(raw_analysis, str):
            return None, "mock_reply_unparseable"
        try:
            confidence = float(data.get("confidence", 0.5))
        except (TypeError, ValueError):
            return None, "mock_reply_unparseable"
        if not math.isfinite(confidence):
            return None, "mock_reply_unparseable"
        raw_diff = data.get("difference_type")
        difference = (
            raw_diff.strip()
            if isinstance(raw_diff, str) and raw_diff.strip()
            else _REREVIEW_STATUS_DIFF.get(status, "需确认")
        )
        raw_missing = data.get("missing_points", []) or []
        raw_inconsistent = data.get("inconsistent_points", []) or []
        missing = [x for x in raw_missing if isinstance(x, str)] if isinstance(raw_missing, list) else []
        inconsistent = (
            [x for x in raw_inconsistent if isinstance(x, str)]
            if isinstance(raw_inconsistent, list)
            else []
        )
        raw_action = data.get("suggested_action", "")
        if raw_action is None:
            raw_action = ""
        if not isinstance(raw_action, str):
            return None, "mock_reply_unparseable"
        return {
            "agent_name": agent_name,
            "coverage_status": status,
            "difference_type": difference,
            "missing_points": missing,
            "inconsistent_points": inconsistent,
            "analysis": raw_analysis,
            "suggested_action": raw_action,
            "confidence": confidence,
            "raw_response": "",
            "error_type": "",
        }, None

    raw_status = data.get("coverage_status")
    status = pc.normalize_coverage_status(raw_status)
    if status not in pc.LIVE_COVERAGE_STATUSES:
        if isinstance(raw_status, str) and raw_status.strip():
            return None, "invalid_coverage_status"
        return None, "missing_coverage_status"

    raw_analysis = data.get("analysis")
    if not isinstance(raw_analysis, str) or not raw_analysis.strip():
        return None, "missing_analysis"

    conf_raw = data.get("confidence")
    if conf_raw is None:
        return None, "missing_confidence"
    if isinstance(conf_raw, bool):
        return None, "invalid_confidence"
    try:
        confidence = float(conf_raw)
    except (TypeError, ValueError):
        return None, "invalid_confidence"
    if not math.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        return None, "invalid_confidence"

    missing_raw = data.get("missing_points", [])
    if missing_raw is None:
        missing_raw = []
    if not isinstance(missing_raw, list) or not all(isinstance(x, str) for x in missing_raw):
        return None, "invalid_missing_points"
    inconsistent_raw = data.get("inconsistent_points", [])
    if inconsistent_raw is None:
        inconsistent_raw = []
    if not isinstance(inconsistent_raw, list) or not all(
        isinstance(x, str) for x in inconsistent_raw
    ):
        return None, "invalid_inconsistent_points"

    raw_diff = data.get("difference_type")
    if raw_diff is None:
        difference = _REREVIEW_STATUS_DIFF.get(status, "需确认")
    elif isinstance(raw_diff, str):
        difference = raw_diff
    else:
        return None, "invalid_difference_type"

    raw_action = data.get("suggested_action")
    if raw_action is None:
        action = ""
    elif isinstance(raw_action, str):
        action = raw_action
    else:
        return None, "invalid_suggested_action"

    return {
        "agent_name": agent_name,
        "coverage_status": status,
        "difference_type": difference,
        "missing_points": list(missing_raw),
        "inconsistent_points": list(inconsistent_raw),
        "analysis": raw_analysis,
        "suggested_action": action,
        "confidence": confidence,
        "raw_response": "",
        "error_type": "",
    }, None


def _parse_and_validate_rereview_output(
    content: Any,
    *,
    finish_reason: Any,
    agent_name: str,
) -> tuple[dict[str, Any] | None, str | None]:
    if isinstance(finish_reason, str) and finish_reason.strip().lower() in _TRUNCATED_FINISH_REASONS:
        return None, "truncated_output"
    data, code = _strict_extract_rereview_json(content)
    if data is None:
        return None, code
    return _normalize_rereview_data(data, agent_name=agent_name, lenient=False)


def _normalize_mock_rereview_reply(
    content: Any,
    *,
    agent_name: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Lenient parse for synthetic mock replies (trusted mock runtime only)."""
    if not isinstance(content, str) or not content.strip():
        return None, "mock_reply_unparseable"
    try:
        data = json.loads(_extract_json(content))
    except Exception:  # noqa: BLE001 — unparseable synthetic reply
        return None, "mock_reply_unparseable"
    if not isinstance(data, dict):
        return None, "mock_reply_unparseable"
    judgment, _code = _normalize_rereview_data(data, agent_name=agent_name, lenient=True)
    if judgment is None:
        return None, "mock_reply_unparseable"
    return judgment, None


def _attribution_from_rereview_provenance(
    provenance: Any,
    *,
    instance_id: str,
    configured_model: str,
) -> pc.ModelAttribution | None:
    """Re-validate cached attribution provenance (never trust stored metadata)."""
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
        # Same provider-declaration validity as pc.attribute_chat_response:
        # string, no control characters, non-empty after trim, bounded 256.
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
        # A real provider may legitimately declare any non-empty model string,
        # even the literal "mock"; synthetic replies are never cached.
        if returned is None or attributed != returned:
            return None
    elif source == "unknown":
        # Corrected truthful-attribution contract: a real response with
        # absent/invalid/conflicting provider-returned model has UNKNOWN actual
        # attribution (attributed None, returned None); configured_model stays
        # audit-only and is never accepted as the actual model.  Synthetic mock
        # provenance is never cacheable.
        if returned is not None or attributed is not None:
            return None
    else:
        # "configured" (and any other source) is not a truthful actual-model
        # provenance and is rejected as a cache miss.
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


def _read_rereview_cache(
    cache,
    key: str,
    *,
    instance_id: str,
    configured_model: str,
    thinking: bool,
    adopted_order: tuple[str, ...],
    case_id: str,
) -> tuple[dict[str, Any], pc.ModelAttribution] | None:
    """Validate a new-namespace re-review cache entry; damage/mismatch -> miss."""
    try:
        cached = cache.get(key)
    except Exception:  # noqa: BLE001 — cache read failure must never break review
        return None
    if not isinstance(cached, Mapping):
        return None
    try:
        if cached.get("schema") != RE_REVIEW_CACHE_SCHEMA:
            return None
        if cached.get("namespace") != RE_REVIEW_CACHE_NAMESPACE:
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
        attribution = _attribution_from_rereview_provenance(
            cached.get("provenance"),
            instance_id=instance_id,
            configured_model=configured_model,
        )
        if attribution is None:
            return None
        stored_result = cached.get("result")
        if not isinstance(stored_result, Mapping):
            return None
        # Cached judgment fields are untrusted: re-run the strict live
        # judgment validation and re-stamp the frozen instance identity.
        judgment, _code = _normalize_rereview_data(
            stored_result, agent_name=instance_id, lenient=False
        )
        if judgment is None:
            return None
        return judgment, attribution
    except Exception:  # noqa: BLE001 — malformed cache entry is a miss, never a crash
        return None


def _current_job_chat_cancel_token():
    """Return a sanctioned cooperative ``CancelToken`` for the current Job.

    Mirrors the W3c narrator bridge: only a real ``Job`` bound through the
    public ``app.job_log.current_job`` (the API/Celery runtime binds it;
    ``run_parallel_ordered`` re-binds it into pool workers) yields
    ``CancelToken(event=job.cancel_event)``, which is passed to real
    transports as ``cancel=`` so in-flight calls can abort cooperatively.
    Unbound CLI/tests get ``None`` and keep the historical call shape
    (``cancel`` is not added to the chat kwargs at all).  Cancellation
    checkpoints around acceptance/commit still apply independently.
    """
    try:
        from app.job_log import current_job

        job = current_job()
        if not isinstance(job, Job):
            return None
        event = getattr(job, "cancel_event", None)
        if event is None:
            return None
        from app.v4.orchestration.cancellation import CancelToken

        return CancelToken(event=event)
    except Exception:  # noqa: BLE001 — checkpoints still guard every call/commit
        return None


def _re_review_case_authoritative(
    *,
    case: ReverseCase,
    mr: MultiJudgeResult,
    panel: pc.CasePanel,
    snapshot: "TaskModelSnapshot",
    cache,
    mock_runtime: bool,
) -> dict[str, Any]:
    """Re-review only the actually adopted live judges of one case.

    Pure with respect to ``mr``/``multi_out``/cache: returns the outcome and
    defers cache writes + judgment assignment to the caller so cancellation
    or exceptions never leave partial adopted state or unattributed writes.
    """
    case_id = mr.case_id
    adopted_order = tuple(panel.adopted_order)
    k = len(adopted_order)
    original_judgments: dict[str, dict] = {
        instance_id: copy.deepcopy(mr.judgments[instance_id])
        for instance_id in adopted_order
    }
    new_judgments: dict[str, dict] = copy.deepcopy(original_judgments)

    events: list[dict] = []
    updated_judges: list[str] = []
    failed_judges: list[str] = []
    cache_hits: list[str] = []
    fresh_judges: list[str] = []
    mock_judges: list[str] = []
    attributions: dict[str, dict] = {}
    pending_puts: list[dict[str, Any]] = []
    attempt_counter = 0
    # Cooperative token backed by the real bound Job.cancel_event (None when
    # unbound: CLI/tests keep the historical chat kwargs without cancel).
    chat_cancel = _current_job_chat_cancel_token()

    for candidate_index, instance_id in enumerate(adopted_order, 1):
        # Cancellation wins before any unstarted binding/cache/model work.
        raise_if_cancelled()
        # ---- resolve the frozen process-local binding of this actual judge --
        try:
            binding = snapshot.resolve_client(instance_id)
            configured_model = str(getattr(binding, "model", "") or "")
            frozen_thinking = bool(getattr(binding, "thinking", False))
        except Exception as exc:  # noqa: BLE001 — per-judge failure keeps original
            attempt_counter += 1
            category, failure_type = pc.classify_role_failure(exc)
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="mock" if mock_runtime else "llm",
                    instance_id=instance_id,
                    configured_model=_configured_model_of(snapshot, instance_id),
                    case_id=case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category,
                    failure_type=failure_type,
                    failure_stage="call",
                )
            )
            failed_judges.append(instance_id)
            raise_if_cancelled()
            continue

        # ---- dynamic prompt for THIS actual judge (same source for key+call) -
        try:
            system_prompt = render_re_review_system_prompt(k, adopted_order, instance_id)
            user_prompt = _make_re_review_prompt(
                case,
                original_judgments,
                instance_id,
                adopted_order=adopted_order,
            )
        except Exception as exc:  # noqa: BLE001 — prompt/contract error is never a model success
            attempt_counter += 1
            category, failure_type = pc.classify_role_failure(exc)
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="mock" if mock_runtime else "llm",
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category if category in pc.FAILURE_CATEGORIES else "unknown",
                    failure_type=failure_type,
                    failure_stage="validation",
                )
            )
            failed_judges.append(instance_id)
            raise_if_cancelled()
            continue

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        # ---- cache lookup bound to frozen instance/model/thinking/prompt ----
        key = ""
        hit_judgment: dict[str, Any] | None = None
        if cache is not None and not mock_runtime:
            key = compute_key(
                kind=KIND_RE_REVIEW,
                provider=instance_id,
                model=configured_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                params=dict(RE_REVIEW_PARAMS),
                thinking=frozen_thinking,
                namespace=RE_REVIEW_CACHE_NAMESPACE,
            )
            hit = _read_rereview_cache(
                cache,
                key,
                instance_id=instance_id,
                configured_model=configured_model,
                thinking=frozen_thinking,
                adopted_order=adopted_order,
                case_id=case_id,
            )
            if hit is not None:
                hit_judgment, hit_attribution = hit
                # Cancellation observed during cache read/validation wins over
                # the hit: no late cache success settlement/vote is accepted.
                raise_if_cancelled()
                events.append(
                    pc.build_role_usage_event(
                        role=RE_REVIEW_ROLE,
                        stage=RE_REVIEW_STAGE,
                        event=pc.EVENT_SETTLEMENT,
                        outcome=pc.OUTCOME_SUCCEEDED,
                        source="cache",
                        attribution=hit_attribution,
                        case_id=case_id,
                    )
                )
                new_judgments[instance_id] = hit_judgment
                updated_judges.append(instance_id)
                cache_hits.append(instance_id)
                attributions[instance_id] = hit_attribution.to_dict()

        if hit_judgment is not None:
            continue

        # Cancellation may have been requested during cache lookup/validation:
        # do not start a new model call after it was observed.
        raise_if_cancelled()
        # ---- one model attempt on this actual judge's frozen binding --------
        attempt_counter += 1
        source_kind = "mock" if mock_runtime else "llm"
        chat_kwargs: dict[str, Any] = {"messages": messages, **RE_REVIEW_PARAMS}
        if chat_cancel is not None:
            # Real bound Job only (API/Celery runtime); unbound CLI/tests keep
            # the historical call shape with no cancel kwarg.
            chat_kwargs["cancel"] = chat_cancel
        try:
            llm = get_llm(instance_id, binding=binding)
            response = llm.chat(**chat_kwargs)
        except Exception as exc:  # noqa: BLE001 — JobCancelled/CallCancelled are BaseException and propagate
            category, failure_type = pc.classify_role_failure(exc)
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source=source_kind,
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category,
                    failure_type=failure_type,
                    failure_stage="call",
                )
            )
            failed_judges.append(instance_id)
            raise_if_cancelled()
            continue

        # Cancellation requested while the call was in flight wins over any
        # late reply (valid or invalid): check immediately after chat returns,
        # outside except Exception so JobCancelled/CallCancelled propagate and
        # the late response is never accepted, cached, voted or written.
        raise_if_cancelled()

        if not isinstance(response, Mapping):
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source=source_kind,
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category="invalid_output",
                    failure_type="invalid_response_shape",
                    failure_stage="validation",
                )
            )
            failed_judges.append(instance_id)
            continue

        attribution = pc.attribute_chat_response(
            response,
            instance_id=instance_id,
            configured_model=configured_model,
            mock=mock_runtime,
        )
        is_mock_reply = mock_runtime or attribution.synthetic_mock

        if is_mock_reply:
            judgment, error_code = _normalize_mock_rereview_reply(
                response.get("content"), agent_name=instance_id
            )
            if judgment is None:
                events.append(
                    pc.build_role_usage_event(
                        role=RE_REVIEW_ROLE,
                        stage=RE_REVIEW_STAGE,
                        event=pc.EVENT_ATTEMPT,
                        outcome=pc.OUTCOME_FAILED,
                        source="mock",
                        instance_id=instance_id,
                        configured_model=configured_model,
                        attribution=attribution,
                        case_id=case_id,
                        attempt=attempt_counter,
                        candidate_index=candidate_index,
                        failure_category="invalid_output",
                        failure_type=error_code or "mock_reply_unparseable",
                        failure_stage="validation",
                    )
                )
                failed_judges.append(instance_id)
                raise_if_cancelled()
                continue
            # Cancellation during parse/validation wins over a late synthetic
            # success too: no success event/vote after cancellation observed.
            raise_if_cancelled()
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_SUCCEEDED,
                    source="mock",
                    attribution=attribution,
                    case_id=case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                )
            )
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_SETTLEMENT,
                    outcome=pc.OUTCOME_SUCCEEDED,
                    source="mock",
                    attribution=attribution,
                    case_id=case_id,
                )
            )
            new_judgments[instance_id] = judgment
            updated_judges.append(instance_id)
            mock_judges.append(instance_id)
            attributions[instance_id] = attribution.to_dict()
            continue

        # ---- strict substantive validation of real re-review output --------
        judgment, error_code = _parse_and_validate_rereview_output(
            response.get("content"),
            finish_reason=response.get("finish_reason"),
            agent_name=instance_id,
        )
        # Cancellation may have been requested while parsing/validating the
        # late response: never build a success attribution/event, pending
        # cache write or vote after cancellation was observed.
        raise_if_cancelled()
        if judgment is None:
            events.append(
                pc.build_role_usage_event(
                    role=RE_REVIEW_ROLE,
                    stage=RE_REVIEW_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="llm",
                    instance_id=instance_id,
                    configured_model=configured_model,
                    attribution=attribution,
                    case_id=case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category="invalid_output",
                    failure_type=error_code or "invalid_output",
                    failure_stage="validation",
                )
            )
            failed_judges.append(instance_id)
            raise_if_cancelled()
            continue

        # Cancellation wins before the success event/pending cache put.
        raise_if_cancelled()
        events.append(
            pc.build_role_usage_event(
                role=RE_REVIEW_ROLE,
                stage=RE_REVIEW_STAGE,
                event=pc.EVENT_ATTEMPT,
                outcome=pc.OUTCOME_SUCCEEDED,
                source="llm",
                attribution=attribution,
                case_id=case_id,
                attempt=attempt_counter,
                candidate_index=candidate_index,
            )
        )
        # Only a substantively valid live success is cached; raw normalized
        # judgment + truthful provenance go into the new-namespace envelope.
        if cache is not None and key:
            envelope = {
                "schema": RE_REVIEW_CACHE_SCHEMA,
                "namespace": RE_REVIEW_CACHE_NAMESPACE,
                "case_id": case_id,
                "identity": {
                    "instance_id": instance_id,
                    "configured_model": configured_model,
                    "thinking": frozen_thinking,
                    "adopted_order": list(adopted_order),
                },
                "provenance": attribution.to_dict(),
                "result": copy.deepcopy(judgment),
            }
            pending_puts.append(
                {
                    "key": key,
                    "case_id": case_id,
                    "provider": instance_id,
                    "model": configured_model,
                    "payload": envelope,
                }
            )
        events.append(
            pc.build_role_usage_event(
                role=RE_REVIEW_ROLE,
                stage=RE_REVIEW_STAGE,
                event=pc.EVENT_SETTLEMENT,
                outcome=pc.OUTCOME_SUCCEEDED,
                source="llm",
                attribution=attribution,
                case_id=case_id,
            )
        )
        new_judgments[instance_id] = judgment
        updated_judges.append(instance_id)
        fresh_judges.append(instance_id)
        attributions[instance_id] = attribution.to_dict()

    # Cancellation observed after the last judge (success, cache hit, binding
    # or validation failure) wins over returning any outcome/fallback event.
    raise_if_cancelled()
    if not updated_judges:
        # No actual adopted judge produced a valid re-review: the role outcome
        # for this case is a factual terminal fallback (originals stay frozen;
        # no error placeholder is written).  Mirrors the W3a terminal shape.
        events.append(
            pc.build_role_usage_event(
                role=RE_REVIEW_ROLE,
                stage=RE_REVIEW_STAGE,
                event=pc.EVENT_SETTLEMENT,
                outcome=pc.OUTCOME_FAILED,
                source="fallback",
                case_id=case_id,
                failure_type="all_adopted_judges_failed",
            )
        )
    raise_if_cancelled()

    entry = {
        "case_id": case_id,
        "original_judgments": original_judgments,
        "re_review_judgments": new_judgments,
        "adopted_order": list(adopted_order),
        "updated_judges": updated_judges,
        "failed_judges": failed_judges,
        "cache_hits": cache_hits,
        "fresh_judges": fresh_judges,
        "mock_judges": mock_judges,
        "attributions": attributions,
        "role_usage": events,
    }
    return {
        "entry": entry,
        "new_judgments": new_judgments,
        "pending_puts": pending_puts,
    }


def _re_review_judgments_authoritative(
    *,
    multi_out: MultiJudgeOutput,
    consensus_out: ConsensusOutput | None,
    cases: list[ReverseCase],
    output_dir: Path,
    cache,
    tracker,
    dynamic: DynamicConcurrency | None,
    snapshot: "TaskModelSnapshot",
) -> tuple[MultiJudgeOutput, set[str]]:
    """Actual-adopted-only re-review (F3-04 W3b new path)."""
    # Cancellation wins before any lookup/validation/model work.
    raise_if_cancelled()
    low_confidence_ids = _resolve_low_confidence_case_ids(consensus_out, output_dir)
    if not low_confidence_ids:
        return multi_out, set()

    if multi_out is None:
        raise pc.PanelContractError(
            "authoritative re-review requires the frozen MultiJudgeOutput "
            "(loading legacy multi_judge_results.json is supported only for snapshot=None)"
        )
    # Fail fast on any inconsistent authoritative metadata BEFORE any call.
    multi_panel = pc.resolve_multi_output_panel(multi_out, require_authoritative=True)
    panel_by_case: dict[str, pc.CasePanel] = {}
    for mr, panel in zip(multi_out.results, multi_panel.cases):
        panel_by_case[mr.case_id] = panel
    mjr_map: dict[str, MultiJudgeResult] = {r.case_id: r for r in multi_out.results}
    case_map: dict[str, ReverseCase] = {c.case_id: c for c in cases}

    actionable: list[tuple[str, MultiJudgeResult, pc.CasePanel, ReverseCase]] = []
    k0_ids: list[str] = []
    for cid in sorted(low_confidence_ids):
        mjr = mjr_map.get(cid)
        case = case_map.get(cid)
        if mjr is None or case is None:
            raise pc.PanelContractError(
                f"low-confidence case {cid!r} is missing from the frozen multi-judge output/cases"
            )
        panel = panel_by_case[cid]
        if panel.k == 0:
            # K=0: never call a model, never touch the cache, never fabricate a
            # judge or a conservative placeholder vote for re-review.
            k0_ids.append(cid)
            continue
        actionable.append((cid, mjr, panel, case))

    if not actionable:
        return multi_out, set()

    mock_runtime = bool(use_mock_llm())
    # New path: dynamic.max_workers when supplied, otherwise the default
    # DegradationConfig concurrency (1); no env reads for identity here.
    workers = (
        max(1, int(dynamic.max_workers))
        if dynamic is not None
        else max(1, int(DegradationConfig().case_concurrency))
    )
    case_total = len(actionable)
    completed = 0

    def _one(item: tuple[str, MultiJudgeResult, pc.CasePanel, ReverseCase]):
        cid, mjr, panel, case = item
        outcome = _re_review_case_authoritative(
            case=case,
            mr=mjr,
            panel=panel,
            snapshot=snapshot,
            cache=cache,
            mock_runtime=mock_runtime,
        )
        return cid, outcome

    def _on_rereviewed(_pos: int, _item, _outcome) -> None:
        nonlocal completed
        completed += 1
        report_progress(case_index=completed, case_total=case_total)

    outcomes = run_parallel_ordered(
        actionable,
        _one,
        max_workers=workers,
        thread_name_prefix="re-review-case",
        on_result=_on_rereviewed,
        limit_provider=dynamic.limit_provider if dynamic else None,
        acquire_lease=dynamic.acquire_lease if dynamic else None,
        release_lease=dynamic.release_lease if dynamic else None,
    )
    # run_parallel_ordered returns only when every case completed; cancellation
    # (JobCancelled / CallCancelled, both BaseException) propagates before this
    # commit block: no cache writes and no frozen-judgment mutation happen.
    raise_if_cancelled()
    entries: list[dict] = [outcome["entry"] for _cid, outcome in outcomes]

    # ---- Pure in-memory preparation: validate every prospective panel on a
    # copy before any irreversible commit effect.  No mr/multi_out/cache/file
    # mutation happens here; cancellation observed during this prep still
    # aborts with zero writes (the final precommit check is immediately before
    # the first pending cache put / first artifact write below).
    for cid, outcome in outcomes:
        raise_if_cancelled()
        provisional = mjr_map[cid].model_copy(update={"judgments": outcome["new_judgments"]})
        pc.resolve_case_panel(provisional, require_authoritative=True)

    fresh_count = sum(len(e["fresh_judges"]) for e in entries)
    cached_count = sum(len(e["cache_hits"]) for e in entries)
    mock_count = sum(len(e["mock_judges"]) for e in entries)
    failed_count = sum(len(e["failed_judges"]) for e in entries)
    all_events: list[dict] = []
    for entry in entries:
        all_events.extend(copy.deepcopy(ev) for ev in entry["role_usage"])
    updated_ids = {e["case_id"] for e in entries if e["updated_judges"]}
    actual_rereviewers: list[str] = []
    for entry in entries:
        for instance_id in entry["adopted_order"]:
            if instance_id in entry["fresh_judges"] or instance_id in entry["cache_hits"]:
                if instance_id not in actual_rereviewers:
                    actual_rereviewers.append(instance_id)
    sources = {
        "fresh": fresh_count,
        "cache": cached_count,
        "mock": mock_count,
        "failed": failed_count,
    }
    updated_judges_by_case = {
        e["case_id"]: list(e["updated_judges"]) for e in entries
    }
    attributions_by_case = {
        e["case_id"]: {j: copy.deepcopy(a) for j, a in e["attributions"].items()}
        for e in entries
    }
    audit = {
        "role": RE_REVIEW_ROLE,
        "stage": RE_REVIEW_STAGE,
        "namespace": RE_REVIEW_CACHE_NAMESPACE,
        "payload_schema": RE_REVIEW_CACHE_SCHEMA,
        "sources": sources,
        "updated_cases": len(updated_ids),
        "attempted_cases": len(entries),
        "skipped_zero_judge_cases": sorted(k0_ids),
        "updated_judges": updated_judges_by_case,
        "actual_rereviewers": actual_rereviewers,
        "attributions": attributions_by_case,
        "role_usage": all_events,
    }

    # Additive audit projection for metadata/artifacts is assembled purely in
    # memory first; nothing below mutates multi_out until the commit boundary.
    metadata = copy.deepcopy(dict(multi_out.metadata or {}))
    metadata[RE_REVIEW_METADATA_KEY] = copy.deepcopy(audit)
    re_review_path = output_dir / "re_review_results.json"
    re_review_text = json.dumps(
        {
            "total_low_confidence_cases": len(low_confidence_ids),
            "re_reviewed_cases": len(entries),
            "results": entries,
            "authoritative": True,
            "updated_cases": len(updated_ids),
            "skipped_zero_judge_cases": sorted(k0_ids),
            "role": RE_REVIEW_ROLE,
            "stage": RE_REVIEW_STAGE,
            "namespace": RE_REVIEW_CACHE_NAMESPACE,
            "payload_schema": RE_REVIEW_CACHE_SCHEMA,
            "sources": sources,
            "actual_rereviewers": list(actual_rereviewers),
            "role_usage": all_events,
        },
        indent=2,
        ensure_ascii=False,
    )
    multi_path = output_dir / "multi_judge_results.json"
    previous_metadata = multi_out.metadata
    pending_puts: list[dict[str, Any]] = [
        put for _cid, outcome in outcomes for put in outcome["pending_puts"]
    ]
    assigned_backups: list[tuple[MultiJudgeResult, dict]] = []

    def _apply_votes_and_metadata() -> None:
        """Apply prepared successful updates in place (in-memory only)."""
        for cid, outcome in outcomes:
            target_mr = mjr_map[cid]
            assigned_backups.append((target_mr, target_mr.judgments))
            target_mr.judgments = outcome["new_judgments"]
        multi_out.metadata = metadata

    def _rollback_inmemory() -> None:
        """Restore in-memory votes/metadata on an independent failure."""
        multi_out.metadata = previous_metadata
        for target_mr, old_judgments in reversed(assigned_backups):
            target_mr.judgments = old_judgments
        assigned_backups.clear()

    # ---- Commit boundary: commit-wins (controller ruling) -------------------
    # Last precommit cancel check is immediately before the FIRST irreversible
    # successful-commit effect: the first actual pending role-cache put when
    # any exists, otherwise the first artifact write.
    #   * cancel OBSERVED at/before that check -> JobCancelled, zero effects.
    #   * once that first effect succeeds, raw/external cancellation is NEVER
    #     rechecked to raise/rollback: finish all pending puts, keep votes and
    #     metadata consistent, write both artifacts, update tracker, return.
    #     (W4b's pipeline calls raise_if_cancelled immediately after return.)
    #   * independent OSError/RuntimeError (cache put, artifact I/O, tracker)
    #     always propagates as the original exception, never relabeled
    #     JobCancelled.  In-memory votes/metadata roll back for failures before
    #     full artifact commit; earlier durable valid cache puts remain.
    if pending_puts:
        try:
            for put_index, put in enumerate(pending_puts):
                if put_index == 0:
                    # Final precommit cancellation checkpoint, directly before
                    # the first actual pending role-cache put.
                    raise_if_cancelled()
                cache.put(
                    put["key"],
                    kind=KIND_RE_REVIEW,
                    provider=put["provider"],
                    model=put["model"],
                    case_id=put["case_id"],
                    payload=put["payload"],
                    params=dict(RE_REVIEW_PARAMS),
                )
                # NO cancellation check here: after the first put succeeds the
                # commit has won; finish every pending valid put unchanged.
            # Boundary crossed: apply votes/metadata and write both artifacts
            # without any further cancellation check (raw cancel ignored).
            _apply_votes_and_metadata()
            re_review_path.write_text(re_review_text, encoding="utf-8")
            multi_path.write_text(
                multi_out.model_dump_json(indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except BaseException:
            # Precommit JobCancelled (nothing assigned) OR independent original
            # cache/artifact exception: roll back in-memory, propagate original.
            _rollback_inmemory()
            raise
    else:
        # No pending role-cache puts (cache None/mock/cache-hit/all-failed):
        # the first artifact write is the first irreversible commit effect.
        # Apply votes/metadata in memory first; if cancellation is observed at
        # the final precommit check directly before the first artifact write,
        # the except block restores them with zero external effects.
        try:
            _apply_votes_and_metadata()
            # Final precommit cancellation checkpoint, directly before the
            # first artifact write.
            raise_if_cancelled()
            re_review_path.write_text(re_review_text, encoding="utf-8")
            # Boundary crossed at the first successful artifact write: no
            # cancellation check after this point (raw cancel ignored).
            multi_path.write_text(
                multi_out.model_dump_json(indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except BaseException:
            _rollback_inmemory()
            raise

    # Commit has won: tracker/log/return are unconditional (no cancel checks).
    # An independent tracker exception propagates as its original error; the
    # already-written authoritative artifacts/votes/metadata remain committed.
    if tracker is not None:
        tracker.add(
            reused=cached_count,
            rerun=fresh_count + mock_count + failed_count,
        )

    for entry in entries:
        print(
            f"  [re-review] {entry['case_id']}: updated={len(entry['updated_judges'])}"
            f"/{len(entry['adopted_order'])} failed={len(entry['failed_judges'])} "
            f"cache_hit={len(entry['cache_hits'])} (actual adopted judges only)",
            file=sys.stderr,
        )

    return multi_out, updated_ids
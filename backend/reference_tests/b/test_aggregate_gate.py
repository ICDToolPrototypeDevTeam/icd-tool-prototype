# -*- coding: utf-8 -*-
"""B-P0-5: safe reference prompts, evidence gate and merged reverse outputs."""
from __future__ import annotations

import copy
import json
import unittest
from collections import namedtuple
from unittest import mock

from app.v4.comparison import re_review, review_agent, semantic_judge
from app.v4.degradation.config import DegradationConfig
from app.v4.degradation.context import DegradationContext
from app.v4.models import (
    ConsensusOutput,
    ConsensusResult,
    HLRCoverageResult,
    HLRRequirement,
    HLROutput,
    InconsistentAttribute,
    MultiJudgeOutput,
    MultiJudgeResult,
    ReverseCase,
    ReverseMatchOutput,
)
from app.v4.reference_integration import aggregate, prompt_section, units
from app.v4.reference_integration.options import normalize_reference_options

PROVIDERS = ("deepseek", "minimax", "qwen")


def _attrs(doc_id: str = "att-0", name: str = "设备数据字典_V2.1.xlsx",
           selected: bool = True, model: bool = True, report: bool = True) -> dict:
    return {
        "doc_id": doc_id,
        "name": name,
        "selected": selected,
        "model_allowed": model if selected else False,
        "report_allowed": report if selected else False,
    }


def make_hlr_output(requirements: list[HLRRequirement] | None = None) -> HLROutput:
    reqs = requirements or [
        HLRRequirement(
            requirement_id="HLR-001",
            content="软件应按设备数据字典周期发送 DEV_STATUS。",
            source_file="设备软件高层需求.docx",
        )
    ]
    return HLROutput(
        source_file="设备软件高层需求.docx",
        generated_at="2026-01-01T00:00:00+00:00",
        total_count=len(reqs),
        requirements=reqs,
        glossary=[],
        terms=[],
        parse_warnings=[],
    )


def make_bundle(hlr_out: HLROutput) -> dict:
    return {
        "schema_version": "1",
        "versions": {
            "schema_version": "1",
            "parse": "parse-1",
            "resolve": "resolve-1",
            "prompt": "prompt-1",
        },
        "documents": [
            {"doc_id": "main", "name": "设备软件高层需求.docx"},
            {"doc_id": "att-0", "name": "设备数据字典_V2.1.xlsx"},
            {"doc_id": "att-1", "name": "设备数据字典_V1.0.xlsx"},
        ],
        "anchors": [
            {
                "req_key": f"main:{index}",
                "hlr_id": req.requirement_id,
                "ordinal": index,
                "raw_content": req.content,
            }
            for index, req in enumerate(hlr_out.requirements)
        ],
        "blocks": [],
        "warnings": [],
    }


def make_one_result(hlr_id: str, index: int, doc_id: str = "att-0", **overrides) -> dict:
    row_key = f"{doc_id}/Sheet1/{index + 1}"
    result = {
        "req_key": f"main:{index}",
        "hlr_id": hlr_id,
        "status": "resolved",
        "critical_unresolved": False,
        "refs": [
            {
                "ref_id": f"R{index + 1}",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "evidence_ids": [f"E{index + 1}"],
            }
        ],
        "expected_row_keys": [row_key],
        "evidence": [
            {
                "evidence_id": f"E{index + 1}",
                "ref_id": f"R{index + 1}",
                "row_key": row_key,
                "identity": {"signal": "DEV_STATUS"},
                "chain": [
                    {
                        "doc_id": doc_id,
                        "sheet": "Sheet1",
                        "range": f"C{index + 1}",
                    }
                ],
                "assertions": [
                    {
                        "attribute": "Period",
                        "raw_value": str(100 + index),
                        "unit": "ms",
                        "locator": {
                            "doc_id": doc_id,
                            "sheet": "Sheet1",
                            "range": f"C{index + 1}",
                        },
                    }
                ],
            }
        ],
        "groups": [
            {
                "group_id": f"main:{index}/g1",
                "row_keys": [row_key],
                "evidence_ids": [f"E{index + 1}"],
                "match_text": f"A 通道 DEV_STATUS 周期 {100 + index} ms",
            }
        ],
    }
    result.update(overrides)
    return result


def make_two_group_result(index: int, hlr_id: str, doc2: str = "att-0") -> dict:
    row1 = f"att-0/Sheet1/{index * 2 + 1}"
    row2 = f"{doc2}/Sheet2/{index * 2 + 2}"
    ev1 = {
        "evidence_id": f"E{index}a",
        "ref_id": f"R{index + 1}",
        "row_key": row1,
        "chain": [{"doc_id": "att-0", "sheet": "Sheet1", "range": "C1"}],
        "assertions": [
            {
                "attribute": "Period",
                "raw_value": "100",
                "unit": "ms",
                "locator": {
                    "doc_id": "att-0",
                    "sheet": "Sheet1",
                    "range": "C1",
                },
            }
        ],
    }
    ev2 = {
        "evidence_id": f"E{index}b",
        "ref_id": f"R{index + 1}",
        "row_key": row2,
        "chain": [{"doc_id": doc2, "sheet": "Sheet2", "range": "C2"}],
        "assertions": [
            {
                "attribute": "Direction",
                "raw_value": "发送",
                "unit": "",
                "locator": {
                    "doc_id": doc2,
                    "sheet": "Sheet2",
                    "range": "C2",
                },
            }
        ],
    }
    return {
        "req_key": f"main:{index}",
        "hlr_id": hlr_id,
        "status": "resolved",
        "critical_unresolved": False,
        "refs": [
            {
                "ref_id": f"R{index + 1}",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period", "Direction"],
                "reason_code": "RESOLVED",
                "evidence_ids": [ev1["evidence_id"], ev2["evidence_id"]],
                "candidates": [
                    {"doc_id": "att-0", "evidence_ids": [ev1["evidence_id"]]},
                    {"doc_id": doc2, "evidence_ids": [ev2["evidence_id"]]},
                ],
            }
        ],
        "expected_row_keys": [row1, row2],
        "evidence": [ev1, ev2],
        "groups": [
            {
                "group_id": f"main:{index}/g1",
                "row_keys": [row1],
                "evidence_ids": [ev1["evidence_id"]],
                "match_text": "A 通道 Period 100 ms",
            },
            {
                "group_id": f"main:{index}/g2",
                "row_keys": [row2],
                "evidence_ids": [ev2["evidence_id"]],
                "match_text": "A 通道 Direction 发送",
            },
        ],
    }


def make_resolution(results: list[dict]) -> dict:
    return {"schema_version": "1", "results": results, "warnings": []}


def build_units(hlr_out: HLROutput, resolution: dict, attachments=None):
    return units.build_reference_units(
        baseline_hlr_out=hlr_out,
        resolution=resolution,
        bundle=make_bundle(hlr_out),
        options=normalize_reference_options({"enabled": True}),
        attachments=attachments if attachments is not None else [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx"),
        ],
        permissions=None,
    )


def _pick(spec, index: int, key: str, default):
    if spec is None:
        return default
    if isinstance(spec, dict):
        if key in spec:
            return spec[key]
        if index in spec:
            return spec[index]
        return default
    if isinstance(spec, (list, tuple)) and index < len(spec):
        return spec[index]
    return default


def build_fixture(
    hlr_out: HLROutput,
    resolution: dict,
    *,
    attachments=None,
    match_types=None,
    provider_statuses=None,
    consensus_specs=None,
    providers=PROVIDERS,
):
    unit_list = build_units(hlr_out, resolution, attachments=attachments)
    match_results: list[HLRCoverageResult] = []
    cases: list[ReverseCase] = []
    multi_results: list[MultiJudgeResult] = []
    consensus_results: list[ConsensusResult] = []
    case_num = 0

    for index, unit in enumerate(unit_list):
        mt = _pick(match_types, index, unit.unit_key, "已匹配")
        keys = [] if mt == "无匹配" else [f"Block/{index}"]
        match_results.append(
            HLRCoverageResult(
                hlr_id=unit.hlr_id,
                hlr_content=unit.requirement.content,
                hlr_rationale=unit.requirement.rationale,
                signal_category="接口",
                match_type=mt,
                matched_profile_keys=list(keys),
                matched_profile_count=len(keys),
                match_evidence={
                    "match_type": mt,
                    "matched_block_keys": list(keys),
                    "matched_block_count": len(keys),
                    "hlr_labels": ["DEV_STATUS"],
                },
                overall="matched" if mt == "已匹配" else (
                    "uncertain" if mt == "待确定" else "unmatched"
                ),
                summary=f"{mt} summary {index}",
                internal_key=unit.unit_key,
            )
        )
        if mt not in ("已匹配", "待确定"):
            continue
        case_num += 1
        case_id = f"REV-{case_num:04d}"
        hlr_req = {
            "hlr_id": unit.hlr_id,
            "content": unit.requirement.content,
            "rationale": unit.requirement.rationale,
            "signal_category": "接口",
        }
        if unit.reference_context:
            hlr_req["reference_context"] = copy.deepcopy(unit.reference_context)
        cases.append(
            ReverseCase(
                case_id=case_id,
                hlr_requirement=hlr_req,
                matched_profiles=[
                    {
                        "block_key": keys[0],
                        "signal_family": f"sig{index}",
                        "merged_attributes": {"Period": "100 ms"},
                    }
                ],
                match_evidence={
                    "match_type": mt,
                    "matched_block_keys": list(keys),
                    "matched_block_count": len(keys),
                    "hlr_labels": ["DEV_STATUS"],
                },
            )
        )
        pspec = _pick(
            provider_statuses, index, unit.unit_key,
            {p: "covered" for p in providers},
        )
        if not isinstance(pspec, dict):
            pspec = {p: "covered" for p in providers}
        judgments: dict[str, dict] = {}
        for provider in providers:
            status = pspec.get(provider, "covered")
            if status == "error":
                judgments[provider] = {
                    "agent_name": provider,
                    "coverage_status": "error",
                    "difference_type": "",
                    "missing_points": [],
                    "inconsistent_points": [],
                    "analysis": f"[TIMEOUT] {provider} timeout",
                    "suggested_action": "",
                    "confidence": 0.0,
                    "error_type": "TIMEOUT",
                }
            else:
                judgments[provider] = {
                    "agent_name": provider,
                    "coverage_status": status,
                    "difference_type": (
                        "不一致" if status == "inconsistent"
                        else "需确认" if status == "needs_review"
                        else "无差异"
                    ),
                    "missing_points": [],
                    "inconsistent_points": (
                        [f"{provider}-inconsistent-point"] if status == "inconsistent" else []
                    ),
                    "analysis": f"{provider}-unit{index}-分析",
                    "suggested_action": "",
                    "confidence": 0.8,
                    "error_type": "",
                }
        multi_results.append(MultiJudgeResult(case_id=case_id, judgments=judgments))
        spec = _pick(consensus_specs, index, unit.unit_key, {}) or {}
        attrs = [
            InconsistentAttribute(**item) if isinstance(item, dict) else item
            for item in spec.get("attrs", [])
        ]
        consensus_results.append(
            ConsensusResult(
                case_id=case_id,
                model_results=copy.deepcopy(judgments),
                agreement_level=spec.get("agreement", "full"),
                star_rating=spec.get("star", 5),
                inconsistent_attributes=attrs,
                field_disagreements=[],
                final_coverage_status=spec.get("status", "covered"),
                final_analysis=spec.get("analysis", f"单元{index}共识分析"),
                confidence=spec.get("confidence", 0.9),
                consistent_agents=list(providers),
                divergent_agents=[],
            )
        )

    match_output = ReverseMatchOutput(
        total_hlr=len(match_results),
        total_eoicd_profiles=1,
        stats={
            "hlr_total": len(match_results),
            "hlr_已匹配": sum(1 for r in match_results if r.match_type == "已匹配"),
            "hlr_待确定": sum(1 for r in match_results if r.match_type == "待确定"),
            "hlr_无匹配": sum(1 for r in match_results if r.match_type == "无匹配"),
        },
        results=match_results,
        eoicd_unmatched_profile_keys=[],
    )
    multi_out = MultiJudgeOutput(
        total_cases=len(multi_results),
        providers=list(providers),
        results=multi_results,
    )
    consensus_out = ConsensusOutput(
        total_cases=len(consensus_results),
        summary={"total": len(consensus_results)},
        results=consensus_results,
    )
    return namedtuple(
        "Fixture", "units match cases multi consensus resolution attachments"
    )(
        unit_list, match_output, cases, multi_out, consensus_out,
        resolution, attachments if attachments is not None else [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx"),
        ],
    )


def run_aggregate(fixture, *, coverage=None, degradation_ctx=None):
    return aggregate.aggregate_reference_stage(
        units=fixture.units,
        match_result=fixture.match,
        cases=fixture.cases,
        multi_out=fixture.multi,
        consensus_out=fixture.consensus,
        resolution=fixture.resolution,
        attachments=fixture.attachments,
        coverage=coverage,
        degradation_ctx=degradation_ctx,
    )


class _JudgeLLM:
    def chat(self, **kwargs):
        return {
            "content": json.dumps(
                {
                    "coverage_status": "covered",
                    "difference_type": "无差异",
                    "missing_points": [],
                    "inconsistent_points": [],
                    "analysis": "ok",
                    "suggested_action": "",
                    "confidence": 0.9,
                },
                ensure_ascii=False,
            )
        }


class _ReviewLLM:
    def __init__(self):
        self.calls = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "content": json.dumps(
                {
                    "coverage_status": "covered",
                    "agreement_level": "full",
                    "star_rating": 5,
                    "inconsistent_attributes": [],
                    "field_disagreements": [],
                    "final_analysis": "ok",
                    "confidence": 0.9,
                    "consistent_agents": ["deepseek"],
                    "divergent_agents": [],
                },
                ensure_ascii=False,
            )
        }


class _RecordingCache:
    def __init__(self):
        self.data: dict[str, dict] = {}
        self.get_keys: list[str] = []
        self.put_keys: list[str] = []

    def get(self, key):
        self.get_keys.append(key)
        return self.data.get(key)

    def put(self, key, **kwargs):
        self.put_keys.append(key)
        self.data[key] = kwargs["payload"]
        return True


class AggregateGateTests(unittest.TestCase):
    def test_no_effect_path_skips_aggregation_and_prompt_unchanged(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution(
            [
                {
                    "req_key": "main:0",
                    "hlr_id": "HLR-001",
                    "status": "none",
                    "critical_unresolved": False,
                    "refs": [],
                    "expected_row_keys": [],
                    "evidence": [],
                    "groups": [],
                }
            ]
        )
        fixture = build_fixture(hlr_out, resolution)
        self.assertFalse(any(u.has_effect for u in fixture.units))
        case = fixture.cases[0]
        self.assertIsNone(prompt_section.reference_context_for_case(case))
        self.assertEqual(prompt_section.review_context_by_case_id(fixture.cases), {})
        self.assertEqual(prompt_section.render_reference_prompt_section(None), "")
        self.assertEqual(prompt_section.render_reference_prompt_section({}), "")

        reverse_prompt = semantic_judge._build_reverse_user_prompt(case)
        self.assertNotIn("## 引用证据约束与未决项", reverse_prompt)
        self.assertEqual(
            reverse_prompt,
            semantic_judge._build_reverse_user_prompt(case.model_copy(deep=True)),
        )
        re_prompt = re_review._build_re_review_user_prompt(
            case, {"coverage_status": "covered"}, [{"coverage_status": "covered"}]
        )
        self.assertNotIn("## 引用证据约束与未决项", re_prompt)
        review_prompt = review_agent._build_review_user_prompt(fixture.multi.results[0])
        self.assertNotIn("## 引用证据约束与未决项", review_prompt)
        self.assertEqual(
            review_prompt,
            review_agent._build_review_user_prompt(
                fixture.multi.results[0], reference_context=None
            ),
        )

        judgment = semantic_judge._call_reverse_judge_api(
            _JudgeLLM(),
            "system",
            reverse_prompt,
            case,
        )
        self.assertEqual(judgment.hlr_content, case.hlr_requirement["content"])
        dumped = judgment.model_dump()
        self.assertNotIn("reference_context", dumped)
        self.assertNotIn("match_content", dumped)
        self.assertNotIn("reference_context", json.dumps(dumped, ensure_ascii=False))

        merged = run_aggregate(fixture)
        self.assertIs(merged.match_output, fixture.match)
        self.assertIs(merged.cases, fixture.cases)
        self.assertIs(merged.multi_out, fixture.multi)
        self.assertIs(merged.consensus_out, fixture.consensus)
        self.assertEqual(merged.reference_notes_by_req, {})
        self.assertEqual(merged.statistics.get("skipped_no_effect"), True)

    def test_mixed_effect_and_non_effect_units_with_reordered_cases_keep_mapping(self):
        contents = [
            "需求零：按周期发送 DEV_STATUS。",
            "需求一：无引用需求保持不变。",
            "需求二：按周期接收 DEV_STATUS。",
        ]
        hlr_out = make_hlr_output([
            HLRRequirement(
                requirement_id=f"HLR-00{idx + 1}",
                content=content,
                source_file="设备软件高层需求.docx",
            )
            for idx, content in enumerate(contents)
        ])
        resolution = make_resolution([
            make_one_result("HLR-001", 0),
            {
                "req_key": "main:1",
                "hlr_id": "HLR-002",
                "status": "none",
                "critical_unresolved": False,
                "refs": [],
                "expected_row_keys": [],
                "evidence": [],
                "groups": [],
            },
            make_one_result("HLR-003", 2),
        ])
        fixture = build_fixture(
            hlr_out,
            resolution,
            consensus_specs=[
                {"status": "covered", "analysis": "C0-分析"},
                {"status": "covered", "analysis": "C1-分析"},
                {"status": "covered", "analysis": "C2-分析"},
            ],
        )
        unit_keys = [unit.unit_key for unit in fixture.units]
        self.assertEqual(
            [unit.has_effect for unit in fixture.units], [True, False, True]
        )
        self.assertIsNone(
            prompt_section.reference_context_for_case(fixture.cases[1])
        )
        # Simulate cases arriving in a different order than units.
        fixture = fixture._replace(
            cases=[fixture.cases[2], fixture.cases[1], fixture.cases[0]]
        )

        merged = run_aggregate(fixture)

        self.assertEqual(
            [row.internal_key for row in merged.match_output.results],
            ["main:0", unit_keys[1], "main:2"],
        )
        self.assertEqual(
            [row.hlr_id for row in merged.match_output.results],
            ["HLR-001", "HLR-002", "HLR-003"],
        )
        self.assertEqual(
            [row.hlr_content for row in merged.match_output.results], contents
        )
        self.assertEqual(
            [case.case_id for case in merged.cases],
            ["REV-0001", "REV-0002", "REV-0003"],
        )
        self.assertEqual(
            [case.hlr_requirement["hlr_id"] for case in merged.cases],
            ["HLR-001", "HLR-002", "HLR-003"],
        )
        self.assertEqual(
            [case.hlr_requirement["content"] for case in merged.cases], contents
        )
        self.assertEqual(
            prompt_section.reference_context_for_case(merged.cases[0])["unit_key"],
            unit_keys[0],
        )
        self.assertIsNone(
            prompt_section.reference_context_for_case(merged.cases[1])
        )
        self.assertEqual(
            prompt_section.reference_context_for_case(merged.cases[2])["unit_key"],
            unit_keys[2],
        )
        self.assertEqual(
            [item.case_id for item in merged.multi_out.results],
            ["REV-0001", "REV-0002", "REV-0003"],
        )
        for index, item in enumerate(merged.multi_out.results):
            self.assertIn(
                f"deepseek-unit{index}-分析",
                item.judgments["deepseek"]["analysis"],
            )
        self.assertEqual(
            [item.case_id for item in merged.consensus_out.results],
            ["REV-0001", "REV-0002", "REV-0003"],
        )
        for index, item in enumerate(merged.consensus_out.results):
            self.assertIn(f"C{index}-分析", item.final_analysis)
            self.assertEqual(item.final_coverage_status, "covered")
        self.assertEqual(
            sorted(merged.reference_notes_by_req), ["main:0", "main:2"]
        )
        self.assertEqual(merged.reference_notes_by_req["main:0"]["status"], "covered")
        self.assertEqual(merged.reference_notes_by_req["main:2"]["status"], "covered")

    def test_confirmed_difference_plus_unverified_lists_both_and_stays_inconsistent(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution(
            [make_two_group_result(0, "HLR-001", doc2="att-1")]
        )
        attachments = [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx", model=False, report=True),
        ]
        fixture = build_fixture(
            hlr_out,
            resolution,
            attachments=attachments,
            provider_statuses=[
                {p: "inconsistent" for p in PROVIDERS},
                {p: "covered" for p in PROVIDERS},
            ],
            consensus_specs=[
                {
                    "status": "inconsistent",
                    "star": 4,
                    "agreement": "majority",
                    "analysis": "已证实 Period 与引用的 100ms 约束不一致",
                    "attrs": [
                        {
                            "attribute": "Period",
                            "detail": "HLR 未按 100ms 周期发送 DEV_STATUS",
                            "providers": ["deepseek"],
                        }
                    ],
                },
                {
                    "status": "covered",
                    "star": 4,
                    "agreement": "full",
                    "analysis": "第二分析单元模型认为已覆盖",
                },
            ],
        )
        # Group 2 points to a model-disallowed attachment => unverified gap.
        self.assertTrue(any(
            unit.has_effect and unit.reference_context.get("critical_unresolved") is not None
            for unit in fixture.units
        ))
        self.assertTrue(any(
            any(g["code"] == "MODEL_DISALLOWED" for g in
                u.reference_context.get("model", {}).get("gaps", []))
            for u in fixture.units
        ))
        merged = run_aggregate(fixture)
        self.assertEqual(len(merged.consensus_out.results), 1)
        consensus = merged.consensus_out.results[0]
        self.assertEqual(consensus.final_coverage_status, "inconsistent")
        self.assertIn("已证实 Period", consensus.final_analysis)
        self.assertIn("未核实", consensus.final_analysis)
        self.assertIn("MODEL_DISALLOWED", consensus.final_analysis)
        self.assertEqual(len(consensus.inconsistent_attributes), 1)
        self.assertEqual(consensus.inconsistent_attributes[0].attribute, "Period")
        note = merged.reference_notes_by_req["main:0"]
        self.assertIn("MODEL_DISALLOWED", note["gap_codes"])
        self.assertIn("CONFIRMED_DIFFERENCE", note["reasons"])

    def test_no_diff_with_critical_gap_or_missing_rows_is_needs_review_not_covered(self):
        # Pure gate priority: no confirmed evidence must prioritize conflict>missing>ambiguous>unsupported.
        gap_ctx = {
            "status": "partial",
            "critical_unresolved": True,
            "model": {
                "normative": [],
                "auxiliary": [],
                "gaps": [
                    {"code": "UNSUPPORTED", "role": "normative"},
                    {"code": "AMBIGUOUS", "role": "normative"},
                    {"code": "MISSING", "role": "normative"},
                    {"code": "CONFLICT", "role": "normative"},
                ],
            },
            "coverage": {"complete": True, "expected_rows": 1, "processed_rows": 1},
        }
        status, reasons = aggregate.merge_final_status(
            ["covered"], [gap_ctx], gap_ctx["coverage"]
        )
        self.assertEqual(status, "needs_review")
        self.assertIn("PARTIAL", reasons)
        self.assertLess(reasons.index("CONFLICT"), reasons.index("MISSING"))
        self.assertLess(reasons.index("MISSING"), reasons.index("AMBIGUOUS"))
        self.assertLess(reasons.index("AMBIGUOUS"), reasons.index("UNSUPPORTED"))

        # A partial+critical normative-unresolved result is never covered.
        partial_ctx = {
            "status": "partial",
            "critical_unresolved": True,
            "model": {"gaps": [{"code": "PARTIAL", "role": "normative"}]},
            "coverage": {"complete": True},
        }
        self.assertEqual(
            aggregate.merge_final_status(["covered"], [partial_ctx], None)[0],
            "needs_review",
        )

        # Missing expected rows in the coverage ledger block covered even if consensus says covered.
        hlr_out = make_hlr_output()
        result = make_one_result("HLR-001", 0)
        result["expected_row_keys"] = ["att-0/Sheet1/999"]
        resolution = make_resolution([result])
        fixture = build_fixture(hlr_out, resolution)
        unit = fixture.units[0]
        self.assertFalse(unit.coverage_state["complete"])
        self.assertIn("MISSING_ROWS", unit.coverage_state["gap_codes"])
        merged = run_aggregate(fixture)
        self.assertEqual(
            merged.consensus_out.results[0].final_coverage_status, "needs_review"
        )
        note = merged.reference_notes_by_req["main:0"]
        self.assertIn("MISSING_ROWS", note["gap_codes"])

    def test_all_units_covered_and_complete_scope_is_covered(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_one_result("HLR-001", 0)])
        fixture = build_fixture(hlr_out, resolution)
        unit = fixture.units[0]
        self.assertTrue(unit.reference_context["coverage"]["complete"])
        self.assertEqual(
            aggregate.merge_final_status(
                ["covered"], [unit.reference_context], unit.reference_context["coverage"]
            ),
            ("covered", []),
        )
        merged = run_aggregate(fixture)
        consensus = merged.consensus_out.results[0]
        self.assertEqual(consensus.final_coverage_status, "covered")
        self.assertEqual(merged.reference_notes_by_req["main:0"]["gap_codes"], [])
        self.assertEqual(merged.reference_notes_by_req["main:0"]["status"], "covered")

    def test_status_none_with_explanatory_refs_not_treated_as_no_reference_and_does_not_block_covered(self):
        hlr_out = make_hlr_output()
        result = make_one_result("HLR-001", 0)
        result["status"] = "none"
        result["critical_unresolved"] = False
        result["refs"] = [
            {
                "ref_id": "R1",
                "role": "explanatory",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "evidence_ids": ["E1"],
            },
            {
                "ref_id": "R2",
                "role": "referential",
                "status": "resolved",
                "scope": [],
                "reason_code": "RESOLVED",
                "evidence_ids": ["E1"],
            },
        ]
        resolution = make_resolution([result])
        fixture = build_fixture(hlr_out, resolution)
        unit = fixture.units[0]
        self.assertTrue(unit.has_effect)
        self.assertEqual(unit.reference_context["status"], "none")
        self.assertFalse(unit.reference_context["critical_unresolved"])
        self.assertTrue(unit.reference_context["model"]["auxiliary"])
        section = prompt_section.render_reference_prompt_section(
            unit.reference_context
        )
        self.assertIn("## 引用证据约束与未决项", section)
        self.assertIn("辅助说明（非强制）", section)
        self.assertIn("参考性引用不参与强制比较", section)
        self.assertNotIn("设备数据字典", section)
        self.assertNotIn("Sheet1", section)
        merged = run_aggregate(fixture)
        self.assertEqual(
            merged.consensus_out.results[0].final_coverage_status, "covered"
        )
        self.assertEqual(
            prompt_section.review_context_by_case_id(merged.cases),
            {"REV-0001": unit.reference_context},
        )

    def test_explanatory_or_referential_unresolved_does_not_set_critical_unresolved(self):
        hlr_out = make_hlr_output()
        result = make_one_result("HLR-001", 0)
        result["status"] = "resolved"
        result["critical_unresolved"] = False
        result["refs"] = [
            result["refs"][0],
            {
                "ref_id": "R2",
                "role": "explanatory",
                "status": "ambiguous",
                "reason_code": "AMBIGUOUS",
                "evidence_ids": [],
            },
            {
                "ref_id": "R3",
                "role": "referential",
                "status": "missing",
                "reason_code": "MISSING",
                "evidence_ids": [],
            },
        ]
        resolution = make_resolution([result])
        fixture = build_fixture(hlr_out, resolution)
        ctx = fixture.units[0].reference_context
        self.assertFalse(ctx["critical_unresolved"])
        roles = {(g["code"], g["role"]) for g in ctx["model"]["gaps"]}
        self.assertIn(("AMBIGUOUS", "explanatory"), roles)
        self.assertIn(("MISSING", "referential"), roles)
        self.assertEqual(
            aggregate.merge_final_status(["covered"], [ctx], ctx["coverage"]),
            ("covered", []),
        )
        merged = run_aggregate(fixture)
        self.assertEqual(
            merged.consensus_out.results[0].final_coverage_status, "covered"
        )

        # A normative unresolved ref does set critical_unresolved and blocks covered.
        bad = make_one_result("HLR-001", 0)
        bad["status"] = "missing"
        bad["critical_unresolved"] = True
        bad["refs"][0]["status"] = "missing"
        bad["refs"][0]["reason_code"] = "MISSING"
        bad["evidence"] = []
        bad["expected_row_keys"] = []
        bad["groups"] = []
        bad_fixture = build_fixture(hlr_out, make_resolution([bad]))
        bad_ctx = bad_fixture.units[0].reference_context
        self.assertTrue(bad_ctx["critical_unresolved"])
        self.assertEqual(
            aggregate.merge_final_status(["covered"], [bad_ctx], None)[0],
            "needs_review",
        )

    def test_consensus_cannot_mask_gap_or_model_disallowed_evidence(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution(
            [make_one_result("HLR-001", 0, doc_id="att-1")]
        )
        attachments = [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx", model=False, report=False),
        ]
        fixture = build_fixture(
            hlr_out, resolution, attachments=attachments,
            consensus_specs=[{"status": "covered", "star": 5, "agreement": "full"}],
        )
        ctx = fixture.units[0].reference_context
        self.assertTrue(
            any(g["code"] == "MODEL_DISALLOWED" for g in ctx["model"]["gaps"])
        )
        merged = run_aggregate(fixture)
        consensus = merged.consensus_out.results[0]
        self.assertEqual(consensus.final_coverage_status, "needs_review")
        self.assertIn("MODEL_DISALLOWED", consensus.final_analysis)
        self.assertIn("MODEL_DISALLOWED", merged.reference_notes_by_req["main:0"]["gap_codes"])
        for provider in PROVIDERS:
            pj = consensus.model_results[provider]
            self.assertEqual(pj["coverage_status"], "needs_review")
            self.assertEqual(merged.multi_out.results[0].judgments[provider]["coverage_status"], "needs_review")
            self.assertNotEqual(pj["coverage_status"], "covered")

    def test_no_match_stays_unmatched_without_any_judge_result(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_one_result("HLR-001", 0)])
        fixture = build_fixture(
            hlr_out, resolution, match_types=["无匹配"],
        )
        self.assertEqual(len(fixture.cases), 0)
        merged = run_aggregate(fixture)
        self.assertEqual(len(merged.match_output.results), 1)
        row = merged.match_output.results[0]
        self.assertEqual(row.match_type, "无匹配")
        self.assertEqual(row.matched_profile_keys, [])
        self.assertEqual(merged.cases, [])
        self.assertEqual(merged.multi_out.results, [])
        self.assertEqual(merged.consensus_out.results, [])
        self.assertEqual(merged.match_output.stats["hlr_无匹配"], 1)
        self.assertEqual(merged.match_output.stats["hlr_total"], 1)
        self.assertEqual(merged.statistics["final_status_counts"]["unmatched"], 1)
        note = merged.reference_notes_by_req["main:0"]
        self.assertEqual(note["status"], "unmatched")
        self.assertIn("UNMATCHED_UNIT", note["gap_codes"])
        self.assertNotIn("REV-", json.dumps(note, ensure_ascii=False))

    def test_mixed_matched_and_unmatched_requirement_never_reports_covered(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_two_group_result(0, "HLR-001")])
        fixture = build_fixture(
            hlr_out,
            resolution,
            match_types=["已匹配", "无匹配"],
        )
        merged = run_aggregate(fixture)
        self.assertEqual(len(merged.match_output.results), 1)
        self.assertEqual(merged.match_output.results[0].match_type, "待确定")
        self.assertEqual(len(merged.cases), 1)
        self.assertEqual(len(merged.consensus_out.results), 1)
        consensus = merged.consensus_out.results[0]
        self.assertEqual(consensus.final_coverage_status, "needs_review")
        self.assertIn("UNMATCHED_UNIT", consensus.final_analysis)
        for provider in PROVIDERS:
            self.assertEqual(
                consensus.model_results[provider]["coverage_status"],
                "needs_review",
            )
        note = merged.reference_notes_by_req["main:0"]
        self.assertIn("UNMATCHED_UNIT", note["gap_codes"])
        self.assertEqual(merged.statistics["final_status_counts"]["needs_review"], 1)
        self.assertEqual(merged.statistics["final_status_counts"]["covered"], 0)

    def test_multi_group_merges_to_single_case_with_min_star_and_preserves_review_review_and_degradation(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_two_group_result(0, "HLR-001")])
        fixture = build_fixture(
            hlr_out,
            resolution,
            provider_statuses=[
                {p: "covered" for p in PROVIDERS},
                {"deepseek": "inconsistent", "minimax": "error", "qwen": "error"},
            ],
            consensus_specs=[
                {
                    "status": "covered",
                    "star": 5,
                    "agreement": "full",
                    "confidence": 0.9,
                    "analysis": "单元1已覆盖分析",
                    "attrs": [
                        {
                            "attribute": "Direction",
                            "detail": "方向应为发送",
                            "providers": ["deepseek"],
                        }
                    ],
                },
                {
                    "status": "inconsistent",
                    "star": 1,
                    "agreement": "single_source",
                    "confidence": 0.4,
                    "analysis": "单元2已证实差异分析",
                    "attrs": [
                        {
                            "attribute": "Direction",
                            "detail": "方向应为发送",
                            "providers": ["minimax"],
                        }
                    ],
                },
            ],
        )
        self.assertEqual(len(fixture.cases), 2)
        ctx = DegradationContext(config=DegradationConfig())
        merged = run_aggregate(fixture, degradation_ctx=ctx)
        self.assertEqual(len(merged.cases), 1)
        self.assertEqual(merged.cases[0].case_id, "REV-0001")
        self.assertEqual(len(merged.multi_out.results), 1)
        self.assertEqual(merged.multi_out.results[0].case_id, "REV-0001")
        self.assertEqual(len(merged.consensus_out.results), 1)
        consensus = merged.consensus_out.results[0]
        self.assertEqual(consensus.case_id, "REV-0001")
        self.assertEqual(consensus.final_coverage_status, "inconsistent")
        self.assertEqual(consensus.star_rating, 1)
        self.assertEqual(consensus.agreement_level, "single_source")
        self.assertEqual(len(consensus.inconsistent_attributes), 1)
        self.assertEqual(
            set(consensus.inconsistent_attributes[0].providers),
            {"deepseek", "minimax"},
        )
        self.assertIn("单元1已覆盖分析", consensus.final_analysis)
        self.assertIn("单元2已证实差异分析", consensus.final_analysis)
        self.assertLessEqual(consensus.confidence, 0.4)
        self.assertEqual(
            consensus.model_results["deepseek"]["coverage_status"],
            "inconsistent",
        )
        self.assertEqual(
            consensus.model_results["minimax"]["coverage_status"],
            "needs_review",
        )
        self.assertEqual(consensus.model_results["minimax"]["error_type"], "TIMEOUT")
        self.assertEqual(
            consensus.model_results["qwen"]["coverage_status"],
            "needs_review",
        )
        self.assertEqual(consensus.model_results["qwen"]["error_type"], "TIMEOUT")
        self.assertEqual(consensus.model_results, merged.multi_out.results[0].judgments)
        note = merged.reference_notes_by_req["main:0"]
        self.assertEqual(note["status"], "inconsistent")

    def test_single_model_view_matches_final_gate(self):
        # Clean complete scope: consensus and every provider view are covered.
        hlr_out = make_hlr_output()
        clean_res = make_resolution([make_two_group_result(0, "HLR-001")])
        clean = build_fixture(hlr_out, clean_res)
        merged_clean = run_aggregate(clean)
        self.assertEqual(
            merged_clean.consensus_out.results[0].final_coverage_status, "covered"
        )
        for provider in PROVIDERS:
            self.assertEqual(
                merged_clean.consensus_out.results[0].model_results[provider]["coverage_status"],
                "covered",
            )
            self.assertEqual(
                merged_clean.multi_out.results[0].judgments[provider]["coverage_status"],
                "covered",
            )

        # Reference gap: consensus cannot mask it and neither can any provider view.
        gap_res = make_resolution(
            [make_one_result("HLR-001", 0, doc_id="att-1")]
        )
        gap_attachments = [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx", model=False, report=False),
        ]
        gap = build_fixture(hlr_out, gap_res, attachments=gap_attachments)
        merged_gap = run_aggregate(gap)
        self.assertEqual(
            merged_gap.consensus_out.results[0].final_coverage_status,
            "needs_review",
        )
        for provider in PROVIDERS:
            self.assertEqual(
                merged_gap.consensus_out.results[0].model_results[provider]["coverage_status"],
                "needs_review",
            )

        # Provider error is retained, never upgraded to covered.
        err_res = make_resolution([make_one_result("HLR-001", 0)])
        err = build_fixture(
            hlr_out,
            err_res,
            provider_statuses=[
                {"deepseek": "covered", "minimax": "error", "qwen": "covered"}
            ],
            consensus_specs=[{"status": "covered", "star": 5, "agreement": "full"}],
        )
        merged_err = run_aggregate(err)
        self.assertEqual(
            merged_err.consensus_out.results[0].final_coverage_status,
            "needs_review",
        )
        for provider in PROVIDERS:
            view = merged_err.consensus_out.results[0].model_results[provider]
            self.assertEqual(view["coverage_status"], "needs_review")
        self.assertEqual(
            merged_err.consensus_out.results[0].model_results["minimax"]["error_type"],
            "TIMEOUT",
        )

    def test_review_prompt_changes_only_with_reference_context_and_cache_key_invalidates(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_one_result("HLR-001", 0)])
        fixture = build_fixture(hlr_out, resolution)
        mr = fixture.multi.results[0]
        ctx = fixture.units[0].reference_context
        # Put restricted report-only text in the context; the safe section must ignore it.
        fake_ctx = copy.deepcopy(ctx)
        fake_ctx["report"] = {
            "normative": [
                {
                    "attribute": "SecretAttr",
                    "raw_value": "RESTRICTED_VALUE_123",
                    "unit": "",
                    "source": {"name": "绝密文件.xlsx", "sheet": "秘密Sheet"},
                }
            ],
            "sources": [{"name": "绝密文件.xlsx", "sheet": "秘密Sheet"}],
            "gaps": [],
        }
        plain_prompt = review_agent._build_review_user_prompt(mr)
        ctx_prompt = review_agent._build_review_user_prompt(mr, reference_context=fake_ctx)
        self.assertEqual(
            review_agent._build_review_user_prompt(mr, reference_context=None),
            plain_prompt,
        )
        self.assertNotEqual(plain_prompt, ctx_prompt)
        self.assertIn("## 引用证据约束与未决项", ctx_prompt)
        self.assertIn("Period=100 ms", ctx_prompt)
        self.assertNotIn("RESTRICTED_VALUE_123", ctx_prompt)
        self.assertNotIn("绝密文件", ctx_prompt)
        self.assertNotIn("秘密Sheet", ctx_prompt)

        cache = _RecordingCache()
        with mock.patch.object(review_agent, "get_llm", return_value=_ReviewLLM()):
            review_agent.review_judgments([mr], cache=cache, case_concurrency=1)
            review_agent.review_judgments(
                [mr], cache=cache, case_concurrency=1,
                reference_context_by_case_id={},
            )
            review_agent.review_judgments(
                [mr], cache=cache, case_concurrency=1,
                reference_context_by_case_id={mr.case_id: fake_ctx},
            )
        self.assertEqual(len(cache.put_keys), 2)
        key_no_ctx = cache.put_keys[0]
        key_ctx = cache.put_keys[1]
        self.assertNotEqual(key_no_ctx, key_ctx)
        self.assertEqual(cache.get_keys[0], key_no_ctx)
        self.assertEqual(cache.get_keys[1], key_no_ctx)
        self.assertEqual(cache.get_keys[2], key_ctx)

        # Re-review and judge prompts also append the shared safe section only with context.
        case = fixture.cases[0]
        plain_case = case.model_copy(deep=True)
        plain_case.hlr_requirement.pop("reference_context", None)
        case_with_ctx = case.model_copy(deep=True)
        case_with_ctx.hlr_requirement["reference_context"] = copy.deepcopy(fake_ctx)
        self.assertNotEqual(
            semantic_judge._build_reverse_user_prompt(plain_case),
            semantic_judge._build_reverse_user_prompt(case_with_ctx),
        )
        self.assertIn(
            "## 引用证据约束与未决项",
            semantic_judge._build_reverse_user_prompt(case_with_ctx),
        )
        self.assertNotIn(
            "RESTRICTED_VALUE_123",
            semantic_judge._build_reverse_user_prompt(case_with_ctx),
        )
        self.assertNotIn(
            "## 引用证据约束与未决项",
            re_review._build_re_review_user_prompt(
                plain_case, {"coverage_status": "covered"}, []
            ),
        )
        self.assertIn(
            "## 引用证据约束与未决项",
            re_review._build_re_review_user_prompt(
                case_with_ctx, {"coverage_status": "covered"}, []
            ),
        )


if __name__ == "__main__":
    unittest.main()

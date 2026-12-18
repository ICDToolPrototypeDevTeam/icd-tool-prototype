# -*- coding: utf-8 -*-
"""B-P0-4: hidden internal keys, analysis units, cache context and Step 2-3 wiring."""
from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.v4.matching import hlr_classifier, hlr_labeler, reverse_case_builder, reverse_matcher
from app.v4.matching.hlr_labeler import _build_label_prompt
from app.v4.models import (
    EoICDOutput,
    HLRCoverageResult,
    HLRLabel,
    HLRRequirement,
    HLROutput,
    ReverseMatchOutput,
)
from app.v4.profiles.base import MatcherEnhancementConfig
from app.v4.refine import block_filter, runner as refine_runner
from app.v4.reference_integration import keys, resolution, units
from app.v4.reference_integration.options import normalize_reference_options

C04_CONTENT = "软件应按 DD 文件中 A 通道设备状态的周期发送 DEV_STATUS。"
C04_GROUP_ID = "main:0/g1"
C04_ROW = "att-0/状态发送/18"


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
            requirement_id="HLR-017",
            content=C04_CONTENT,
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


def make_c04_resolution(**overrides) -> dict:
    result = {
        "req_key": "main:0",
        "hlr_id": "HLR-017",
        "status": "resolved",
        "critical_unresolved": False,
        "refs": [
            {
                "ref_id": "R1",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "reason": "按 V1.0 的 D18=999 人工备注（自由文本不得外传）",
                "evidence_ids": ["E1"],
                "candidates": [{"doc_id": "att-0", "evidence_ids": ["E1"]}],
            }
        ],
        "expected_row_keys": [C04_ROW],
        "evidence": [
            {
                "evidence_id": "E1",
                "ref_id": "R1",
                "row_key": C04_ROW,
                "identity": {"signal": "DEV_STATUS", "channel": "A", "direction": "发送"},
                "chain": [
                    {
                        "doc_id": "att-0",
                        "sheet": "状态发送",
                        "range": "C18",
                        "header": "C17",
                    }
                ],
                "assertions": [
                    {
                        "attribute": "Period",
                        "raw_value": "100",
                        "unit": "ms",
                        "locator": {
                            "doc_id": "att-0",
                            "sheet": "状态发送",
                            "range": "C18",
                            "header": "C17",
                        },
                    }
                ],
            }
        ],
        "groups": [
            {
                "group_id": C04_GROUP_ID,
                "row_keys": [C04_ROW],
                "evidence_ids": ["E1"],
                "match_text": "A 通道 发送 DEV_STATUS 周期 100 ms",
            }
        ],
    }
    result.update(overrides)
    return result


def make_resolution(results: list[dict]) -> dict:
    return {"schema_version": "1", "results": results, "warnings": []}


def make_one_result(hlr_id: str, index: int, **overrides) -> dict:
    row_key = f"att-0/Sheet1/{index + 1}"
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
                "scope": ["Attr"],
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
                "chain": [{"doc_id": "att-0", "sheet": "Sheet1", "range": f"C{index + 1}"}],
                "assertions": [
                    {
                        "attribute": "Attr",
                        "raw_value": str(100 + index),
                        "unit": "ms",
                        "locator": {
                            "doc_id": "att-0",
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
                "match_text": f"clue-{index}",
            }
        ],
    }
    result.update(overrides)
    return result


def build_units(hlr_out: HLROutput, resolution_doc: dict, attachments=None,
                permissions=None, options=None) -> list[units.ReferenceUnit]:
    return units.build_reference_units(
        baseline_hlr_out=hlr_out,
        resolution=resolution_doc,
        bundle=make_bundle(hlr_out),
        options=options or normalize_reference_options({"enabled": True}),
        attachments=attachments if attachments is not None else [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx"),
        ],
        permissions=permissions,
    )


class _FakeLLM:
    model = "fake-model"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def chat(self, *, messages, temperature, max_tokens, max_retries):
        user = messages[-1]["content"]
        self.prompts.append(user)
        return {
            "content": json.dumps(
                {
                    "bus_types": [],
                    "labels": [],
                    "devices": [],
                    "signal_keywords": ["DEV_STATUS"],
                    "attr_categories": [],
                    "direction_keywords": ["发送"],
                },
                ensure_ascii=False,
            )
        }


class UnitsKeysTests(unittest.TestCase):
    def test_none_or_no_effect_keeps_original_requirement_object_prompt_and_labels_unchanged(self):
        hlr_out = make_hlr_output()
        original = hlr_out.requirements[0]
        before = original.model_dump_json()
        res = make_resolution(
            [
                {
                    "req_key": "main:0",
                    "hlr_id": "HLR-017",
                    "status": "none",
                    "critical_unresolved": False,
                    "refs": [],
                    "expected_row_keys": [],
                    "evidence": [],
                    "groups": [],
                }
            ]
        )
        result = build_units(hlr_out, res)
        self.assertEqual(len(result), 1)
        unit = result[0]
        self.assertFalse(unit.has_effect)
        self.assertIs(unit.requirement, original)
        self.assertEqual(unit.reference_context, {})
        self.assertEqual(unit.expected_row_keys, [])
        self.assertEqual(original.model_dump_json(), before)
        dumped = json.loads(before)
        for forbidden in ("internal_key", "match_content", "reference_context"):
            self.assertNotIn(forbidden, dumped)
        self.assertEqual(keys.req_internal_key(original), "HLR-017")
        self.assertEqual(keys.analysis_text(original), C04_CONTENT)
        self.assertEqual(keys.display_text(original), C04_CONTENT)
        self.assertEqual(keys.get_runtime_context(original), {})
        self.assertEqual(
            _build_label_prompt(original),
            f"需求ID: HLR-017\n需求正文: {C04_CONTENT}",
        )
        self.assertEqual(original.internal_key, "")
        self.assertEqual(original.match_content, "")
        self.assertEqual(original.reference_context, {})

        # Direct construction of a serialized result has no runtime keys.
        cov = HLRCoverageResult(
            hlr_id="HLR-017",
            hlr_content=C04_CONTENT,
            internal_key="hidden-key",
        )
        self.assertNotIn("internal_key", json.loads(cov.model_dump_json()))

    def test_duplicate_hlr_ids_get_unique_unit_keys_and_do_not_overwrite(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-001", content="需求甲：发送 DEV_STATUS。"),
            HLRRequirement(requirement_id="HLR-001", content="需求乙：接收 DEV_STATUS。"),
        ]
        hlr_out = make_hlr_output(reqs)
        res = make_resolution(
            [make_one_result("HLR-001", 0), make_one_result("HLR-001", 1)]
        )
        result = build_units(hlr_out, res)
        self.assertEqual(len(result), 2)
        self.assertNotEqual(result[0].unit_key, result[1].unit_key)
        self.assertEqual([u.req_key for u in result], ["main:0", "main:1"])
        self.assertEqual([u.hlr_id for u in result], ["HLR-001", "HLR-001"])
        self.assertIsNot(result[0].requirement, result[1].requirement)
        self.assertEqual(result[0].requirement.internal_key, result[0].unit_key)
        self.assertEqual(result[1].requirement.internal_key, result[1].unit_key)
        # Original baseline objects are untouched.
        self.assertEqual([r.internal_key for r in hlr_out.requirements], ["", ""])

        # Labels keyed by internal key must not overwrite each other.
        labels = {
            result[0].unit_key: HLRLabel(
                hlr_id="HLR-001", signal_keywords=["FIRST"], enriched_text="FIRST"
            ),
            result[1].unit_key: HLRLabel(
                hlr_id="HLR-001", signal_keywords=["SECOND"], enriched_text="SECOND"
            ),
        }
        enriched = hlr_classifier.enrich_all_labels(
            [u.requirement for u in result], labels
        )
        self.assertEqual(len(enriched), 2)
        self.assertEqual(enriched[result[0].unit_key].signal_keywords[0], "FIRST")
        self.assertEqual(enriched[result[1].unit_key].signal_keywords[0], "SECOND")
        self.assertIn("Attr=100 ms", keys.analysis_text(result[0].requirement))
        self.assertIn("Attr=101 ms", keys.analysis_text(result[1].requirement))
        self.assertNotIn("Attr=101 ms", keys.analysis_text(result[0].requirement))

        # Matcher results are keyed/restored by unit key, preserving original IDs.
        match_out = reverse_matcher.match_reverse(
            [u.requirement for u in result], labels, []
        )
        self.assertEqual(len(match_out.results), 2)
        self.assertEqual(
            [r.internal_key for r in match_out.results],
            [result[0].unit_key, result[1].unit_key],
        )
        self.assertEqual([r.hlr_id for r in match_out.results], ["HLR-001", "HLR-001"])
        self.assertEqual(
            [r.hlr_content for r in match_out.results],
            [reqs[0].content, reqs[1].content],
        )

        # Fallback labeler without any backend still returns one entry per unit key.
        with mock.patch.object(
            hlr_labeler, "get_llm", side_effect=RuntimeError("no backend")
        ):
            fallback = hlr_labeler.label_hlrs([u.requirement for u in result])
        self.assertEqual(set(fallback), {result[0].unit_key, result[1].unit_key})

    def test_group_units_use_match_text_only_in_match_copy_and_preserve_original_content(self):
        hlr_out = make_hlr_output()
        res = make_resolution([make_c04_resolution()])
        result = build_units(hlr_out, res)
        self.assertEqual(len(result), 1)
        unit = result[0]
        self.assertTrue(unit.has_effect)
        self.assertEqual(unit.group_id, C04_GROUP_ID)
        token = hashlib.sha256(C04_GROUP_ID.encode("utf-8")).hexdigest()[:12]
        expected_key = f"main:0|g:{token}|s:0"
        self.assertEqual(unit.unit_key, expected_key)
        self.assertEqual(unit.requirement.internal_key, expected_key)
        self.assertEqual(unit.req_key, "main:0")
        self.assertEqual(unit.hlr_id, "HLR-017")
        self.assertEqual(unit.ordinal, 0)
        self.assertIsNot(unit.requirement, hlr_out.requirements[0])
        # Original content and legacy serialized shape never change.
        self.assertEqual(unit.requirement.content, C04_CONTENT)
        self.assertEqual(hlr_out.requirements[0].content, C04_CONTENT)
        self.assertEqual(
            unit.requirement.model_dump_json(),
            hlr_out.requirements[0].model_dump_json(),
        )
        match_copy = keys.analysis_text(unit.requirement)
        self.assertEqual(keys.display_text(unit.requirement), C04_CONTENT)
        self.assertIn("Period=100 ms", match_copy)
        self.assertIn("A 通道 发送 DEV_STATUS 周期 100 ms", match_copy)
        self.assertTrue(match_copy.startswith(C04_CONTENT))
        for forbidden in ("D18", "999", "V1.0", "自由文本"):
            self.assertNotIn(forbidden, match_copy)

        context_text = json.dumps(unit.reference_context, ensure_ascii=False)
        self.assertNotIn("A 通道 发送 DEV_STATUS 周期 100 ms", context_text)
        self.assertNotIn("D18", context_text)
        self.assertNotIn("999", context_text)
        self.assertNotIn("自由文本", context_text)
        model_view = unit.reference_context["model"]
        report_view = unit.reference_context["report"]
        self.assertEqual(
            model_view["normative"],
            [{"attribute": "Period", "value": "100", "unit": "ms"}],
        )
        self.assertNotIn("设备数据字典_V2.1.xlsx", json.dumps(model_view, ensure_ascii=False))
        self.assertNotIn("状态发送", json.dumps(model_view, ensure_ascii=False))
        self.assertEqual(report_view["normative"][0]["attribute"], "Period")
        self.assertEqual(report_view["normative"][0]["raw_value"], "100")
        self.assertEqual(report_view["normative"][0]["unit"], "ms")
        source = report_view["normative"][0]["source"]
        self.assertEqual(source["name"], "设备数据字典_V2.1.xlsx")
        self.assertEqual(source["sheet"], "状态发送")
        self.assertEqual(source["range"], "C18")
        self.assertEqual(source["header"], "C17")

        # label prompt uses analysis text and preserves original requirement_id.
        prompt = _build_label_prompt(unit.requirement)
        self.assertIn("需求ID: HLR-017", prompt)
        self.assertIn("Period=100 ms", prompt)
        self.assertNotIn("D18", prompt)

        # Cases keep original content and attach the runtime context separately.
        match_out = ReverseMatchOutput(
            total_hlr=1,
            total_eoicd_profiles=0,
            stats={},
            results=[
                HLRCoverageResult(
                    hlr_id="HLR-017",
                    hlr_content=C04_CONTENT,
                    internal_key=unit.unit_key,
                    match_type="待确定",
                )
            ],
        )
        cases = reverse_case_builder.build_reverse_cases(
            match_out,
            {},
            reference_contexts={unit.unit_key: unit.reference_context},
        )
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].hlr_requirement["content"], C04_CONTENT)
        self.assertEqual(
            cases[0].hlr_requirement["reference_context"], unit.reference_context
        )

    def test_physical_row_key_shared_by_multiple_requirements_not_duplicate_and_duplicate_row_key_blocks_covered(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-001", content="需求甲。"),
            HLRRequirement(requirement_id="HLR-002", content="需求乙。"),
        ]
        hlr_out = make_hlr_output(reqs)
        shared_row = "att-0/状态发送/18"
        r0 = make_one_result("HLR-001", 0, expected_row_keys=[shared_row])
        r0["evidence"][0]["row_key"] = shared_row
        r0["evidence"][0]["assertions"][0]["locator"]["range"] = "C18"
        r0["groups"][0]["row_keys"] = [shared_row]
        r1 = make_one_result("HLR-002", 1, expected_row_keys=[shared_row])
        r1["evidence"][0]["row_key"] = shared_row
        r1["evidence"][0]["assertions"][0]["locator"]["range"] = "C18"
        r1["groups"][0]["row_keys"] = [shared_row]
        result = build_units(hlr_out, make_resolution([r0, r1]))
        self.assertEqual(len(result), 2)
        for unit in result:
            ledger = unit.coverage_state
            self.assertEqual(ledger["expected_rows"], 1)
            self.assertEqual(ledger["processed_rows"], 1)
            self.assertEqual(ledger["unmatched_rows"], 0)
            self.assertEqual(ledger["duplicate_row_keys"], 0)
            self.assertEqual(ledger["duplicate_rows"], 0)
            self.assertTrue(ledger["complete"])
            self.assertNotIn("DUPLICATE_ROW_KEY", ledger["gap_codes"])
            self.assertFalse(unit.reference_context["critical_unresolved"])

        # Duplicate physical row_key inside one requirement blocks covered.
        single_out = make_hlr_output([reqs[0]])
        dup = make_one_result("HLR-001", 0, expected_row_keys=[C04_ROW, C04_ROW])
        dup_unit = build_units(single_out, make_resolution([dup]))[0]
        self.assertGreaterEqual(dup_unit.coverage_state["duplicate_row_keys"], 1)
        self.assertFalse(dup_unit.coverage_state["complete"])
        self.assertIn("DUPLICATE_ROW_KEY", dup_unit.coverage_state["gap_codes"])
        self.assertTrue(dup_unit.reference_context["critical_unresolved"])
        self.assertIn("DUPLICATE_ROW_KEY", dup_unit.reference_context["gap_codes"])

        # A's logical duplicate_rows marker is tracked separately from row_key dup.
        logical = make_one_result(
            "HLR-001", 0, duplicate_rows=["att-0/状态发送/18"]
        )
        logical_unit = build_units(single_out, make_resolution([logical]))[0]
        self.assertEqual(logical_unit.coverage_state["duplicate_rows"], 1)
        self.assertEqual(logical_unit.coverage_state["duplicate_row_keys"], 0)
        self.assertFalse(logical_unit.coverage_state["complete"])
        self.assertIn("DUPLICATE_ROWS", logical_unit.coverage_state["gap_codes"])
        self.assertTrue(logical_unit.reference_context["critical_unresolved"])

    def test_internal_channel_filter_uses_original_content_when_evidence_adds_background_word(self):
        hlr_out = make_hlr_output(
            [
                HLRRequirement(
                    requirement_id="HLR-020",
                    content="软件应处理设备状态数据。",
                )
            ]
        )
        res = make_c04_resolution()
        res["hlr_id"] = "HLR-020"
        res["evidence"][0]["assertions"][0]["attribute"] = "Context"
        res["evidence"][0]["assertions"][0]["raw_value"] = "邻通道、对侧通道 接收"
        res["evidence"][0]["assertions"][0]["unit"] = ""
        res["groups"][0]["match_text"] = "邻通道、对侧通道 接收 状态"
        unit = build_units(hlr_out, make_resolution([res]))[0]
        analysis = keys.analysis_text(unit.requirement)
        display = keys.display_text(unit.requirement)
        self.assertIn("邻通道、对侧通道", analysis)
        self.assertNotIn("邻通道", display)
        cfg = MatcherEnhancementConfig(
            enable_internal_channel_detection=True,
            internal_channel_terms=("邻通道", "对侧通道", "对邻通道"),
            internal_channel_min_terms=2,
            internal_channel_data_path_pattern=r"(?:A429\s*)?(?:接收|收到|发送|解析|写入)",
        )
        profile = type("P", (), {"matcher": cfg})()
        label = HLRLabel(hlr_id="HLR-020")
        out = reverse_matcher.match_reverse(
            [unit.requirement], {unit.unit_key: label}, [], profile=profile
        )
        self.assertEqual(len(out.results), 1)
        result = out.results[0]
        self.assertFalse(result.match_evidence.get("internal_channel", False))
        self.assertEqual(result.hlr_content, "软件应处理设备状态数据。")
        self.assertEqual(result.internal_key, unit.unit_key)

    def test_label_cache_context_digest_mismatch_relabels_and_old_off_path_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            effect_req = HLRRequirement(
                requirement_id="HLR-017",
                content=C04_CONTENT,
                internal_key="main:0|g:abc|s:0",
                match_content=C04_CONTENT + "\n[已确认引用约束] Period=100 ms",
            )
            cache_path = tmp_path / "hlr_labels.json"
            cache_path.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-01-01T00:00:00+00:00",
                        "total_labeled": 1,
                        "labels": {
                            effect_req.internal_key: {
                                "hlr_id": "HLR-017",
                                "signal_keywords": ["OLD"],
                            }
                        },
                        "cache_context_digest": "old-digest",
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            llm = _FakeLLM()
            with mock.patch.object(hlr_labeler, "get_llm", return_value=llm), mock.patch.object(
                hlr_labeler, "_throttle_seconds", return_value=0.0
            ):
                labels = hlr_labeler.label_hlrs(
                    [effect_req],
                    cache_path=cache_path,
                    cache_context_digest="new-digest",
                )
            self.assertEqual(len(llm.prompts), 1)
            self.assertIn("Period=100 ms", llm.prompts[0])
            self.assertIn("需求ID: HLR-017", llm.prompts[0])
            self.assertEqual(set(labels), {effect_req.internal_key})
            self.assertNotEqual(labels[effect_req.internal_key].signal_keywords, ["OLD"])
            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["cache_context_digest"], "new-digest")
            self.assertIn(effect_req.internal_key, saved["labels"])

            # Matching digest reuses the whole batch without another model call.
            with mock.patch.object(hlr_labeler, "get_llm", return_value=llm), mock.patch.object(
                hlr_labeler, "_throttle_seconds", return_value=0.0
            ):
                reused = hlr_labeler.label_hlrs(
                    [effect_req],
                    cache_path=cache_path,
                    cache_context_digest="new-digest",
                )
            self.assertEqual(len(llm.prompts), 1)
            self.assertEqual(set(reused), {effect_req.internal_key})

            # Missing recorded digest with a supplied digest also forces relabel.
            saved.pop("cache_context_digest")
            cache_path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(hlr_labeler, "get_llm", return_value=llm), mock.patch.object(
                hlr_labeler, "_throttle_seconds", return_value=0.0
            ):
                hlr_labeler.label_hlrs(
                    [effect_req],
                    cache_path=cache_path,
                    cache_context_digest="new-digest",
                )
            self.assertEqual(len(llm.prompts), 2)

            # Old off path: no digest argument -> legacy bytes and keys, no digest written.
            old_req = HLRRequirement(requirement_id="HLR-017", content=C04_CONTENT)
            old_cache = tmp_path / "old_labels.json"
            old_cache.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-01-01T00:00:00+00:00",
                        "total_labeled": 1,
                        "labels": {"HLR-017": {"hlr_id": "HLR-017", "signal_keywords": ["OLD"]}},
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            with mock.patch.object(hlr_labeler, "get_llm", return_value=llm):
                old_loaded = hlr_labeler.label_hlrs([old_req], cache_path=old_cache)
            self.assertEqual(old_loaded, {"HLR-017": HLRLabel(hlr_id="HLR-017", signal_keywords=["OLD"])})
            fresh_cache = tmp_path / "fresh_old_labels.json"
            with mock.patch.object(hlr_labeler, "get_llm", return_value=llm), mock.patch.object(
                hlr_labeler, "_throttle_seconds", return_value=0.0
            ):
                old_fresh = hlr_labeler.label_hlrs([old_req], cache_path=fresh_cache)
            self.assertEqual(set(old_fresh), {"HLR-017"})
            raw = fresh_cache.read_text(encoding="utf-8")
            data = json.loads(raw)
            self.assertEqual(set(data), {"generated_at", "total_labeled", "labels"})
            self.assertEqual(
                raw,
                hlr_labeler.HLRLabelOutput(
                    generated_at=data["generated_at"], total_labeled=1, labels=old_fresh
                ).model_dump_json(indent=2, ensure_ascii=False),
            )

    def test_refine_roundtrip_preserves_internal_key_and_context_and_one_row_per_requirement(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-017", content="需求甲：发送 DEV_STATUS。"),
            HLRRequirement(requirement_id="HLR-017", content="需求乙：接收 DEV_STATUS。"),
        ]
        hlr_out = make_hlr_output(reqs)
        res = make_resolution(
            [make_one_result("HLR-017", 0), make_one_result("HLR-017", 1)]
        )
        unit_list = build_units(hlr_out, res)
        keys_list = [u.unit_key for u in unit_list]
        labels = {
            u.unit_key: HLRLabel(
                hlr_id="HLR-017", signal_keywords=[f"KW{i}"]
            )
            for i, u in enumerate(unit_list)
        }
        match_result = ReverseMatchOutput(
            total_hlr=2,
            total_eoicd_profiles=0,
            stats={},
            results=[
                HLRCoverageResult(
                    hlr_id="HLR-017",
                    hlr_content=u.requirement.content,
                    internal_key=u.unit_key,
                    match_type="待确定",
                    matched_profile_keys=[],
                    matched_profile_count=0,
                )
                for u in unit_list
            ],
        )
        contexts = {u.unit_key: u.reference_context for u in unit_list}
        match_texts = {u.unit_key: keys.analysis_text(u.requirement) for u in unit_list}
        eoicd_out = EoICDOutput(
            total_generated=0,
            total_raw=0,
            total_after_dedup=0,
            duplicates_removed=0,
            sheet_statistics={},
            requirements=[],
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            new_match, cases = refine_runner.run_pipeline_refined_stage(
                eoicd_out=eoicd_out,
                hlr_labels=labels,
                match_result=match_result,
                output_dir=out_dir,
                reference_contexts=contexts,
                match_texts=match_texts,
            )
            self.assertEqual(len(new_match.results), 2)
            self.assertEqual(
                [r.internal_key for r in new_match.results], keys_list
            )
            self.assertEqual(
                [r.hlr_id for r in new_match.results], ["HLR-017", "HLR-017"]
            )
            self.assertEqual(
                [r.hlr_content for r in new_match.results],
                [reqs[0].content, reqs[1].content],
            )
            self.assertEqual(len(cases), 2)
            self.assertEqual(
                [c.hlr_requirement["reference_context"] for c in cases],
                [contexts[keys_list[0]], contexts[keys_list[1]]],
            )
            self.assertEqual(
                [c.hlr_requirement["content"] for c in cases],
                [reqs[0].content, reqs[1].content],
            )
            disk = json.loads((out_dir / "reverse_matches.json").read_text(encoding="utf-8"))
            self.assertEqual(len(disk["results"]), 2)
            for row in disk["results"]:
                self.assertNotIn("internal_key", row)
                self.assertNotIn("reference_context", row)
                self.assertNotIn("match_content", row)
            self.assertNotIn("match_text", (out_dir / "reverse_matches.json").read_text(encoding="utf-8"))

        # Direct filter call uses unit-key labels and match copy, keeping original content.
        match_data = json.loads(match_result.model_dump_json(ensure_ascii=False))
        filtered = block_filter.filter_matched_blocks(
            match_data,
            labels,
            block_index={},
            result_keys=keys_list,
            match_texts=match_texts,
        )
        self.assertEqual(len(filtered["results"]), 2)
        self.assertEqual(
            [r.get("internal_key") for r in filtered["results"]], keys_list
        )
        self.assertEqual(
            [r.get("hlr_content") for r in filtered["results"]],
            [reqs[0].content, reqs[1].content],
        )
        # Different unit match copies must not be swapped/overwritten.
        self.assertEqual(filtered["results"][0]["internal_key"], keys_list[0])
        self.assertEqual(filtered["results"][1]["internal_key"], keys_list[1])

    def test_permission_filter_excludes_model_and_report_disallowed_evidence_from_context(self):
        hlr_out = make_hlr_output()
        row_keys = [
            "att-0/S1/1",
            "att-1/S2/2",
            "att-2/S3/3",
            "att-3/S4/4",
        ]
        ev_specs = [
            ("E1", "R1", "att-0", "S1", "C1", "100", "AllowedModelReport.xlsx",
             True, True, True),
            ("E2", "R1", "att-1", "禁用表", "D18", "200", "SecretModel.xlsx",
             True, False, True),
            ("E3", "R1", "att-2", "禁止报告表", "E19", "300", "NoReport.xlsx",
             True, True, False),
            ("E4", "R1", "att-3", "未选表", "F20", "400", "Unselected.xlsx",
             False, False, False),
        ]
        evidence = []
        attachments = [_attrs("att-0", name="AllowedModelReport.xlsx")]
        for ev_id, ref_id, doc_id, sheet, cell, value, name, selected, model, report in ev_specs:
            evidence.append(
                {
                    "evidence_id": ev_id,
                    "ref_id": ref_id,
                    "row_key": f"{doc_id}/{sheet}/{cell[-1]}",
                    "chain": [{"doc_id": doc_id, "sheet": sheet, "range": cell}],
                    "assertions": [
                        {
                            "attribute": "Attr" + ev_id,
                            "raw_value": value,
                            "unit": "ms",
                            "locator": {
                                "doc_id": doc_id,
                                "sheet": sheet,
                                "range": cell,
                            },
                        }
                    ],
                }
            )
            if doc_id != "att-0":
                attachments.append(
                    _attrs(doc_id, name=name, selected=selected, model=model, report=report)
                )
        res = {
            "schema_version": "1",
            "results": [
                {
                    "req_key": "main:0",
                    "hlr_id": "HLR-017",
                    "status": "resolved",
                    "critical_unresolved": False,
                    "refs": [
                        {
                            "ref_id": "R1",
                            "role": "normative",
                            "status": "resolved",
                            "scope": ["AttrE1", "AttrE2", "AttrE3", "AttrE4"],
                            "reason_code": "RESOLVED",
                            "evidence_ids": ["E1", "E2", "E3", "E4"],
                            "candidates": [
                                {"doc_id": "att-0", "evidence_ids": ["E1"]}
                            ],
                        }
                    ],
                    "expected_row_keys": row_keys[:1],
                    "evidence": evidence,
                    "groups": [
                        {
                            "group_id": C04_GROUP_ID,
                            "row_keys": row_keys[:1],
                            "evidence_ids": ["E1", "E2", "E3", "E4"],
                            "match_text": "混合权限匹配线索 SECRETCLUS",
                        }
                    ],
                }
            ],
            "warnings": [],
        }
        unit = build_units(hlr_out, res, attachments=attachments)[0]
        context = unit.reference_context
        model_json = json.dumps(context["model"], ensure_ascii=False)
        report_json = json.dumps(context["report"], ensure_ascii=False)
        gap_codes = {g["code"] for g in context["model"]["gaps"]} | {
            g["code"] for g in context["report"]["gaps"]
        }
        self.assertIn("MODEL_DISALLOWED", gap_codes)
        self.assertIn("REPORT_DISALLOWED", gap_codes)
        # Allowed model/report source survives.
        self.assertIn("100", model_json)
        self.assertIn("AllowedModelReport.xlsx", report_json)
        self.assertIn("S1", report_json)
        self.assertIn("C1", report_json)
        # Model-disallowed source raw value / locator / name must not enter model copy.
        for forbidden in ("200", "AttrE2", "SecretModel.xlsx", "禁用表", "D18"):
            self.assertNotIn(forbidden, model_json)
            self.assertNotIn(forbidden, keys.analysis_text(unit.requirement))
        # Both-disallowed unselected source never appears in either view.
        for forbidden in ("400", "AttrE4", "Unselected.xlsx", "未选表", "F20"):
            self.assertNotIn(forbidden, model_json)
            self.assertNotIn(forbidden, report_json)
            self.assertNotIn(forbidden, keys.analysis_text(unit.requirement))
        # Report-disallowed source raw value / name / locator must not enter report.
        for forbidden in ("300", "AttrE3", "NoReport.xlsx", "禁止报告表", "E19"):
            self.assertNotIn(forbidden, report_json)
        # Free match_text mixed with disallowed sources must not enter match copy or context.
        self.assertNotIn("SECRETCLUS", json.dumps(context, ensure_ascii=False))
        self.assertNotIn("SECRETCLUS", keys.analysis_text(unit.requirement))
        self.assertEqual(unit.requirement.content, C04_CONTENT)
        # Model-allowed source can still enter model constraints.
        self.assertIn("AttrE3=300 ms", keys.analysis_text(unit.requirement))


    def test_partial_ref_uses_confirmed_evidence_and_keeps_missing_gap_and_critical(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_c04_resolution(
            status="partial",
            critical_unresolved=False,
        )])
        result = resolution["results"][0]
        result["evidence"][0]["assertions"][0]["raw_value"] = "250"
        result["refs"][0]["status"] = "partial"
        result["refs"][0]["scope"] = ["Period"]
        result["refs"][0]["reason_code"] = "PARTIAL"
        result["refs"].append({
            "ref_id": "R2",
            "role": "normative",
            "status": "missing",
            "scope": ["Direction"],
            "reason_code": "MISSING",
            "evidence_ids": [],
            "candidates": [],
        })
        unit = build_units(hlr_out, resolution)[0]
        context = unit.reference_context
        self.assertEqual(context["status"], "partial")
        self.assertTrue(context["critical_unresolved"])
        self.assertIn(
            {"attribute": "Period", "value": "250", "unit": "ms"},
            context["model"]["normative"],
        )
        self.assertTrue(any(
            entry.get("attribute") == "Period"
            and entry.get("raw_value") == "250"
            and entry.get("unit") == "ms"
            and entry.get("source", {}).get("doc_id") == "att-0"
            and entry.get("source", {}).get("sheet") == "状态发送"
            and entry.get("source", {}).get("range") == "C18"
            for entry in context["report"]["normative"]
        ))
        gap_codes = {g["code"] for g in context["model"]["gaps"]} | {
            g["code"] for g in context["report"]["gaps"]
        }
        self.assertIn("PARTIAL", gap_codes)
        self.assertIn("MISSING", gap_codes)
        match_text = keys.analysis_text(unit.requirement)
        self.assertIn("[已确认引用约束] Period=250 ms", match_text)
        self.assertEqual(unit.requirement.content, C04_CONTENT)

    def test_partial_ref_disallowed_evidence_not_used_but_gap_and_critical_retained(self):
        hlr_out = make_hlr_output()
        resolution = make_resolution([make_c04_resolution(
            status="partial",
            critical_unresolved=False,
        )])
        result = resolution["results"][0]
        secret_row = "att-1/机密表/9"
        result["refs"][0]["status"] = "partial"
        result["refs"][0]["reason_code"] = "PARTIAL"
        result["refs"][0]["evidence_ids"] = ["E1"]
        result["expected_row_keys"] = [secret_row]
        result["evidence"] = [{
            "evidence_id": "E1",
            "ref_id": "R1",
            "row_key": secret_row,
            "chain": [{
                "doc_id": "att-1",
                "sheet": "机密表",
                "range": "Z99",
                "header": "Z98",
            }],
            "assertions": [{
                "attribute": "Period",
                "raw_value": "999",
                "unit": "ms",
                "locator": {
                    "doc_id": "att-1",
                    "sheet": "机密表",
                    "range": "Z99",
                    "header": "Z98",
                },
            }],
        }]
        result["groups"] = [{
            "group_id": C04_GROUP_ID,
            "row_keys": [secret_row],
            "evidence_ids": ["E1"],
            "match_text": "SECRET_PARTIAL_MATCH 999",
        }]
        attachments = [
            _attrs("att-0"),
            _attrs(
                "att-1",
                name="机密字典.xlsx",
                model=False,
                report=False,
            ),
        ]
        unit = build_units(hlr_out, resolution, attachments=attachments)[0]
        context = unit.reference_context
        self.assertTrue(context["critical_unresolved"])
        self.assertEqual(context["model"]["normative"], [])
        self.assertEqual(context["report"]["normative"], [])
        self.assertEqual(context["report"]["sources"], [])
        gap_codes = {g["code"] for g in context["model"]["gaps"]} | {
            g["code"] for g in context["report"]["gaps"]
        }
        self.assertIn("PARTIAL", gap_codes)
        self.assertIn("MODEL_DISALLOWED", gap_codes)
        self.assertIn("REPORT_DISALLOWED", gap_codes)
        combined = json.dumps(context, ensure_ascii=False) + keys.analysis_text(unit.requirement)
        for forbidden in ("999", "SECRET_PARTIAL_MATCH", "机密表", "机密字典.xlsx", "Z99"):
            self.assertNotIn(forbidden, combined)


    def _word_resolution(self, locator: dict) -> dict:
        row_key = "main/T2/2"
        return make_resolution([{
            "req_key": "main:0",
            "hlr_id": "HLR-017",
            "status": "resolved",
            "critical_unresolved": False,
            "refs": [{
                "ref_id": "R1",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "evidence_ids": ["E1"],
                "candidates": [dict(locator, evidence_ids=["E1"])],
            }],
            "expected_row_keys": [row_key],
            "evidence": [{
                "evidence_id": "E1",
                "ref_id": "R1",
                "row_key": row_key,
                "chain": [dict(locator)],
                "assertions": [{
                    "attribute": "Period",
                    "raw_value": "100",
                    "unit": "ms",
                    "locator": dict(locator),
                }],
            }],
            "groups": [{
                "group_id": "main:0/g1",
                "row_keys": [row_key],
                "evidence_ids": ["E1"],
                "match_text": "A 通道 周期 100 ms",
            }],
        }])

    def test_word_locator_integer_fields_are_kept_in_report_source_only(self):
        locator = {
            "doc_id": "main",
            "block_id": "main:T2",
            "table_index": 2,
            "row": 2,
            "col": 2,
            "header_row": 1,
            "header_col": 2,
        }
        unit = build_units(make_hlr_output(), self._word_resolution(locator))[0]
        context = unit.reference_context
        self.assertEqual(
            context["model"]["normative"],
            [{"attribute": "Period", "value": "100", "unit": "ms"}],
        )
        self.assertEqual(
            context["report"]["normative"][0]["source"],
            {
                "doc_id": "main",
                "name": "设备软件高层需求.docx",
                "block_id": "main:T2",
                "table_index": 2,
                "row": 2,
                "col": 2,
                "header_row": 1,
                "header_col": 2,
            },
        )
        model_json = json.dumps(context["model"], ensure_ascii=False)
        for forbidden in (
            "table_index", "header_row", "header_col", "block_id", "main:T2",
        ):
            self.assertNotIn(forbidden, model_json)

    def test_word_locator_rejects_invalid_integer_types_and_ranges(self):
        locator = {
            "doc_id": "main",
            "block_id": "main:T2",
            "table_index": True,
            "row": 0,
            "col": -1,
            "header_row": "1",
            "header_col": 1.5,
        }
        unit = build_units(make_hlr_output(), self._word_resolution(locator))[0]
        source = unit.reference_context["report"]["normative"][0]["source"]
        self.assertEqual(
            source,
            {
                "doc_id": "main",
                "name": "设备软件高层需求.docx",
                "block_id": "main:T2",
            },
        )

        zero_table = {
            "doc_id": "main",
            "table_index": 0,
            "row": 1,
            "col": 1,
        }
        unit0 = build_units(make_hlr_output(), self._word_resolution(zero_table))[0]
        source0 = unit0.reference_context["report"]["normative"][0]["source"]
        self.assertEqual(source0["table_index"], 0)
        self.assertEqual(source0["row"], 1)
        self.assertEqual(source0["col"], 1)

    def test_main_display_name_prefers_main_snapshot_over_normalized_bundle_copy(self):
        locator = {
            "doc_id": "main",
            "block_id": "main:T2",
            "table_index": 2,
            "row": 2,
            "col": 2,
            "header_row": 1,
            "header_col": 2,
        }
        hlr_out = make_hlr_output()
        resolution_doc = self._word_resolution(locator)
        bundle = make_bundle(hlr_out)
        bundle["documents"][0]["name"] = "20260101_hlr_normalized.docx"
        attachments = [
            _attrs("att-0"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx"),
        ]

        def build(**extra):
            return units.build_reference_units(
                baseline_hlr_out=hlr_out,
                resolution=copy.deepcopy(resolution_doc),
                bundle=copy.deepcopy(bundle),
                options=normalize_reference_options({"enabled": True}),
                attachments=attachments,
                permissions=None,
                **extra,
            )[0].reference_context["report"]["normative"][0]["source"]

        original = build(main_snapshot={"name": "设备软件高层需求.docx"})
        self.assertEqual(original["name"], "设备软件高层需求.docx")
        self.assertEqual(original["doc_id"], "main")
        self.assertEqual(original["table_index"], 2)

        # Without a usable snapshot name the bundle document name remains the
        # source, preserving the existing default behavior.
        self.assertEqual(build()["name"], "20260101_hlr_normalized.docx")
        self.assertEqual(build(main_snapshot={"name": ""})["name"], "20260101_hlr_normalized.docx")
        self.assertEqual(build(main_snapshot={"name": "   "})["name"], "20260101_hlr_normalized.docx")
        self.assertEqual(build(main_snapshot="ignored")["name"], "20260101_hlr_normalized.docx")

    def test_pipeline_threads_main_snapshot_into_units_and_notes_builders(self):
        import ast
        import inspect
        from app.v4 import pipeline

        tree = ast.parse(inspect.getsource(pipeline))
        calls: dict[str, list] = {"build_reference_units": [], "build_reference_notes": []}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.id if isinstance(func, ast.Name)
                else func.attr if isinstance(func, ast.Attribute)
                else ""
            )
            if name in calls:
                calls[name].append(node)
        for name, nodes in calls.items():
            self.assertTrue(nodes, name)
            self.assertTrue(
                any(
                    any(
                        kw.arg == "main_snapshot"
                        and isinstance(kw.value, ast.Name)
                        and kw.value.id == "main_snapshot"
                        for kw in node.keywords
                    )
                    for node in nodes
                ),
                name,
            )


if __name__ == "__main__":
    unittest.main()

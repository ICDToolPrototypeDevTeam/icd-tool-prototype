# -*- coding: utf-8 -*-
"""CLI entry point for EoICD pre-processing and consistency analysis."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.v4.matching.hlr_classifier import enrich_all_labels
from app.v4.matching.hlr_labeler import label_hlrs
from app.v4.matching.reverse_matcher import match_reverse
from app.v4.models import (
    EoICDOutput,
    HLROutput,
    HLRLabelOutput,
)
from app.v4.parsers.eoicd_excel_parser import EoICDExcelParser, write_side_pairs
from app.v4.parsers.hlr_word_parser import HLRWordParser
from app.v4.doc_generators.excel_generator import generate_eoicd_excel
from app.v4.doc_generators.diff_report_excel_generator import (
    generate_consistency_report,
    generate_consensus_report as generate_consensus_word,
)


def _build_cli_run_snapshot(
    requested_judges,
    *,
    use_mock_llm=None,
    registry=None,
    runtime_settings=None,
    degradation_config=None,
):
    """Build the frozen TaskModelSnapshot for a CLI reverse-analyze run (F3-02).

    CLI already runs with process env configuration; the snapshot copies the
    effective models/roles/policy into the task thread context without writing
    any env var. ``registry`` / ``runtime_settings`` / ``degradation_config``
    are injection points for isolated external tests.
    """
    from app.model_registry import load_registry
    from app.model_snapshot import build_run_snapshot
    from app.runtime_settings import get_runtime_settings
    from app.v4.degradation.config import DegradationConfig

    reg = load_registry() if registry is None else registry
    settings = (
        get_runtime_settings(registry=reg) if runtime_settings is None else runtime_settings
    )
    config = DegradationConfig.from_env() if degradation_config is None else degradation_config
    if use_mock_llm is None:
        mock = os.getenv("USE_MOCK_LLM", "0") == "1"
    else:
        mock = bool(use_mock_llm)
    return build_run_snapshot(
        reg,
        requested_judges=requested_judges,
        runtime_settings=settings,
        mock=mock,
        degradation_config=config,
    )


def _requested_cli_candidates(requested_judges) -> list[str]:
    """CLI 显式候选 ID 的请求顺序（去重保序）；未指定/空 = 默认模式。"""
    from app.v4.pipeline import JudgeSelectionError

    if not requested_judges:
        return []
    if isinstance(requested_judges, str) or not isinstance(
        requested_judges, (list, tuple)
    ):
        raise JudgeSelectionError("--judge-providers 必须是模型实例 ID 列表")
    ordered: list[str] = []
    for item in requested_judges:
        if not isinstance(item, str) or not item.strip():
            raise JudgeSelectionError("--judge-providers 含非法模型实例 ID")
        if item not in ordered:
            ordered.append(item)
    return ordered


def _resolve_cli_judge_selection(
    requested_judges,
    *,
    use_mock_llm=None,
    output_dir,
    registry=None,
    runtime_settings=None,
    degradation_config=None,
):
    """F3-04 CLI：新输出目录冻结并落盘 ``judge_selection.json``；已有标记只读恢复。

    标记只含模式/候选顺序/快照修订号/mock 布尔，不含凭证或端点。恢复时按当前
    注册表严格重建同一快照（允许同实例凭证轮换）；实例缺失、禁用、模型/角色链
    或竞速策略变化、mock 位不一致 → 明确不可恢复错误，不改写标记、不换模型。
    返回 ``(snapshot, marker, marker_path)``。
    """
    from app.model_registry import load_registry
    from app.runtime_settings import get_runtime_settings
    from app.v4.degradation.config import DegradationConfig
    from app.v4.pipeline import (
        JUDGE_SELECTION_FILENAME,
        JudgeSelectionError,
        build_judge_selection_marker,
        read_judge_selection_file,
        rebuild_snapshot_from_judge_selection,
        write_judge_selection_file,
    )

    effective_mock = (
        os.getenv("USE_MOCK_LLM", "0") == "1"
        if use_mock_llm is None
        else bool(use_mock_llm)
    )
    marker_path = Path(output_dir) / JUDGE_SELECTION_FILENAME
    existing = read_judge_selection_file(marker_path)
    if existing is not None:
        requested_ids = _requested_cli_candidates(requested_judges)
        if requested_ids and requested_ids != list(existing["candidates"]):
            raise JudgeSelectionError(
                "输出目录已有裁判选择标记，恢复任务不能更改候选集合或顺序："
                f"冻结候选={list(existing['candidates'])}；如确需新的选择，"
                "请使用新的 --output-dir。原标记未被修改。"
            )
        reg = load_registry() if registry is None else registry
        settings = (
            get_runtime_settings(registry=reg)
            if runtime_settings is None
            else runtime_settings
        )
        config = (
            DegradationConfig.from_env()
            if degradation_config is None
            else degradation_config
        )
        snapshot = rebuild_snapshot_from_judge_selection(
            existing,
            registry=reg,
            runtime_settings=settings,
            mock=effective_mock,
            degradation_config=config,
        )
        return snapshot, existing, marker_path

    # 新任务：冻结本次启动解析出的实际候选；显式单/双/三保持请求顺序。
    snapshot = _build_cli_run_snapshot(
        requested_judges,
        use_mock_llm=use_mock_llm,
        registry=registry,
        runtime_settings=runtime_settings,
        degradation_config=degradation_config,
    )
    marker = build_judge_selection_marker(
        snapshot, requested_judges=requested_judges, mock=effective_mock
    )
    write_judge_selection_file(marker_path, marker)
    return snapshot, marker, marker_path


def _parse_eoicd(
    publisher_path: Path | None,
    subscriber_path: Path | None,
    output_path: Path,
) -> EoICDOutput:
    """Parse Publisher and/or Subscriber Excel files into merged JSON output."""
    if not publisher_path and not subscriber_path:
        print("Error: at least one of --publisher or --subscriber is required")
        sys.exit(1)

    paths_desc = []
    if publisher_path:
        paths_desc.append(f"Publisher={publisher_path.name}")
    if subscriber_path:
        paths_desc.append(f"Subscriber={subscriber_path.name}")
    print(f"Parsing EoICD ({', '.join(paths_desc)})")

    parser = EoICDExcelParser(
        publisher_path=publisher_path,
        subscriber_path=subscriber_path,
    )
    result: EoICDOutput = parser.parse()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        result.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    # 与 pipeline._parse_eoicd 一致：分侧快照写旁车，供 --eoicd 续跑时恢复
    write_side_pairs(output_path, result.side_pairs)

    print(f"  Output: {output_path}")
    print(f"  Generated (before any dedup): {result.total_generated}")
    print(f"  After per-sheet dedup: {result.total_raw}")
    print(f"  After global dedup: {result.total_after_dedup}")
    print(f"  Duplicates removed: {result.duplicates_removed}")
    return result


def _parse_hlr(input_path: Path, output_path: Path) -> HLROutput:
    """Parse the HLR Word document."""
    print(f"Parsing SWHLR: {input_path}")
    parser = HLRWordParser(input_path)
    result: HLROutput = parser.parse()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        result.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"  Output: {output_path}")
    print(f"  Requirements: {result.total_count}")
    print(f"  Glossary entries: {len(result.glossary)}")
    return result


def _cmd_all(args: argparse.Namespace) -> None:
    """Run all parsers in batch mode."""
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.publisher or args.subscriber:
        pub = Path(args.publisher) if args.publisher else None
        sub = Path(args.subscriber) if args.subscriber else None
        _parse_eoicd(pub, sub, output_dir / "eoicd_requirements.json")
        print()
    if args.hlr:
        _parse_hlr(Path(args.hlr), output_dir / "hlr_requirements.json")


def _cmd_label_hlr(args: argparse.Namespace) -> None:
    """label-hlr: AI pre-label HLR requirements and save to JSON."""
    from pathlib import Path as _P
    from app.v4.profiles import ProfileRegistry

    reg = ProfileRegistry()
    reg.load_all(_P(__file__).resolve().parent / "profiles")
    profile = reg.get_or_raise(args.controller_profile)

    print("Loading SWHLR data...")
    hlr_data = json.loads(Path(args.hlr).read_text(encoding="utf-8"))
    hlr_out = HLROutput(**hlr_data)

    print(f"Labeling {len(hlr_out.requirements)} SWHLRs...")
    labels = label_hlrs(
        hlr_out.requirements,
        cache_path=None,  # force re-label when explicitly invoked
        profile=profile,
    )

    output = HLRLabelOutput(
        total_labeled=len(labels),
        labels=labels,
    )
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        output.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  Output: {out_path}")
    print(f"  Labeled: {len(labels)} SWHLRs")


def _cmd_reverse_match(args: argparse.Namespace) -> None:
    """reverse-match: HLR → EoICD reverse matching with 4-path classification."""
    from pathlib import Path as _P
    from app.v4.profiles import ProfileRegistry

    reg = ProfileRegistry()
    reg.load_all(_P(__file__).resolve().parent / "profiles")
    profile = reg.get_or_raise(args.controller_profile)

    print("Loading parsed data...")
    hlr_data = json.loads(Path(args.hlr).read_text(encoding="utf-8"))
    eoicd_data = json.loads(Path(args.eoicd).read_text(encoding="utf-8"))

    hlr_out = HLROutput(**hlr_data)
    eoicd_out = EoICDOutput(**eoicd_data)

    # Load or compute HLR labels
    labels_cache = Path(args.labels) if args.labels else None
    if labels_cache and labels_cache.exists():
        print(f"  [label] Loading cached labels from {labels_cache}")
        labels_data = json.loads(labels_cache.read_text(encoding="utf-8"))
        labels_out = HLRLabelOutput(**labels_data)
        hlr_labels = labels_out.labels
    else:
        print("  [label] No cache found, running AI labeling...")
        hlr_labels = label_hlrs(hlr_out.requirements, profile=profile)

    # Enrich with script-based classifier
    hlr_labels = enrich_all_labels(
        hlr_out.requirements,
        hlr_labels,
        keywords=profile.classifier_keywords,
    )

    print(
        f"Reverse matching: {len(hlr_out.requirements)} SWHLR items "
        f"→ {len(eoicd_out.requirements)} EoICD items"
    )

    trace_dir = Path(args.traceability_dir) if args.traceability_dir else None
    if trace_dir:
        from app.v4.pipeline import _match_reverse_with_trace
        if not trace_dir.exists():
            print(f"Error: --traceability-dir does not exist: {trace_dir}")
            sys.exit(1)
        result = _match_reverse_with_trace(
            hlr_out.requirements,
            hlr_labels,
            eoicd_out.requirements,
            trace_dir,
        )
    else:
        result = match_reverse(
            hlr_out.requirements,
            hlr_labels,
            eoicd_out.requirements,
        )

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        result.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"  Output: {out_path}")
    print(f"  Stats: {result.stats}")


def _cmd_reverse_analyze(args: argparse.Namespace) -> None:
    """reverse-analyze: full reverse pipeline — match → judge → report."""
    from app.v4.pipeline import (
        _raise_if_task_directory_durability_failed,
        run_reverse_pipeline,
    )
    from app.job_manager import job_manager
    from pathlib import Path as _P
    from app.v4.profiles import ProfileRegistry

    reg = ProfileRegistry()
    reg.load_all(_P(__file__).resolve().parent / "profiles")
    profile = reg.get_or_raise(args.controller_profile)

    hlr_path = Path(args.hlr) if args.hlr else None
    eoicd_json = Path(args.eoicd) if args.eoicd else None
    publisher = Path(args.publisher) if args.publisher else None
    subscriber = Path(args.subscriber) if args.subscriber else None
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    # F3-04：已 poison 的输出目录在创建 Job、解析选择标记或改动任何产物前拒绝。
    _raise_if_task_directory_durability_failed(output_dir)

    if not hlr_path:
        print("Error: --hlr is required")
        sys.exit(1)
    if not eoicd_json and not publisher and not subscriber:
        print("Error: need either --eoicd (parsed JSON) or --publisher/--subscriber (Excel)")
        sys.exit(1)

    trace_dir = Path(args.traceability_dir) if args.traceability_dir else None
    if trace_dir and not trace_dir.exists():
        print(f"Error: --traceability-dir does not exist: {trace_dir}")
        sys.exit(1)

    job = job_manager.create_job()
    refine = (profile.profile_id == "rpdu") and (
        not getattr(args, "no_refine", False)
    )
    # F3-04：CLI 也是新版本任务 —— 旧参数组合（未传 --judge-providers /
    # --use-mock-llm）按新默认冻结并落盘 judge_selection.json。输出目录已有
    # 标记时只读恢复该任务：同实例轮换凭证可继续，实例缺失/变更明确报错。
    from app.model_registry import InvalidModelConfig, InvalidModelSelection
    from app.runtime_context import RuntimeContext, bind_runtime, restore_runtime
    from app.v4.pipeline import JudgeSelectionError, JudgeSelectionUnrecoverable

    requested_judges = getattr(args, "judge_providers", None)
    requested_mock = getattr(args, "use_mock_llm", None)
    prev_runtime = bind_runtime(RuntimeContext(use_mock_llm=requested_mock))
    try:
        try:
            snapshot, _judge_selection, _marker_path = _resolve_cli_judge_selection(
                requested_judges,
                use_mock_llm=requested_mock,
                output_dir=output_dir,
            )
        except (
            InvalidModelConfig,
            InvalidModelSelection,
            JudgeSelectionError,
            JudgeSelectionUnrecoverable,
            OSError,
        ) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        bind_runtime(
            RuntimeContext(use_mock_llm=requested_mock, model_snapshot=snapshot)
        )
        result = run_reverse_pipeline(
            hlr=hlr_path,
            eoicd_json=eoicd_json,
            publisher=publisher,
            subscriber=subscriber,
            output_dir=output_dir,
            job=job,
            trace_dir=trace_dir,
            profile=profile,
            refine=refine,
        )
    finally:
        restore_runtime(prev_runtime)
    if result.errors:
        for e in result.errors:
            print(f"  Error: {e}", file=sys.stderr)


def _cmd_generate_word(args: argparse.Namespace) -> None:
    """generate-word: read JSON outputs, generate the Excel diff reports."""
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.eoicd:
        print("Generating EoICD itemization Excel...")
        generate_eoicd_excel(
            Path(args.eoicd),
            output_dir / "EoICD条目化清单.xlsx",
        )

    if args.reverse_report:
        model_display_map = {"deepseek": "DeepSeek", "minimax": "MiniMax", "qwen": "Qwen"}
        for model in args.model:
            model_display = model_display_map.get(model, model)
            print(f"Generating {model_display} consistency analysis report...")
            generate_consistency_report(
                Path(args.reverse_report),
                output_dir / f"EoICD与SWHLR单模型差异分析报告_{model_display}.xlsx",
                model=model,
            )

    if not args.eoicd and not args.reverse_report:
        print("Error: at least one of --eoicd or --reverse-report is required")
        sys.exit(1)


def _cmd_generate_consensus(args: argparse.Namespace) -> None:
    """generate-consensus-report: generate the multi-model consensus Excel report."""
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not args.consensus:
        print("Error: --consensus is required (path to consensus_results.json)")
        sys.exit(1)

    print("Generating multi-model consensus report...")
    match_path = args.match or (
        Path(args.consensus).parent / "reverse_matches.json"
    )
    generate_consensus_word(
        consensus_path=Path(args.consensus),
        match_path=Path(match_path),
        output_path=output_dir / "EoICD与SWHLR多模型差异分析报告.xlsx",
    )


def main() -> None:
    p = argparse.ArgumentParser(
        description="EoICD Pre-processing & Consistency Analysis"
    )
    sub = p.add_subparsers(dest="command")

    # parse-eoicd
    p_eoicd = sub.add_parser(
        "parse-eoicd", help="Parse EoICD Excel to merged JSON"
    )
    p_eoicd.add_argument("--publisher", default=None)
    p_eoicd.add_argument("--subscriber", default=None)
    p_eoicd.add_argument("--output", required=True)

    # parse-hlr
    p_hlr = sub.add_parser("parse-hlr", help="Parse SWHLR Word to JSON")
    p_hlr.add_argument("--input", required=True)
    p_hlr.add_argument("--output", required=True)

    # all (parsers only)
    p_all = sub.add_parser("all", help="Run all parsers in batch")
    p_all.add_argument("--publisher", default=None)
    p_all.add_argument("--subscriber", default=None)
    p_all.add_argument("--hlr", default=None)
    p_all.add_argument("--output-dir", default="output")

    # label-hlr
    p_label = sub.add_parser(
        "label-hlr", help="AI pre-label SWHLR requirements"
    )
    p_label.add_argument("--hlr", required=True)
    p_label.add_argument("--output", required=True)
    p_label.add_argument(
        "--controller-profile",
        default="ams",
        choices=["ams", "fgmc", "hscu", "rpdu", "fsecu"],
        help="Controller profile id (default: ams)",
    )

    # reverse-match
    p_rev = sub.add_parser(
        "reverse-match", help="Reverse matching: SWHLR → EoICD (4-path classification)"
    )
    p_rev.add_argument("--hlr", required=True)
    p_rev.add_argument("--eoicd", required=True)
    p_rev.add_argument("--labels", default=None)
    p_rev.add_argument("--traceability-dir", default=None, help="Optional: directory with traceability Excel files for pre-filtering")
    p_rev.add_argument("--output", required=True)
    p_rev.add_argument(
        "--controller-profile",
        default="ams",
        choices=["ams", "fgmc", "hscu", "rpdu", "fsecu"],
        help="Controller profile id (default: ams)",
    )

    # reverse-analyze (full reverse pipeline)
    p_ra = sub.add_parser(
        "reverse-analyze", help="Run full reverse pipeline (parse → match → judge → report)"
    )
    p_ra.add_argument("--hlr", required=True, help="SWHLR Word document or parsed JSON")
    p_ra.add_argument("--publisher", default=None, help="Publisher Excel file")
    p_ra.add_argument("--subscriber", default=None, help="Subscriber Excel file")
    p_ra.add_argument("--eoicd", default=None, help="Optional: skip parsing, use cached EoICD JSON")
    p_ra.add_argument("--traceability-dir", default=None, help="Optional: directory with traceability Excel files for pre-filtering")
    p_ra.add_argument("--output-dir", default="output")
    p_ra.add_argument(
        "--controller-profile",
        default="ams",
        choices=["ams", "fgmc", "hscu", "rpdu", "fsecu"],
        help="Controller profile id (default: ams)",
    )

    p_ra.add_argument(
        "--no-refine",
        action="store_true",
        help="RPDU 专属：关闭 refine 后处理（过滤/补采），与最初版行为对齐做 A-B 对照",
    )
    p_ra.add_argument(
        "--judge-providers",
        nargs="+",
        default=None,
        metavar="MODEL_ID",
        help=(
            "显式裁判候选实例 ID（空格分隔；缺省=本地模型注册表中全部可用裁判）。"
            "未知/禁用/非裁判/未配置的实例会被拒绝，不回退到其他集合。"
        ),
    )
    p_ra.add_argument(
        "--use-mock-llm",
        action="store_true",
        default=None,
        help="本次运行强制使用 mock 模型（缺省继承环境变量 USE_MOCK_LLM）",
    )

    # generate-word
    p_gw = sub.add_parser(
        "generate-word", help="Generate Word documents from JSON outputs"
    )
    p_gw.add_argument("--eoicd", default=None, help="Path to eoicd_requirements.json")
    p_gw.add_argument("--reverse-report", default=None, help="Path to reverse_report.json")
    p_gw.add_argument("--model", nargs="+", default=["deepseek"],
                      help="Which model(s) to extract (default: deepseek). "
                           "Example: --model deepseek minimax qwen")
    p_gw.add_argument("--output-dir", default="output")

    # generate-consensus-report
    p_gc = sub.add_parser(
        "generate-consensus-report",
        help="Generate multi-model consensus Word report with star ratings",
    )
    p_gc.add_argument("--consensus", required=True, help="Path to consensus_results.json")
    p_gc.add_argument("--match", default=None, help="Path to reverse_matches.json (auto-detected if omitted)")
    p_gc.add_argument("--output-dir", default="output")

    args = p.parse_args()

    if args.command == "parse-eoicd":
        pub = Path(args.publisher) if args.publisher else None
        sub_p = Path(args.subscriber) if args.subscriber else None
        _parse_eoicd(pub, sub_p, Path(args.output))
    elif args.command == "parse-hlr":
        _parse_hlr(Path(args.input), Path(args.output))
    elif args.command == "all":
        _cmd_all(args)
    elif args.command == "label-hlr":
        _cmd_label_hlr(args)
    elif args.command == "reverse-match":
        _cmd_reverse_match(args)
    elif args.command == "reverse-analyze":
        _cmd_reverse_analyze(args)
    elif args.command == "generate-word":
        _cmd_generate_word(args)
    elif args.command == "generate-consensus-report":
        _cmd_generate_consensus(args)
    else:
        p.print_help()


if __name__ == "__main__":
    main()

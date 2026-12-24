# -*- coding: utf-8 -*-
"""Excel generators for the single-model and multi-model diff reports.

Both report types use the same six-sheet workbook:

1. 说明与统计 — the summary currently shown in the Word report;
2. 汇总         — every requirement in one filterable table;
3. 不一致       — inconsistent rows;
4. 待确认       — needs-review rows;
5. 已覆盖       — covered rows;
6. 无匹配       — match-layer no-match rows.

The analysis summary text is never rewritten.  For inconsistent rows the
inconsistent points inside it are red-bold; for needs-review rows the key
pending-reason sentences are red-bold; covered / no-match rows stay black.
The ICD信息 column shows the full matched EoICD block attributes.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.job_manager import raise_if_cancelled
from app.v4.doc_generators.diff_report_excel_common import (
    STATUS_ORDER,
    _CELL_FONT,
    _LEFT_TOP,
    attributes_from_raw,
    blocks_from_profiles,
    build_analysis_data,
    consensus_label,
    normalize_status,
    prepare_rows,
    star_str,
    status_label,
    write_detail_sheet,
    write_note,
    write_section,
    write_summary_title,
    write_table,
    write_text_row,
    ReportRow,
)
from app.v4.models import ReverseCase
from app.v4.reference_integration.report_sheet import append_reference_sheet
from app.v4.reference_integration.report_view import strip_reference_sections

_MODEL_DISPLAY = {
    "deepseek": "DeepSeek",
    "minimax": "MiniMax",
    "qwen": "Qwen",
}

_STATUS_DESCRIPTIONS = [
    ("已覆盖", "SWHLR 中明确声明了与 EoICD 定义一致的技术内容，EoICD 接口要求在 SWHLR 中正确落实。"),
    ("不一致", "SWHLR 中的声明与 EoICD 定义存在矛盾，如数据类型、位含义、方向、数值范围等不一致，需要修正。"),
    ("待确认", "SWHLR 与 EoICD 之间存在模糊或不确定的对应关系，或匹配的 EoICD Block 与 SWHLR 内容不直接相关，需人工审查。"),
    ("无匹配", "匹配阶段未在 EoICD 中找到对应的信号定义，可能为 SWHLR 超出 EoICD 范围的内容，需人工确认。"),
]

# Used only when the task carries reference notes: the comparison scope then
# covers both the SWHLR body and verified technical content of referenced files.
_REFERENCE_STATUS_DESCRIPTIONS = [
    ("已覆盖", "SWHLR 正文及引用文件技术内容中明确声明了与 EoICD 定义一致的技术内容，EoICD 接口要求在 SWHLR 正文及引用文件技术内容中正确落实。"),
    ("不一致", "SWHLR 正文及引用文件技术内容中的声明与 EoICD 定义存在矛盾，如数据类型、位含义、方向、数值范围等不一致，需要修正。"),
    ("待确认", "SWHLR 正文及引用文件技术内容与 EoICD 之间存在模糊或不确定的对应关系，或匹配的 EoICD Block 与 SWHLR 正文及引用文件技术内容不直接相关，需人工审查。"),
    ("无匹配", "匹配阶段未在 EoICD 中找到对应的信号定义，可能为 SWHLR 超出 EoICD 范围的内容，需人工确认。"),
]


def _status_descriptions_for(has_reference: bool) -> list[tuple[str, str]]:
    """Return the status wording matching the report's comparison scope."""
    if has_reference:
        return _REFERENCE_STATUS_DESCRIPTIONS
    return _STATUS_DESCRIPTIONS


_STAR_LEVELS = [
    ("5", "完全共识", "3 个模型判断完全一致，无字段级别分歧"),
    ("4", "完全共识·字段异议", "3 个模型判断一致，分析文本提及字段差异"),
    ("3", "多数共识", "多数模型判断一致，少数意见仅涉及辅助字段或模糊表达"),
    ("2", "多数共识·关键异议", "多数模型判断一致，少数意见涉及关键字段"),
]
_ONE_STAR_SUBS = [
    ("split", "三方分歧", "3 个模型各持不同意见"),
    ("single_source", "仅单源", "仅 1 个模型有效，其余调用失败"),
    ("no_consensus", "全部失效", "全部模型调用失败"),
]
_SUGGESTIONS = [
    "★★★★★ 星条目：完全共识，可直接采纳结论。",
    "★★★★☆ 星条目：完全共识·字段异议，可采纳但建议核对字段细节。",
    "★★★☆☆ 星条目：多数共识，可采纳多数结论。",
    "★★☆☆☆ 星条目：多数共识·关键异议，少数涉及关键字段，建议人工复核少数意见。",
    "★☆☆☆☆ 星条目（三方分歧）：三方各持不同意见，建议人工逐条复核并做出最终判断。",
    "★☆☆☆☆ 星条目（仅单源）：仅 1 个模型有效（其余模型调用失败），结论仅供参考，建议人工确认。",
    "★☆☆☆☆ 星条目（全部失效）：全部模型调用失败，AI 结论不可用，必须人工复核。",
    "无匹配 条目：匹配层未找到对应 EoICD 信号，需确认 SWHLR 是否属于 EoICD 接口范畴。",
]


def _load_hlr_metadata(report_dir: Path) -> tuple[dict[str, dict], list[dict]]:
    """Load reverse_matches.json and the AI-judged HLR list (same order)."""
    match_path = report_dir / "reverse_matches.json"
    hlr_lookup: dict[str, dict] = {}
    ai_matched: list[dict] = []
    if not match_path.exists():
        return hlr_lookup, ai_matched

    match_data = json.loads(match_path.read_text(encoding="utf-8"))
    for item in match_data.get("results", []):
        # Duplicate requirement ids are legal; rows are aligned by order/case_id,
        # never by this lookup.  Keep the first entry instead of overwriting it.
        hlr_lookup.setdefault(item.get("hlr_id", ""), item)
        if item.get("match_type") in ("已匹配", "待确定"):
            ai_matched.append(item)
    return hlr_lookup, ai_matched


def _write_label_desc(ws, row: int, label: str, desc: str, last_column: int) -> int:
    label_cell = ws.cell(row=row, column=1, value=f"{label}：")
    label_cell.font = Font(name="微软雅黑", size=10, bold=True)
    label_cell.alignment = _LEFT_TOP
    last_col = get_column_letter(last_column)
    ws.merge_cells(f"B{row}:{last_col}{row}")
    desc_cell = ws.cell(row=row, column=2, value=desc)
    desc_cell.font = _CELL_FONT
    desc_cell.alignment = _LEFT_TOP
    ws.row_dimensions[row].height = 22
    return row + 1


def _write_single_summary(
    ws,
    rows: list[ReportRow],
    *,
    model_display: str,
    generated_at: str,
    total_tokens: Optional[int],
    system_name: str,
    has_reference: bool = False,
) -> None:
    ws.sheet_view.showGridLines = False
    widths = (24, 12, 12, 60, 18, 18, 12)
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width

    meta_lines = [f"生成时间：{generated_at[:19]}", f"裁判模型：{model_display}（单模型）"]
    if system_name:
        meta_lines.insert(0, f"系统：{system_name}")
    if total_tokens is not None:
        meta_lines.append(f"本模型 Token 用量：{total_tokens:,}")

    row = write_summary_title(
        ws,
        title="EoICD 与 SWHLR 单模型差异分析报告",
        meta_lines=meta_lines,
        last_column=7,
    )
    row = write_section(ws, row, "判定分类说明", 7)
    for label, desc in _status_descriptions_for(has_reference):
        row = _write_label_desc(ws, row, label, desc, 7)

    row = write_section(ws, row, "判定结果概览", 7)
    counts = Counter(normalize_status(item.status) for item in rows)
    total = len(rows)
    table_rows = []
    for status_key in ("covered", "inconsistent", "needs_review", "无匹配"):
        count = counts.get(status_key, 0)
        pct = f"{count / total * 100:.1f}%" if total else "0%"
        table_rows.append([status_label(status_key), count, pct])
    table_rows.append(["合计", total, "100%" if total else "0%"])
    row = write_table(
        ws,
        row,
        ["判定结果", "数量", "占比"],
        table_rows,
        widths=[20, 10, 10],
    )
    write_note(
        ws,
        row,
        "说明：判定分类与当前单模型报告口径一致；无匹配条目来自匹配层，未进入 AI 裁判。",
        7,
    )
    ws.print_area = f"A1:G{row}"


def _write_consensus_summary(
    ws,
    rows: list[ReportRow],
    *,
    consensus_summary: dict,
    match_data: dict,
    generated_at: str,
    total_tokens: Optional[int],
    system_name: str,
    has_reference: bool = False,
) -> None:
    ws.sheet_view.showGridLines = False
    widths = (12, 24, 12, 70, 20, 20, 20, 20, 12)
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width

    meta_lines = [f"生成时间：{generated_at[:19]}"]
    if system_name:
        meta_lines.insert(0, f"系统：{system_name}")
    if total_tokens is not None:
        meta_lines.append(f"总 Token 用量：{total_tokens:,}")

    row = write_summary_title(
        ws,
        title="EoICD 与 SWHLR 多模型差异分析报告",
        meta_lines=meta_lines,
        last_column=9,
    )
    total_hlr = int(match_data.get("total_hlr", 0) or len(rows))
    overview = (
        f"对 {total_hlr} 条软件高层需求(SWHLR)进行多模型差异分析："
        "3 个裁判模型（DeepSeek / MiniMax / Qwen）并行独立判定，"
        "1 个 Review Agent 对结果综合给出星级评价。"
    )
    row = write_text_row(ws, row, overview, last_column=9)

    # Legacy no-reference consensus summary had no classification section.
    # Show the reference-aware scope wording only for reference-bearing tasks.
    if has_reference:
        row = write_section(ws, row, "判定分类说明", 9)
        for label, desc in _status_descriptions_for(True):
            row = _write_label_desc(ws, row, label, desc, 9)

    row = write_section(ws, row, "判定分布", 9)
    counts = Counter(normalize_status(item.status) for item in rows)
    distribution = [
        [status_label(key), counts.get(key, 0)]
        for key in ("covered", "inconsistent", "needs_review", "无匹配")
    ]
    distribution.append(["合计", len(rows)])
    row = write_table(
        ws,
        row,
        ["判定结果", "数量"],
        distribution,
        widths=[16, 10],
    )

    row = write_section(ws, row, "星级分布", 9)
    star_dist = consensus_summary.get("star_distribution", {}) or {}
    agreement_dist = consensus_summary.get("agreement_distribution", {}) or {}
    star_rows = []
    for star_key, label, desc in _STAR_LEVELS:
        star_rows.append([
            star_str(int(star_key)),
            label,
            f"{star_dist.get(star_key, 0)} 条",
            desc,
        ])
    for agreement_key, sub_label, sub_desc in _ONE_STAR_SUBS:
        star_rows.append([
            star_str(1),
            sub_label,
            f"{agreement_dist.get(agreement_key, 0)} 条",
            sub_desc,
        ])
    average = float(consensus_summary.get("average_star_rating", 0) or 0)
    star_rows.append(["", "平均星级", f"{average:.2f}", ""])
    row = write_table(
        ws,
        row,
        ["星级", "共识等级", "数量", "说明"],
        star_rows,
        widths=[12, 24, 10, 70],
    )

    row = write_section(ws, row, "处置建议", 9)
    for suggestion in _SUGGESTIONS:
        row = write_text_row(
            ws,
            row,
            f"• {suggestion}",
            last_column=9,
        )
    ws.print_area = f"A1:I{row}"


def _build_single_rows(
    *,
    reverse_report_path: Path,
    model: str,
    cases: Optional[list[ReverseCase]],
    consensus_path: Optional[Path],
    reference_notes=None,
) -> tuple[list[ReportRow], str]:
    data = json.loads(reverse_report_path.read_text(encoding="utf-8"))
    generated_at = str(data.get("generated_at", "N/A"))
    results = data.get("results", [])
    _hlr_lookup, ai_matched_hlrs = _load_hlr_metadata(reverse_report_path.parent)

    match_results: list[dict] = []
    match_path = reverse_report_path.parent / "reverse_matches.json"
    if match_path.exists():
        try:
            match_results = json.loads(match_path.read_text(encoding="utf-8")).get(
                "results", []
            ) or []
        except Exception:  # noqa: BLE001 — 报告仍可生成，仅缺顺序对齐信息
            match_results = []
    indexed_matched = [
        (ordinal, item)
        for ordinal, item in enumerate(match_results)
        if isinstance(item, dict) and item.get("match_type") in ("已匹配", "待确定")
    ]
    indexed_unmatched = [
        (ordinal, item)
        for ordinal, item in enumerate(match_results)
        if isinstance(item, dict) and item.get("match_type") == "无匹配"
    ]

    consensus_by_case: dict[str, dict] = {}
    if consensus_path is not None and consensus_path.exists():
        try:
            consensus_data = json.loads(consensus_path.read_text(encoding="utf-8"))
            consensus_by_case = {
                str(item.get("case_id") or ""): item
                for item in consensus_data.get("results", [])
                if isinstance(item, dict)
            }
        except Exception:  # noqa: BLE001 — 报告仍可生成，只是没有结构化差异属性
            consensus_by_case = {}

    case_blocks = {
        case.case_id: case.matched_profiles
        for case in (cases or [])
    }

    rows: list[ReportRow] = []
    no_match_counter = 0
    for result in results:
        case_id = str(result.get("case_id") or "")
        if case_id.startswith("REV-"):
            try:
                index = int(case_id.split("-")[1]) - 1
            except (IndexError, ValueError):
                index = -1
            match_ordinal = index
            match_item = None
            if 0 <= index < len(indexed_matched):
                match_ordinal, match_item = indexed_matched[index]
            hlr_info = ai_matched_hlrs[index] if 0 <= index < len(ai_matched_hlrs) else {}
            if match_item is None and 0 <= index < len(match_results):
                match_item = match_results[index]
            model_result = (
                result.get("match_evidence", {})
                .get("model_results", {})
                .get(model, {})
            )
            status = normalize_status(str(model_result.get("coverage_status") or ""))
            analysis = strip_reference_sections(model_result.get("analysis") or "")
            confidence = float(model_result.get("confidence") or 0)
            hlr_id = str(hlr_info.get("hlr_id") or result.get("hlr_id") or "")
            hlr_content = str(hlr_info.get("hlr_content") or result.get("hlr_content") or "")
            matched_keys = list(hlr_info.get("matched_profile_keys") or [])
            blocks = blocks_from_profiles(case_blocks.get(case_id, []))
            consensus_result = consensus_by_case.get(case_id, {})
            attributes = (
                attributes_from_raw(consensus_result.get("inconsistent_attributes") or [])
                if status == "inconsistent"
                else []
            )
            phrases = []
            if status == "inconsistent":
                points = model_result.get("inconsistent_points") or []
                phrases = [str(point) for point in points if str(point).strip()]
                if not phrases:
                    phrases = [attr.detail for attr in attributes if attr.detail]
            rows.append(
                ReportRow(
                    case_id=case_id,
                    hlr_id=hlr_id,
                    hlr_content=hlr_content,
                    status=status,
                    analysis=analysis,
                    confidence=confidence,
                    blocks=blocks,
                    inconsistent_attributes=attributes,
                    highlight_phrases=phrases,
                    matched_keys=matched_keys,
                )
            )
        elif case_id.startswith("NOMATCH-"):
            match_ordinal = -1
            if no_match_counter < len(indexed_unmatched):
                match_ordinal, _ = indexed_unmatched[no_match_counter]
            else:
                try:
                    candidate = int(case_id.split("-")[1]) - 1
                except (IndexError, ValueError):
                    candidate = -1
                if 0 <= candidate < len(indexed_unmatched):
                    match_ordinal = indexed_unmatched[candidate][0]
            no_match_counter += 1
            analysis = strip_reference_sections(result.get("analysis") or "")
            rows.append(
                ReportRow(
                    case_id=case_id,
                    hlr_id=str(result.get("hlr_id") or ""),
                    hlr_content=str(result.get("hlr_content") or ""),
                    status="无匹配",
                    analysis=analysis,
                    confidence=0.0,
                )
            )
    return rows, generated_at


def _build_consensus_rows(
    *,
    consensus_path: Path,
    match_path: Path,
    cases: Optional[list[ReverseCase]],
    reference_notes=None,
) -> tuple[list[ReportRow], dict, dict, str]:
    consensus_data = json.loads(consensus_path.read_text(encoding="utf-8"))
    match_data = json.loads(match_path.read_text(encoding="utf-8"))
    consensus_results = consensus_data.get("results", [])
    match_results = match_data.get("results", [])
    generated_at = str(consensus_data.get("generated_at", "N/A"))
    consensus_summary = consensus_data.get("summary", {}) or {}

    case_match_map: dict[str, dict] = {}
    case_match_ordinal: dict[str, int] = {}
    match_index = 0
    for match_ordinal, match_result in enumerate(match_results):
        if isinstance(match_result, dict) and match_result.get("match_type") in ("已匹配", "待确定"):
            if match_index < len(consensus_results):
                case_id = str(consensus_results[match_index].get("case_id") or "")
                case_match_map[case_id] = match_result
                case_match_ordinal[case_id] = match_ordinal
                match_index += 1

    case_blocks = {
        case.case_id: case.matched_profiles
        for case in (cases or [])
    }

    rows: list[ReportRow] = []
    for consensus_index, consensus_result in enumerate(consensus_results):
        case_id = str(consensus_result.get("case_id") or "")
        match_result = case_match_map.get(case_id, {})
        match_ordinal = case_match_ordinal.get(case_id, consensus_index)
        analysis = strip_reference_sections(consensus_result.get("final_analysis") or "")
        status = normalize_status(str(consensus_result.get("final_coverage_status") or ""))
        stars = int(consensus_result.get("star_rating") or 0)
        agreement = str(consensus_result.get("agreement_level") or "")
        attributes = (
            attributes_from_raw(consensus_result.get("inconsistent_attributes") or [])
            if status == "inconsistent"
            else []
        )
        phrases = [attr.detail for attr in attributes if attr.detail] if status == "inconsistent" else []
        rows.append(
            ReportRow(
                case_id=case_id,
                hlr_id=str(match_result.get("hlr_id") or ""),
                hlr_content=str(match_result.get("hlr_content") or ""),
                status=status,
                analysis=analysis,
                confidence=float(consensus_result.get("confidence") or 0),
                blocks=blocks_from_profiles(case_blocks.get(case_id, [])),
                inconsistent_attributes=attributes,
                highlight_phrases=phrases,
                matched_keys=list(match_result.get("matched_profile_keys") or []),
                consensus_label=consensus_label(stars, agreement),
                stars=stars,
                agreement=agreement,
            )
        )

    for match_ordinal, match_result in enumerate(match_results):
        if not isinstance(match_result, dict) or match_result.get("match_type") != "无匹配":
            continue
        analysis = strip_reference_sections(
            match_result.get("summary")
            or "匹配层未找到对应 EoICD 信号，建议人工确认。"
        )
        rows.append(
            ReportRow(
                case_id=f"NOMATCH-{len(rows) + 1:04d}",
                hlr_id=str(match_result.get("hlr_id") or ""),
                hlr_content=str(match_result.get("hlr_content") or ""),
                status="无匹配",
                analysis=analysis,
                confidence=0.0,
                matched_keys=[],
            )
        )
    return rows, consensus_summary, match_data, generated_at


def _write_workbook(
    output_path: Path,
    rows: list[ReportRow],
    *,
    include_consensus: bool,
    summary_writer,
    reference_notes=None,
) -> None:
    raise_if_cancelled()
    wb = Workbook()
    summary_ws = wb.active
    summary_ws.title = "说明与统计"
    summary_writer(summary_ws, has_reference=bool(reference_notes))

    status_rank = {key: index for index, key in enumerate(STATUS_ORDER)}
    ordered = sorted(
        rows,
        key=lambda item: status_rank.get(normalize_status(item.status), len(status_rank)),
    )
    sheets = [
        ("汇总", ordered),
        ("不一致", [item for item in ordered if normalize_status(item.status) == "inconsistent"]),
        ("待确认", [item for item in ordered if normalize_status(item.status) == "needs_review"]),
        ("已覆盖", [item for item in ordered if normalize_status(item.status) == "covered"]),
        ("无匹配", [item for item in ordered if normalize_status(item.status) == "无匹配"]),
    ]
    for sheet_name, sheet_rows in sheets:
        ws = wb.create_sheet(sheet_name)
        write_detail_sheet(ws, sheet_rows, include_consensus=include_consensus)
    append_reference_sheet(wb, reference_notes)

    wb.properties.creator = "ICD工具原型"
    wb.properties.subject = "EoICD 与软件高层需求差异分析"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    print(f"  Diff report Excel: {output_path}")


def generate_consistency_report(
    reverse_report_path: Path,
    output_path: Path,
    model: str = "deepseek",
    total_tokens: Optional[int] = None,
    *,
    cases: Optional[list[ReverseCase]] = None,
    consensus_path: Optional[Path] = None,
    system_name: str = "",
    hlr_file: str = "",
    publisher_file: str = "",
    subscriber_file: str = "",
    reference_notes=None,
) -> None:
    """Generate the six-sheet single-model Excel report."""
    model_display = _MODEL_DISPLAY.get(model, model)
    rows, generated_at = _build_single_rows(
        reverse_report_path=reverse_report_path,
        model=model,
        cases=cases,
        consensus_path=consensus_path or (reverse_report_path.parent / "consensus_results.json"),
        reference_notes=reference_notes,
    )
    print(f"  Generating single-model Excel report ({len(rows)} rows, {model_display})...")
    analysis_data = build_analysis_data(
        system_name=system_name,
        hlr_file=hlr_file,
        publisher_file=publisher_file,
        subscriber_file=subscriber_file,
    )
    prepare_rows(rows, analysis_data)
    _write_workbook(
        output_path,
        rows,
        include_consensus=False,
        summary_writer=lambda ws, has_reference=False: _write_single_summary(
            ws,
            rows,
            model_display=model_display,
            generated_at=generated_at,
            total_tokens=total_tokens,
            system_name=system_name,
            has_reference=has_reference,
        ),
        reference_notes=reference_notes,
    )


def generate_consensus_report(
    consensus_path: Path,
    match_path: Path,
    output_path: Path,
    total_tokens: Optional[int] = None,
    *,
    cases: Optional[list[ReverseCase]] = None,
    system_name: str = "",
    hlr_file: str = "",
    publisher_file: str = "",
    subscriber_file: str = "",
    reference_notes=None,
) -> None:
    """Generate the six-sheet multi-model Excel report."""
    rows, consensus_summary, match_data, generated_at = _build_consensus_rows(
        consensus_path=consensus_path,
        match_path=match_path,
        cases=cases,
        reference_notes=reference_notes,
    )
    print(f"  Generating multi-model Excel report ({len(rows)} rows)...")
    analysis_data = build_analysis_data(
        system_name=system_name,
        hlr_file=hlr_file,
        publisher_file=publisher_file,
        subscriber_file=subscriber_file,
    )
    prepare_rows(rows, analysis_data)
    _write_workbook(
        output_path,
        rows,
        include_consensus=True,
        summary_writer=lambda ws, has_reference=False: _write_consensus_summary(
            ws,
            rows,
            consensus_summary=consensus_summary,
            match_data=match_data,
            generated_at=generated_at,
            total_tokens=total_tokens,
            system_name=system_name,
            has_reference=has_reference,
        ),
        reference_notes=reference_notes,
    )

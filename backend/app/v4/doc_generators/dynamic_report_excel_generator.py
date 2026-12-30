# -*- coding: utf-8 -*-
"""F3-05 neutral, arbitrary-roster Excel reports.

Rows are selected by the immutable facts plan, never by physical legacy files
or by re-counting candidates.  Legacy generators remain untouched.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from app.job_manager import raise_if_cancelled
from app.v4.doc_generators.diff_report_excel_generator import (
    _status_descriptions_for,
    _write_label_desc,
)
from app.v4.doc_generators.diff_report_excel_common import (
    attributes_from_raw,
    blocks_from_profiles,
    build_analysis_data,
    consensus_label,
    normalize_status,
    prepare_rows,
    status_label,
    write_detail_sheet,
    write_section,
    write_summary_title,
    write_table,
    write_text_row,
    ReportRow,
)
from app.v4.reference_integration.report_sheet import append_reference_sheet
from app.v4.reference_integration.report_view import strip_reference_sections
from app.v4.reporting.adoption_projection import (
    ADOPTION_SHEET_TITLE,
    NEUTRAL_ANALYSIS_TEXT,
    ZERO_ADOPTED_TEXT,
    TaskUsageFacts,
)

_STATUS_KEYS = ("covered", "inconsistent", "needs_review", "无匹配")


def _attrs(raw) -> list[dict]:
    out = []
    for item in raw or ():
        if hasattr(item, "model_dump"):
            item = item.model_dump()
        if isinstance(item, dict):
            out.append({
                "attribute": item.get("attribute") or "",
                "detail": item.get("detail") or "",
                "providers": list(item.get("providers") or []),
                "origin": item.get("origin") or "",
            })
    return out


def _safe_text(value: object) -> str:
    text = str(value or "")
    # Spreadsheet formula injection guard for report prose sourced from inputs
    # or models.  Genuine content is unchanged unless it begins as a formula.
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def _case_maps(multi_out, consensus_out, cases):
    multi = {r.case_id: r for r in multi_out.results}
    consensus = {r.case_id: r for r in consensus_out.results}
    case_by_id = {case.case_id: case for case in cases or ()}
    return multi, consensus, case_by_id


def _base_row(fact, case, *, attrs=None, analysis="", status="needs_review", confidence=0.0, phrases=None, consensus_label_value="—", stars=0, agreement=""):
    hlr = getattr(case, "hlr_requirement", None) if case is not None else None
    hlr = hlr if isinstance(hlr, dict) else {}
    return ReportRow(
        case_id=fact.case_id,
        hlr_id=str(hlr.get("hlr_id") or fact.requirement_id),
        hlr_content=_safe_text(hlr.get("content") or ""),
        status=status,
        analysis=_safe_text(analysis),
        confidence=confidence,
        blocks=blocks_from_profiles(getattr(case, "matched_profiles", None) or [])
        if case is not None else [],
        inconsistent_attributes=attrs or [],
        highlight_phrases=phrases or [],
        matched_keys=[str(x) for x in (hlr.get("matched_profile_keys") or [])],
        consensus_label=consensus_label_value,
        stars=stars,
        agreement=agreement,
    )


def _single_rows(facts, model_id, multi_out, consensus_out, cases):
    multi, consensus, by_case = _case_maps(multi_out, consensus_out, cases)
    rows = []
    for fact in facts.requirements:
        if model_id not in fact.adopted_order:
            continue
        mr = multi[fact.case_id]
        judgment = mr.judgments[model_id]
        cr = consensus[fact.case_id]
        status = normalize_status(str(judgment.get("coverage_status") or ""))
        analysis = NEUTRAL_ANALYSIS_TEXT if facts.is_mock else strip_reference_sections(str(judgment.get("analysis") or ""))
        if not analysis.strip():
            analysis = NEUTRAL_ANALYSIS_TEXT
        attrs = []
        if status == "inconsistent" and not facts.is_mock:
            attrs = attributes_from_raw(_attrs(getattr(cr, "inconsistent_attributes", [])))
        phrases = [str(x) for x in judgment.get("inconsistent_points") or [] if str(x).strip()]
        if not phrases:
            phrases = [a.detail for a in attrs if a.detail]
        try:
            confidence = float(judgment.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        rows.append(_base_row(fact, by_case.get(fact.case_id), status=status, analysis=analysis, attrs=attrs, phrases=phrases, confidence=confidence))
    return rows


def _review_is_model_generated(cr) -> bool:
    return cr.review_source in ("fresh", "cache") and not bool(cr.reviewer_mock)


def _consensus_rows(facts, consensus_out, cases, review_text_by_case=None):
    consensus = {r.case_id: r for r in consensus_out.results}
    by_case = {case.case_id: case for case in cases or ()}
    rows = []
    for fact in facts.requirements:
        if fact.case_id is None:
            # Match-layer rows never entered judging; they are added below as
            # factual no-match rows and have no consensus to look up.
            continue
        cr = consensus[fact.case_id]
        genuine = _review_is_model_generated(cr) and not facts.is_mock
        status = normalize_status(str(cr.final_coverage_status or ""))
        if genuine:
            analysis = str((review_text_by_case or {}).get(fact.case_id) or cr.final_analysis or "")
            analysis = strip_reference_sections(analysis).strip()
        else:
            analysis = ""
        if not analysis:
            analysis = NEUTRAL_ANALYSIS_TEXT
        attrs = []
        if status == "inconsistent" and genuine:
            attrs = attributes_from_raw(_attrs(cr.inconsistent_attributes))
        try:
            stars = int(cr.star_rating or 0) if genuine else 0
        except (TypeError, ValueError):
            stars = 0
        agreement = str(cr.agreement_level or "") if genuine else ""
        label = consensus_label(stars, agreement)
        if stars == 1:
            # The first-star agreement categories describe how a rating was
            # reached, not a diagnosis for ordinary readers.  In particular,
            # never turn a genuine single-source answer or a fallback into
            # "全部失效"/"降级"/"调用失败" in an ordinary workbook.
            label = {"split": "存在分歧", "single_source": "单一来源"}.get(agreement, "—")
        if not genuine:
            stars = 0
            agreement = ""
            label = "—"
        try:
            confidence = float(cr.confidence or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        rows.append(_base_row(fact, by_case.get(fact.case_id), status=status, analysis=analysis, attrs=attrs,
                              phrases=[a.detail for a in attrs if a.detail], confidence=confidence,
                              consensus_label_value=label, stars=stars, agreement=agreement))
    return rows


def _append_no_match(rows, match_output):
    if match_output is None:
        return rows
    for item in getattr(match_output, "results", None) or []:
        if getattr(item, "match_type", None) != "无匹配":
            continue
        rows.append(ReportRow(
            case_id=f"NOMATCH-{len(rows) + 1:04d}",
            hlr_id=_safe_text(getattr(item, "hlr_id", "") or ""),
            hlr_content=_safe_text(getattr(item, "hlr_content", "") or ""),
            status="无匹配",
            analysis=_safe_text(strip_reference_sections(str(getattr(item, "summary", "") or "匹配阶段未找到对应 EoICD 信号，建议人工确认。"))),
            confidence=0.0,
            matched_keys=[],
        ))
    return rows


def _summary_single(ws, rows, *, facts, display, generated_at, system_name, has_reference):
    ws.sheet_view.showGridLines = False
    widths = (24, 12, 12, 60, 18, 18, 12)
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    meta = [f"生成时间：{generated_at[:19]}", f"裁判模型：{display}（单模型）"]
    if system_name:
        meta.insert(0, f"系统：{system_name}")
    if facts.is_mock:
        meta.append("运行方式：模拟运行（模拟合成数据，不代表实际模型调用）")
    row = write_summary_title(ws, title="EoICD 与 SWHLR 单模型差异分析报告", meta_lines=meta, last_column=7)
    if facts.is_mock:
        row = write_text_row(ws, row, "本报告为模拟运行结果，仅用于流程验证；模型采用情况按模拟事实列示。", last_column=7)
    row = write_section(ws, row, "判定分类说明", 7)
    for label, desc in _status_descriptions_for(has_reference):
        row = _write_label_desc(ws, row, label, desc, 7)
    row = write_section(ws, row, "判定结果概览", 7)
    counts = Counter(normalize_status(item.status) for item in rows)
    total = len(rows)
    data = [[status_label(key), counts.get(key, 0), f"{counts.get(key, 0) / total * 100:.1f}%" if total else "0%"] for key in _STATUS_KEYS]
    data.append(["合计", total, "100%" if total else "0%"])
    row = write_table(ws, row, ["判定结果", "数量", "占比"], data, widths=[20, 10, 10])
    row = write_text_row(ws, row, "说明：本表仅列示该模型实例实际被采用的需求及有效判断；未参与的需求不形成判定行。", last_column=7)
    ws.print_area = f"A1:G{row}"


def _summary_multi(ws, rows, *, facts, generated_at, system_name, has_reference):
    from openpyxl.utils import get_column_letter
    from app.v4.doc_generators.diff_report_excel_common import star_str

    ws.sheet_view.showGridLines = False
    widths = (12, 24, 12, 70, 20, 20, 20, 20, 12)
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    meta = [f"生成时间：{generated_at[:19]}"]
    if system_name:
        meta.insert(0, f"系统：{system_name}")
    if facts.is_mock:
        meta.append("运行方式：模拟运行（模拟合成数据，不代表实际模型调用）")
    row = write_summary_title(ws, title="EoICD 与 SWHLR 多模型差异分析报告", meta_lines=meta, last_column=9)
    if facts.is_mock:
        row = write_text_row(ws, row, "本报告为模拟运行结果，仅用于流程验证；模型采用情况按模拟事实列示。", last_column=9)
    names = "、".join(facts.public_label(m.instance_id) for m in facts.models) or ZERO_ADOPTED_TEXT
    overview = (
        f"对 {facts.total_requirements} 条软件高层需求(SWHLR)进行多模型差异分析。"
        f"实际采用模型：{names}。各需求按冻结的规范采用结果汇总，未采用模型不形成有效票。"
    )
    row = write_text_row(ws, row, overview, last_column=9)
    if has_reference:
        row = write_section(ws, row, "判定分类说明", 9)
        for label, desc in _status_descriptions_for(True):
            row = _write_label_desc(ws, row, label, desc, 9)
    row = write_section(ws, row, "判定分布", 9)
    counts = Counter(normalize_status(item.status) for item in rows)
    distribution = [[status_label(key), counts.get(key, 0)] for key in _STATUS_KEYS]
    distribution.append(["合计", len(rows)])
    row = write_table(ws, row, ["判定结果", "数量"], distribution, widths=[16, 10])

    # Keep the established star-review section and column layout.  Only
    # genuine model reviews contribute; rule fallback, conservative or mock
    # ratings are not presented as review findings.  Wording is roster-neutral
    # because K is canonical per requirement, not always three.
    genuine = [r for r in rows if getattr(r, "review_model_generated", False)]
    star_rows = []
    star_defs = [
        (5, "完全共识", "实际采用的模型判断完全一致，无字段级别分歧"),
        (4, "完全共识·字段异议", "判断一致，分析文本提及字段差异"),
        (3, "多数共识", "多数判断一致，少数意见仅涉及辅助字段或模糊表达"),
        (2, "多数共识·关键异议", "多数判断一致，少数意见涉及关键字段"),
    ]
    for stars, label, desc in star_defs:
        count = sum(1 for r in genuine if r.stars == stars)
        star_rows.append([star_str(stars), label, f"{count} 条", desc])
    for agreement, label, desc in (
        ("split", "存在分歧", "实际采用的模型之间存在不同判断或意见"),
        ("single_source", "单一来源", "仅一个模型形成有效判断，建议人工确认"),
        ("no_consensus", "未形成共识", "未形成共同判断，建议人工复核"),
    ):
        count = sum(1 for r in genuine if r.stars == 1 and r.agreement == agreement)
        star_rows.append([star_str(1), label, f"{count} 条", desc])
    average = (sum(r.stars for r in genuine) / len(genuine)) if genuine else None
    star_rows.append(["", "平均星级", f"{average:.2f}" if average is not None else "—", ""])
    row = write_section(ws, row, "星级分布", 9)
    row = write_table(
        ws, row, ["星级", "共识等级", "数量", "说明"], star_rows,
        widths=[12, 24, 10, 70],
    )
    row = write_section(ws, row, "处置建议", 9)
    for suggestion in (
        "• ★★★★★ 星条目：完全共识，可直接采纳结论。",
        "• ★★★★☆ 星条目：完全共识·字段异议，可采纳但建议核对字段细节。",
        "• ★★★☆☆ 星条目：多数共识，可采纳多数结论。",
        "• ★★☆☆☆ 星条目：多数共识·关键异议，少数涉及关键字段，建议人工复核少数意见。",
        "• 存在分歧或未形成共识的条目，建议人工逐条复核并做出最终判断。",
        "• 单一来源条目，结论仅供参考，建议人工确认。",
        "• 无匹配条目：匹配层未找到对应 EoICD 信号，需确认 SWHLR 是否属于 EoICD 接口范畴。",
    ):
        row = write_text_row(ws, row, suggestion, last_column=9)
    if facts.is_mock:
        row = write_text_row(ws, row, "模拟运行仅反映本次合成裁判的规范结果与星级，不代表实际模型调用。", last_column=9)
    ws.print_area = f"A1:I{row}"


def _adoption_sheet(wb, facts: TaskUsageFacts):
    ws = wb.create_sheet(ADOPTION_SHEET_TITLE)
    ws.sheet_view.showGridLines = False
    row = write_section(ws, 1, "按模型统计（实际采用）", 2)
    models = [[_safe_text(facts.public_label(m.instance_id)), m.adopted_requirement_count] for m in facts.models]
    if not models:
        models = [[ZERO_ADOPTED_TEXT, 0]]
    row = write_table(ws, row, ["实际采用模型", "实际采用需求数"], models, widths=[42, 18])
    row = write_section(ws, row, "按需求列示", 2)
    detail = []
    for req in facts.requirements:
        names = "、".join(facts.public_label(i) for i in req.adopted_order) or ZERO_ADOPTED_TEXT
        detail.append([_safe_text(req.requirement_id), _safe_text(names)])
    row = write_table(ws, row, ["需求编号", "实际采用模型"], detail or [["—", ZERO_ADOPTED_TEXT]], widths=[42, 60])
    return ws


def _write_dynamic(output_path: Path, rows, *, facts, include_consensus, summary_writer, reference_notes, include_adoption=False):
    raise_if_cancelled()
    wb = Workbook()
    ws = wb.active
    ws.title = "说明与统计"
    summary_writer(ws)
    sheets = [
        ("汇总", rows),
        ("不一致", [r for r in rows if normalize_status(r.status) == "inconsistent"]),
        ("待确认", [r for r in rows if normalize_status(r.status) == "needs_review"]),
        ("已覆盖", [r for r in rows if normalize_status(r.status) == "covered"]),
        ("无匹配", [r for r in rows if normalize_status(r.status) == "无匹配"]),
    ]
    for title, sheet_rows in sheets:
        write_detail_sheet(wb.create_sheet(title), sheet_rows, include_consensus=include_consensus)
    if include_adoption:
        _adoption_sheet(wb, facts)
    append_reference_sheet(wb, reference_notes)
    wb.properties.creator = "ICD工具原型"
    wb.properties.subject = "EoICD 与软件高层需求差异分析"
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))


def generate_dynamic_single_report(
    output_path, *, facts, model_id, multi_out, consensus_out, cases,
    system_name="", reference_notes=None,
):
    facts.public_label(model_id)  # only an actually adopted instance is renderable
    rows = _single_rows(facts, model_id, multi_out, consensus_out, cases)
    if any(r.case_id not in {req.case_id for req in facts.requirements if model_id in req.adopted_order} for r in rows):
        raise ValueError("single report row escaped canonical adoption")
    data = build_analysis_data(system_name=system_name)
    prepare_rows(rows, data)
    display = facts.public_label(model_id)
    generated_at = datetime.now(timezone.utc).isoformat()
    _write_dynamic(
        output_path, rows, facts=facts, include_consensus=False,
        summary_writer=lambda ws: _summary_single(ws, rows, facts=facts, display=display, generated_at=generated_at,
                                                  system_name=system_name, has_reference=bool(reference_notes)),
        reference_notes=reference_notes,
    )


def _sheet_title_for_model(facts: TaskUsageFacts, model_id: str, used: set[str]) -> str:
    """Excel-safe (<=31 chars, no []:*?/\\) unique sheet title for one model."""
    label = facts.public_label(model_id)
    cleaned = re.sub(r"[\[\]:*?/\\]", "_", label).strip(" '\t")
    cleaned = cleaned or model_id or "模型"
    candidate = cleaned[:31]
    if candidate.casefold() in used:
        digest = hashlib.sha256(model_id.encode("utf-8")).hexdigest()[:6]
        suffix = f"-{digest}"
        candidate = cleaned[: 31 - len(suffix)] + suffix
    counter = 2
    base = candidate
    while candidate.casefold() in used:
        suffix = f"-{counter}"
        candidate = base[: 31 - len(suffix)] + suffix
        counter += 1
    used.add(candidate.casefold())
    return candidate


def _write_single_models_summary(ws, *, rows_by_model, facts, generated_at, system_name, has_reference):
    widths = (24, 12, 12, 60, 18, 18, 12)
    ws.sheet_view.showGridLines = False
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    meta = [f"生成时间：{generated_at[:19]}"]
    if system_name:
        meta.insert(0, f"系统：{system_name}")
    if facts.is_mock:
        meta.append("运行方式：模拟运行（模拟合成数据，不代表实际模型调用）")
    row = write_summary_title(
        ws, title="EoICD 与 SWHLR 单模型差异分析报告", meta_lines=meta, last_column=7
    )
    if facts.is_mock:
        row = write_text_row(
            ws, row, "本报告为模拟运行结果，仅用于流程验证；模型采用情况按模拟事实列示。", last_column=7
        )
    row = write_section(ws, row, "判定分类说明", 7)
    for label, desc in _status_descriptions_for(has_reference):
        row = _write_label_desc(ws, row, label, desc, 7)
    row = write_text_row(
        ws,
        row,
        "说明：每个模型一张明细 sheet（名称见下方模型列表），仅列示该模型实例实际被采用的需求及有效判断；未参与的需求不形成判定行。",
        last_column=7,
    )
    for index, model in enumerate(facts.models, start=1):
        rows = rows_by_model[model.instance_id]
        display = facts.public_label(model.instance_id)
        row = write_section(ws, row, f"模型 {index}：{display}", 7)
        meta_parts = [f"实例：{model.instance_id}"]
        if model.configured_model:
            meta_parts.append(f"模型：{model.configured_model}")
        meta_parts.append("单模型")
        meta_parts.append(f"实际采用需求：{len(rows)} 条")
        row = write_text_row(ws, row, " ｜ ".join(meta_parts), last_column=7)
        counts = Counter(normalize_status(item.status) for item in rows)
        total = len(rows)
        data = [
            [
                status_label(key),
                counts.get(key, 0),
                f"{counts.get(key, 0) / total * 100:.1f}%" if total else "0%",
            ]
            for key in _STATUS_KEYS
        ]
        data.append(["合计", total, "100%" if total else "0%"])
        row = write_table(ws, row, ["判定结果", "数量", "占比"], data, widths=[20, 10, 10])
        row += 1
    ws.print_area = f"A1:G{row}"


def generate_dynamic_single_models_report(
    output_path, *, facts, multi_out, consensus_out, cases,
    system_name="", reference_notes=None,
):
    """One workbook: summary sheet + one detail sheet per actually adopted model."""
    if not facts.models:
        raise ValueError("single-model workbook requires at least one actually adopted model")
    rows_by_model = {}
    for model in facts.models:
        rows = _single_rows(facts, model.instance_id, multi_out, consensus_out, cases)
        allowed = {req.case_id for req in facts.requirements if model.instance_id in req.adopted_order}
        if any(r.case_id not in allowed for r in rows):
            raise ValueError("single report row escaped canonical adoption")
        data = build_analysis_data(system_name=system_name)
        prepare_rows(rows, data)
        rows_by_model[model.instance_id] = rows
    generated_at = datetime.now(timezone.utc).isoformat()
    wb = Workbook()
    ws = wb.active
    ws.title = "说明与统计"
    _write_single_models_summary(
        ws,
        rows_by_model=rows_by_model,
        facts=facts,
        generated_at=generated_at,
        system_name=system_name,
        has_reference=bool(reference_notes),
    )
    used_titles = {ws.title.casefold()}
    for model in facts.models:
        title = _sheet_title_for_model(facts, model.instance_id, used_titles)
        detail_ws = wb.create_sheet(title)
        write_detail_sheet(detail_ws, rows_by_model[model.instance_id], include_consensus=False)
    append_reference_sheet(wb, reference_notes)
    wb.properties.creator = "ICD工具原型"
    wb.properties.subject = "EoICD 与软件高层需求差异分析"
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))


def generate_dynamic_consensus_report(
    output_path, *, facts, multi_out, consensus_out, match_output, cases,
    system_name="", reference_notes=None, review_analysis_by_case=None,
):
    rows = _consensus_rows(facts, consensus_out, cases, review_analysis_by_case)
    # Ordinary reports carry the review finding only for genuine model output.
    # This flag is local presentation metadata, never serialized to a DTO.
    genuine_ids = {
        r.case_id for r in consensus_out.results
        if _review_is_model_generated(r) and not facts.is_mock
    }
    for row in rows:
        row.review_model_generated = row.case_id in genuine_ids
    rows = _append_no_match(rows, match_output)
    data = build_analysis_data(system_name=system_name)
    prepare_rows(rows, data)
    generated_at = datetime.now(timezone.utc).isoformat()
    _write_dynamic(
        output_path, rows, facts=facts, include_consensus=True,
        summary_writer=lambda ws: _summary_multi(ws, rows, facts=facts, generated_at=generated_at,
                                                 system_name=system_name, has_reference=bool(reference_notes)),
        reference_notes=reference_notes, include_adoption=True,
    )

# -*- coding: utf-8 -*-
"""Word generator: human-readable EoICD–SWHLR inconsistency report.

The report contains only entries whose final consensus status is
``inconsistent``.  It is intentionally narrative (one section per HLR) rather
than the wide judgment table used by ``consensus_word_generator``: the target
reader is the requirement / EoICD owner, not the AI-judgment reviewer.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from app.job_manager import raise_if_cancelled
from app.v4.doc_generators.docx_cells import row_cells
from app.v4.models import AnalysisReportBlock, AnalysisReportData, AnalysisReportEntry

_FONT = "微软雅黑"
_BLACK = RGBColor(0x00, 0x00, 0x00)


def _set_run_font(run, size: float = 10.5, bold: bool = False, color=_BLACK) -> None:
    run.font.name = _FONT
    run._element.rPr.rFonts.set(qn("w:eastAsia"), _FONT)
    run.font.size = Pt(size)
    run.bold = bold
    if color is not None:
        run.font.color.rgb = color


def _add_heading(doc, text: str, level: int, *, size: float | None = None):
    paragraph = doc.add_heading(level=level)
    run = paragraph.add_run(text)
    _set_run_font(
        run,
        size=size if size is not None else {1: 18, 2: 14, 3: 12}.get(level, 12),
        bold=True,
    )
    paragraph.paragraph_format.space_before = Pt(0 if level == 1 else (18 if level == 3 else 12))
    paragraph.paragraph_format.space_after = Pt(6)
    if level >= 2:
        paragraph.paragraph_format.keep_with_next = True
    return paragraph


def _add_body(doc, text: str, *, bold: bool = False, size: float = 10.5):
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    _set_run_font(run, size=size, bold=bold)
    paragraph.paragraph_format.space_after = Pt(5)
    paragraph.paragraph_format.line_spacing = 1.4
    if bold:
        paragraph.paragraph_format.keep_with_next = True
    return paragraph


def _add_labeled(doc, label: str, value: str) -> None:
    paragraph = doc.add_paragraph()
    label_run = paragraph.add_run(label)
    _set_run_font(label_run, size=11, bold=True)
    value_run = paragraph.add_run(value)
    _set_run_font(value_run, size=10.5)
    paragraph.paragraph_format.space_after = Pt(5)
    paragraph.paragraph_format.line_spacing = 1.4


def _add_bullet(doc, text: str) -> None:
    paragraph = doc.add_paragraph(style="List Bullet")
    run = paragraph.add_run(text)
    _set_run_font(run, size=10)
    paragraph.paragraph_format.space_after = Pt(3)
    paragraph.paragraph_format.line_spacing = 1.35


def _add_divider(doc) -> None:
    """条目不紧挨：用一条细横线把相邻的不一致需求分开。"""
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(4)
    paragraph.paragraph_format.space_after = Pt(10)
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "999999")
    p_bdr.append(bottom)
    # pBdr 在 OOXML 的 pPr 顺序里位于 spacing / jc 之前；按 schema 顺序插入，
    # 避免 Word 打开时触发“修复文档”。
    p_pr.insert_element_before(
        p_bdr,
        "w:shd",
        "w:tabs",
        "w:suppressAutoHyphens",
        "w:kinsoku",
        "w:wordWrap",
        "w:overflowPunct",
        "w:topLinePunct",
        "w:autoSpaceDE",
        "w:autoSpaceDN",
        "w:bidi",
        "w:adjustRightInd",
        "w:snapToGrid",
        "w:spacing",
        "w:ind",
        "w:contextualSpacing",
        "w:mirrorIndents",
        "w:suppressOverlap",
        "w:jc",
        "w:textDirection",
        "w:textAlignment",
        "w:textboxTightWrap",
        "w:outlineLvl",
        "w:divId",
        "w:cnfStyle",
        "w:rPr",
        "w:sectPr",
        "w:pPrChange",
    )


def _set_table_layout_fixed(table, widths: list[float]) -> None:
    """Lock column widths; python-docx cell.width alone is only a hint."""
    tbl = table._tbl
    tblPr = tbl.tblPr
    if tblPr is None:
        tblPr = OxmlElement("w:tblPr")
        tbl.insert(0, tblPr)

    tblW = tblPr.find(qn("w:tblW"))
    if tblW is None:
        tblW = OxmlElement("w:tblW")
        tblPr.append(tblW)
    tblW.set(qn("w:w"), "5000")
    tblW.set(qn("w:type"), "pct")

    tblLayout = tblPr.find(qn("w:tblLayout"))
    if tblLayout is None:
        tblLayout = OxmlElement("w:tblLayout")
        tblPr.append(tblLayout)
    tblLayout.set(qn("w:type"), "fixed")

    tblGrid = tbl.find(qn("w:tblGrid"))
    if tblGrid is not None:
        for gridCol in list(tblGrid):
            tblGrid.remove(gridCol)
        for width in widths:
            gridCol = OxmlElement("w:gridCol")
            gridCol.set(qn("w:w"), str(int(width * 567)))
            tblGrid.append(gridCol)


def _style_header_row(table, headers: list[str]) -> None:
    cells = row_cells(table.rows[0])
    for index, header in enumerate(headers):
        cell = cells[index]
        cell.text = ""
        paragraph = cell.paragraphs[0]
        run = paragraph.add_run(header)
        _set_run_font(run, size=9, bold=True)
        shading = cell._element.get_or_add_tcPr()
        shd = shading.makeelement(
            qn("w:shd"),
            {qn("w:fill"): "EDEDED", qn("w:val"): "clear"},
        )
        shading.insert(0, shd)


def _set_cell_text(cell, text: str, *, size: float = 9, bold: bool = False) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    run = paragraph.add_run(text)
    _set_run_font(run, size=size, bold=bold)


_CN_TZ = timezone(timedelta(hours=8))


def _report_date(generated_at: str) -> str:
    try:
        normalized = generated_at.replace("Z", "+00:00")
        value = datetime.fromisoformat(normalized)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(_CN_TZ).strftime("%Y 年 %m 月 %d 日")
    except Exception:  # noqa: BLE001 — 时间格式异常时退化为日期切片
        return generated_at[:10] if generated_at else "—"


def _entry_heading(entry: AnalysisReportEntry, seq: int) -> str:
    block = entry.blocks[0] if entry.blocks else None
    parts: list[str] = []
    if block is not None:
        if block.label:
            label = block.label.strip()
            if label.isdigit():
                label = f"L{label}"
            parts.append(label)
        if block.signal_family:
            parts.append(block.signal_family)
        suffix = " ".join(parts)
        if block.direction:
            suffix = f"{suffix}（{block.direction}）" if suffix else f"（{block.direction}）"
    else:
        suffix = ""
    if len(entry.blocks) > 1:
        suffix = f"{suffix} 等 {len(entry.blocks)} 个 EoICD 块" if suffix else f"{len(entry.blocks)} 个 EoICD 块"
    return f"{seq}. {entry.hlr_id}　{suffix}".rstrip()


_ATTRIBUTE_ORDER = [
    "BitOffsetWithinDS",
    "BitOffsetWithinMsg",
    "ParameterSize",
    "DataFormatType",
    "FullScaleRngMin",
    "FullScaleRngMax",
    "FuncRngMin",
    "FuncRngMax",
    "LsbRes",
    "Units",
    "CodedSet",
    "OneState",
    "ZeroState",
    "Label",
    "SDIExpected",
    "SSM",
    "TransmissionIntervalMinimum",
]


def _ordered_attributes(block: AnalysisReportBlock) -> list[tuple[str, str]]:
    indexed = {name: index for index, name in enumerate(_ATTRIBUTE_ORDER)}
    return sorted(
        block.attributes.items(),
        key=lambda item: (indexed.get(item[0], len(_ATTRIBUTE_ORDER)), item[0]),
    )


def _format_attributes(block: AnalysisReportBlock) -> str:
    if not block.attributes:
        return "（未提供关键属性）"
    return "；".join(f"{name}={value}" for name, value in _ordered_attributes(block))


def _format_sub_signals(block: AnalysisReportBlock) -> str:
    rows: list[str] = []
    for item in block.sub_signals[:12]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("dp_name") or "").strip() or "（未命名字信号）"
        fields: list[str] = []
        for key in ("bit_offset", "size", "dtype"):
            value = item.get(key)
            if value not in (None, ""):
                fields.append(f"{key}={value}")
        for key in ("coded_set", "one_state", "zero_state"):
            value = item.get(key)
            if value not in (None, ""):
                fields.append(f"{key}={value}")
        rows.append(f"{name}（{'，'.join(fields)}）" if fields else name)
    if not rows:
        return ""
    suffix = f" 等 {len(block.sub_signals)} 个子信号" if len(block.sub_signals) > 12 else ""
    return "子信号：" + "；".join(rows) + suffix


def _source_display(data: AnalysisReportData, source: str) -> str:
    lowered = source.strip().lower()
    if lowered.startswith("publisher") and data.publisher_file:
        return data.publisher_file
    if lowered.startswith("subscriber") and data.subscriber_file:
        return data.subscriber_file
    return source


def _add_eoicd_block(doc, block: AnalysisReportBlock, data: AnalysisReportData) -> None:
    path: list[str] = []
    if block.sources:
        path.append("、".join(_source_display(data, source) for source in block.sources))
    if block.bus_types:
        path.append(" / ".join(block.bus_types))
    if block.words:
        path.append("A429 字 " + "、".join(block.words))
    if block.block_key:
        path.append("参数 " + block.block_key)
    _add_body(doc, " → ".join(path) if path else block.block_key)
    _add_body(doc, _format_attributes(block))
    sub_signals = _format_sub_signals(block)
    if sub_signals:
        _add_body(doc, sub_signals)


_MAX_BLOCKS_PER_ENTRY = 8


def _blocks_for_display(
    entry: AnalysisReportEntry,
) -> tuple[list[AnalysisReportBlock], int]:
    """优先展示差异明细点名的 Block，最多 8 个，避免报告被宽匹配撑爆。"""
    detail_text = " ".join(
        attr.detail for attr in entry.inconsistent_attributes if attr.detail
    )
    mentioned = [
        block
        for block in entry.blocks
        if block.block_key and block.block_key in detail_text
    ]
    mentioned_keys = {block.block_key for block in mentioned}
    ordered = mentioned + [
        block for block in entry.blocks if block.block_key not in mentioned_keys
    ]
    return ordered[:_MAX_BLOCKS_PER_ENTRY], max(
        0, len(ordered) - _MAX_BLOCKS_PER_ENTRY
    )


def _add_entry(
    doc,
    entry: AnalysisReportEntry,
    seq: int,
    data: AnalysisReportData,
) -> None:
    _add_heading(doc, _entry_heading(entry, seq), level=3)

    if entry.difference_type:
        _add_labeled(doc, "差异类型：", entry.difference_type)

    _add_body(doc, "需求", bold=True, size=11)
    _add_body(doc, entry.hlr_content or "（需求正文为空）")
    rationale = entry.hlr_rationale.strip()
    if rationale and rationale.lower() != "n/a":
        _add_body(doc, f"基本原理：{rationale}")

    _add_body(doc, "EoICD", bold=True, size=11)
    if entry.blocks:
        blocks, omitted = _blocks_for_display(entry)
        for block in blocks:
            _add_eoicd_block(doc, block, data)
        if omitted:
            _add_body(doc, f"其余 {omitted} 个 EoICD 块略。")
    else:
        _add_body(doc, "现有匹配结果未包含可复述的 EoICD 定义。")

    _add_body(doc, "不一致性分析", bold=True, size=11)
    analysis = entry.analysis.strip() or "现有分析未提供可复述的差异说明，建议人工复核。"
    for paragraph in analysis.split("\n\n"):
        text = paragraph.strip()
        if text:
            _add_body(doc, text)


def generate_analysis_report(
    data: AnalysisReportData,
    output_path,
    *,
    total_tokens: Optional[int] = None,
) -> None:
    """Write the human-readable inconsistency report DOCX."""
    doc = Document()

    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = _FONT
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), _FONT)

    # ── Title ──
    title = _add_heading(doc, data.system_name or "软件高层需求", level=1, size=18)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle = _add_heading(
        doc, "软件高层需求与 EoICD 不一致性分析", level=1, size=16
    )
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # ── 说明 ──
    _add_heading(doc, "说明", level=2)
    _add_bullet(doc, f"需求来源：{data.hlr_file or 'SWHLR 需求文件'}。")

    sources = [
        name for name in (data.publisher_file, data.subscriber_file) if name
    ]
    if sources:
        _add_bullet(doc, f"比对基准：{'、'.join(sources)}。")
    else:
        _add_bullet(doc, "比对基准：EoICD 发布/订阅接口控制表。")

    _add_bullet(
        doc,
        f"分析范围：仅列出判定为“不一致”的 {data.inconsistent_count} 条需求；"
        "待确认与无匹配条目不在本报告范围内。",
    )
    _add_bullet(doc, f"日期：{_report_date(data.generated_at)}。")
    _add_bullet(
        doc,
        "位编号约定：连续位段内，位号较小一端为 LSB、位号较大一端为 MSB；"
        "EoICD 中 BitOffsetWithinDS / BitOffsetWithinMsg 为位段起始偏移，"
        "ParameterSize 为位宽。",
    )
    _add_bullet(
        doc,
        "分析口径：仅比对 SWHLR 明确写出的技术声明；未提及属性不作为不一致依据；"
        "本报告只陈述事实差异，不下“应以哪侧为准”的结论。",
    )

    fallback_count = sum(
        1 for entry in data.entries if entry.narrative_source == "fallback"
    )
    if fallback_count:
        _add_bullet(
            doc,
            f"说明：{fallback_count} 条条目的分析文字因模型调用未成功而采用规则生成。",
        )
    if data.mock:
        _add_bullet(doc, "说明：本任务在 MOCK 模式下运行，分析文字为规则生成。")
    if total_tokens is not None:
        _add_bullet(doc, f"总 Token 用量: {total_tokens:,}")

    # ── 条目统计 ──
    _add_heading(doc, "条目统计", level=2)
    _add_body(
        doc,
        f"需求与 EoICD 存在不一致的条目共 {data.inconsistent_count} 条，"
        f"摘自 {data.total_hlr} 条软件高层需求（SWHLR）。",
    )

    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _style_header_row(table, ["类别", "条数", "需求编号"])
    row = table.add_row()
    cells = row_cells(row)
    _set_cell_text(cells[0], "不一致", bold=True)
    _set_cell_text(cells[1], str(data.inconsistent_count))
    ids = "、".join(entry.hlr_id for entry in data.entries) or "—"
    _set_cell_text(cells[2], ids, size=8)
    for row_obj in table.rows:
        cells = row_cells(row_obj)
        cells[0].width = Cm(2.5)
        cells[1].width = Cm(2.0)
        cells[2].width = Cm(12.0)
    _set_table_layout_fixed(table, [2.5, 2.0, 12.0])

    # ── 不一致明细 ──
    _add_heading(doc, f"一、不一致（{data.inconsistent_count} 条）", level=2)
    if not data.entries:
        _add_body(doc, "本次分析未发现判定为不一致的条目。")
    else:
        for seq, entry in enumerate(data.entries, start=1):
            if seq % 20 == 0:
                raise_if_cancelled()
            if seq > 1:
                _add_divider(doc)
            _add_entry(doc, entry, seq, data)

    # 末尾免责声明：与正文用细线隔开，并加粗提示。
    _add_divider(doc)
    _add_body(
        doc,
        "本报告仅用于辅助需求整理与差异分析，不替代人工工程判断；"
        "相关结论需由需求方与 EoICD 编制方确认。",
        bold=True,
        size=11,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    print(f"  Analysis report: {output_path}")

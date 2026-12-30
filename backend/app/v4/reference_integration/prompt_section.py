# -*- coding: utf-8 -*-
"""Safe reference prompt section shared by reverse judge / review / re-review.

Only the authorized model view, the ``judge.explicit`` / ``judge.inherited``
technical assertion channels and the coverage ledger from the unit reference
context are rendered.  ``report`` data is deliberately ignored here because it
may contain source names or raw values that are not model-authorized.  Empty
or missing contexts render to an empty string so the no-reference path stays
byte-for-byte unchanged; contexts without nonempty judge entries render exactly
as before (ADR-015 A1).
"""
from __future__ import annotations

from typing import Any

from app.v4.reference_integration.gap_semantics import (
    PROVENANCE_SUMMARY_TITLE,
    is_provenance_only_missing,
    provenance_summary_lines,
)
from app.v4.reference_integration.inherited_judge import (
    JUDGE_FIXED_NOTICE,
    JUDGE_SECTION_TITLE,
    render_inherited_judge_lines,
)
from app.v4.reference_integration.reference_judge import (
    render_explicit_judge_lines,
)

SECTION_TITLE = "## 引用证据约束与未决项"

_FIXED_RULES = (
    "以下规则由引用解析结果提供，仅用于约束本次判定：",
    "- 只有“已确认的强制约束”具有覆盖约束力；辅助说明不得单独作为“已覆盖”的依据。",
    "- 辅助说明中的引用表/接口定义内容必须与 EoICD 匹配块逐项对照；发现属性、数值、单位、"
    "位宽、位偏移、周期、格式、状态等与 EoICD 不一致时必须如实列为不一致并说明差异，"
    "不得因属于辅助说明而忽略；无法对应或 EoICD 未定义的属性不得猜测为不一致。",
    "- 参考性引用不参与强制比较，仅用于理解背景。",
    "- 不得猜测未提供的属性或版本；不得选取对判定更有利的解释。",
    "- 存在强制约束未决缺口、来源核对不完整、行遗漏/重复或来源未获准用于模型判断时，"
    "不得判为已覆盖。",
    "- 已证实的差异应优先列明并保留未核实项；不得用未核实证据推翻已证实差异。",
)

_A1_FIXED_RULES = (
    "以下规则由引用解析结果提供，仅用于约束本次判定：",
    "- 父级显式引用与章节继承引用中已核实的字段、值及技术内容属于需求侧技术断言，"
    "应与匹配 EoICD 块逐项对照。",
    "- 属性、数值、单位、位宽、位偏移、周期、格式、状态及内容语义等已证实矛盾必须列为不一致，"
    "不得因来源、辅助说明、只读、继承或正文未复述而忽略或降格。",
    "- 未命中、部分提取、pointer-only、抽取诊断、无法对应、EoICD 未定义属性、"
    "坐标基准差异或语义等价表述，均不得猜测为矛盾，也不得单独据此改判，应保留为未核实缺口。",
    "- 既有强制约束未决缺口、来源核对不完整、行遗漏/重复或来源未获准用于模型判断时，"
    "不得判为已覆盖。",
    "- 已证实矛盾优先列明并保留未核实项；不得猜测未提供的属性或版本，"
    "不得选取对判定更有利的解释。",
    "- 引用文件技术内容与 EoICD 核对一致时，可以作为覆盖判断的支持依据。",
)

_A1_OUTPUT_TITLE = "### 引用侧矛盾输出要求"

_A1_OUTPUT_RULES = (
    "- 仅已证实矛盾可填入输出字段 `reference_conflicts`（数组；无已证实矛盾时为 `[]`）；"
    "未核实缺口不得填入。",
    "- 每项固定为 JSON 对象："
    '{"attribute":"属性或核对项","detail":"已证实差异说明",'
    '"providers":["真实裁判名称"],"origin":"来源说明"}。',
    "- `providers` 必须使用本次裁判列表中真实存在的 provider 名称，不得编造。",
    "- 未命中、部分提取、pointer-only、诊断、无法对应、EoICD 未定义属性、"
    "坐标基准差异或语义等价等未核实缺口不得填入 `reference_conflicts`。",
    "- 当 `reference_conflicts` 非空时，最终 `final_coverage_status` 必须为 "
    "`inconsistent`，并同步将对应矛盾写入 `inconsistent_attributes`。",
)

_GAP_TEXT = {
    "MISSING": "引用对象或引用证据缺失",
    "CONFLICT": "引用来源之间存在冲突",
    "AMBIGUOUS": "引用对象存在歧义",
    "UNSUPPORTED": "引用无法得到来源证据支撑",
    "PARTIAL": "引用仅部分确认",
    "UNCONFIRMED": "引用尚未确认",
    "MODEL_DISALLOWED": "相关来源未获准用于模型判断",
    "REPORT_DISALLOWED": "相关来源未获准用于报告展示",
    "MISSING_ROWS": "存在未处理的预期来源行",
    "DUPLICATE_ROWS": "存在重复逻辑行",
    "DUPLICATE_ROW_KEY": "存在重复物理行",
    "OUT_OF_SCOPE_ROWS": "存在超出范围的行",
    "UNRESOLVED": "存在未解决引用缺口",
    "UNMATCHED_UNIT": "存在未匹配的分析单元",
    "MODEL_ERROR": "存在模型调用失败",
    "UNIT_ERROR": "存在未成功的裁判结果",
    "UNIT_NEEDS_REVIEW": "存在需复核的分析单元",
    "CONFIRMED_DIFFERENCE": "存在已证实差异",
}

_ROLE_TEXT = {
    "normative": "强制约束缺口",
    "explanatory": "辅助说明缺口",
    "referential": "参考性引用缺口",
    "coverage": "核对覆盖缺口",
}

_ROLE_ORDER = ("normative", "coverage", "explanatory", "referential")


def _clean(value: Any) -> str:
    text = str(value if value is not None else "")
    return " ".join(text.replace("\r", " ").replace("\n", " ").split())


def _safe_code(code: Any) -> str:
    text = _clean(code).upper()
    if not text:
        return "UNKNOWN"
    if all(ch.isalnum() or ch == "_" for ch in text):
        return text[:48]
    return "UNKNOWN"


def _format_constraint(entry: Any) -> str:
    if not isinstance(entry, dict):
        return ""
    attribute = _clean(entry.get("attribute"))
    value = _clean(entry.get("value"))
    unit = _clean(entry.get("unit"))
    if not attribute and not value:
        return ""
    piece = f"{attribute}={value}" if attribute else value
    if unit:
        piece = f"{piece} {unit}"
    subject = _clean(entry.get("subject"))
    if subject:
        piece = f"{subject}：{piece}"
    return piece


def _constraint_piece(entry: Any) -> str:
    if not isinstance(entry, dict):
        return ""
    attribute = _clean(entry.get("attribute"))
    value = _clean(entry.get("value"))
    unit = _clean(entry.get("unit"))
    if not attribute and not value:
        return ""
    piece = f"{attribute}={value}" if attribute else value
    if unit:
        piece = f"{piece} {unit}"
    return piece


def _constraints(entries: Any) -> list[str]:
    result: list[str] = []
    if not isinstance(entries, list):
        return result
    slots: list[tuple[str, list[str], set[str]]] = []
    subject_slots: dict[str, tuple[str, list[str], set[str]]] = {}
    plain_seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        piece = _constraint_piece(entry)
        if not piece:
            continue
        subject = _clean(entry.get("subject"))
        if not subject:
            if piece not in plain_seen:
                plain_seen.add(piece)
                slots.append(("", [piece], set()))
            continue
        slot = subject_slots.get(subject)
        if slot is None:
            slot = (subject, [], set())
            subject_slots[subject] = slot
            slots.append(slot)
        if piece not in slot[2]:
            slot[2].add(piece)
            slot[1].append(piece)
    for subject, pieces, _seen in slots:
        if not pieces:
            continue
        joined = "；".join(pieces)
        result.append(f"{subject}：{joined}" if subject else joined)
    return result


def _dedupe_gaps(gaps: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[tuple[str, str]] = set()
    result: list[tuple[str, str]] = []
    for pair in gaps:
        if pair not in seen:
            seen.add(pair)
            result.append(pair)
    role_rank = {role: i for i, role in enumerate(_ROLE_ORDER)}
    result.sort(key=lambda item: (role_rank.get(item[1], 99), item[0]))
    return result


def _context_gaps(context: dict) -> list[tuple[str, str]]:
    """Return safe (code, role) pairs from the model view and coverage ledger."""
    gaps: list[tuple[str, str]] = []
    model = context.get("model")
    if isinstance(model, dict):
        raw_gaps = model.get("gaps")
        if isinstance(raw_gaps, list):
            for gap in raw_gaps:
                if not isinstance(gap, dict):
                    continue
                code = _safe_code(gap.get("code"))
                role = _clean(gap.get("role")).lower()
                if role not in _ROLE_TEXT:
                    role = "normative"
                gaps.append((code, role))
    coverage = context.get("coverage")
    if isinstance(coverage, dict):
        raw_codes = coverage.get("gap_codes")
        if isinstance(raw_codes, list):
            for raw in raw_codes:
                gaps.append((_safe_code(raw), "coverage"))
        if coverage.get("complete") is False:
            gaps.append(("MISSING_ROWS", "coverage") if not raw_codes_has_missing(coverage) else ("UNRESOLVED", "coverage"))
    if context.get("critical_unresolved") is True and not any(
        role == "normative" for _, role in gaps
    ):
        gaps.append(("UNRESOLVED", "normative"))
    return _dedupe_gaps(gaps)


def raw_codes_has_missing(coverage: dict) -> bool:
    raw = coverage.get("gap_codes")
    return isinstance(raw, list) and any(_safe_code(c) == "MISSING_ROWS" for c in raw)


def _gap_line(code: str, role: str) -> str:
    text = _GAP_TEXT.get(code, "引用信息存在未决项")
    return f"- [{_ROLE_TEXT.get(role, '引用缺口')}] {code}：{text}"


def _render_coverage(coverage: Any) -> list[str]:
    if not isinstance(coverage, dict):
        return []
    expected = coverage.get("expected_rows")
    processed = coverage.get("processed_rows")
    unmatched = coverage.get("unmatched_rows")
    pending = coverage.get("pending_rows")
    duplicate_rows = coverage.get("duplicate_rows")
    duplicate_keys = coverage.get("duplicate_row_keys")
    out_of_scope = coverage.get("out_of_scope_rows")
    complete = coverage.get("complete")
    if all(v is None for v in (
        expected, processed, unmatched, pending, duplicate_rows,
        duplicate_keys, out_of_scope, complete,
    )):
        return []
    lines = [
        "- 来源行核对："
        f"预期 {expected if isinstance(expected, int) else '未知'} 行，"
        f"已处理 {processed if isinstance(processed, int) else '未知'} 行，"
        f"未处理 {unmatched if isinstance(unmatched, int) else '未知'} 行，"
        f"待处理 {pending if isinstance(pending, int) else '未知'} 行，"
        f"重复逻辑行 {duplicate_rows if isinstance(duplicate_rows, int) else '未知'}，"
        f"重复物理行 {duplicate_keys if isinstance(duplicate_keys, int) else '未知'}，"
        f"越界行 {out_of_scope if isinstance(out_of_scope, int) else '未知'}，"
        f"核对完整：{'是' if complete is True else '否'}"
    ]
    return lines


_PROVENANCE_TITLE = "### 非阻断来源说明（仅溯源，不单独阻断）"

_PROVENANCE_POLICY = (
    "以下为来源溯源事实，不是强制约束缺口或未核实项；请按断言的实际依赖作实质判断：",
    "- 来源缺失只说明原始外部材料未随附，不得仅因该文件缺失就判为待确认"
    "（needs_review），也不得自动推定需求已满足。",
    "- 仅作背景、出处标注或不可执行的提及，只作信息性溯源，不单独阻断。",
    "- 对明确采用的外部内容，须实质审查其中每项影响技术结论的断言：若其可由本次提供的"
    "权威 EoICD 及已确认证据独立核实，且没有已证实矛盾，则原始外部文件缺失仅作来源说明，"
    "不构成强制缺口，也不单独阻断 covered。",
    "- 若判断某项实质断言必须依赖未提供的外部内容，且本次证据不能独立核实，则保留该项"
    "真实未核实缺口并判 needs_review；不得猜测缺失内容或默认满足。",
    "- 已证实的属性、数值、单位、位宽、位偏移、周期、格式、状态或语义矛盾始终优先判为"
    " inconsistent，不因此降格或隐藏。",
    "- 其他强制约束未决缺口、权限限制、覆盖不完整、提取警告和模型失败仍按既有严格规则"
    "阻断；只有所有实质断言已核实且无其他阻断项时才可判 covered，不得仅凭来源说明判 covered。",
)


def _render_provenance_section(context: dict) -> list[str]:
    lines = provenance_summary_lines(context)
    if not lines:
        return []
    return ["", _PROVENANCE_TITLE, *lines, *_PROVENANCE_POLICY]


def _render_legacy_reference_prompt_section(context: dict) -> str:
    """Render the pre-A1 prompt section (byte-for-byte legacy path)."""
    if not isinstance(context, dict) or not context:
        return ""
    parts: list[str] = [SECTION_TITLE]
    parts.extend(_FIXED_RULES)
    status = _clean(context.get("status")) or "none"
    parts.append(f"- 引用解析状态：{status}")
    parts.append(
        "- 关键未决标记："
        + ("是" if context.get("critical_unresolved") is True else "否")
    )

    model = context.get("model") if isinstance(context.get("model"), dict) else {}
    normative = _constraints(model.get("normative"))
    auxiliary = _constraints(model.get("auxiliary"))
    parts.append("")
    parts.append("### 已确认的强制约束（参与差异判断）")
    if normative:
        parts.extend(f"- {item}" for item in normative)
    else:
        parts.append("- 无")
    parts.append("")
    parts.append("### 辅助说明（非强制）")
    if auxiliary:
        parts.append("以下内容不得单独作为“已覆盖”依据，但必须与 EoICD 匹配块对照；发现不一致须如实报告。")
        parts.extend(f"- {item}" for item in auxiliary)
    else:
        parts.append("- 无")

    judge = context.get("judge")
    inherited_judge = judge.get("inherited") if isinstance(judge, dict) else None
    judge_lines = (
        render_inherited_judge_lines(inherited_judge)
        if isinstance(inherited_judge, list) and inherited_judge
        else []
    )
    if judge_lines:
        parts.append("")
        parts.append(JUDGE_SECTION_TITLE)
        parts.append(JUDGE_FIXED_NOTICE)
        parts.extend(judge_lines)

    gaps = _context_gaps(context)
    parts.append("")
    parts.append("### 未决项与引用缺口")
    if gaps:
        parts.extend(_gap_line(code, role) for code, role in gaps)
    else:
        parts.append("- 无")

    coverage_lines = _render_coverage(context.get("coverage"))
    if coverage_lines:
        parts.append("")
        parts.append("### 来源行核对")
        parts.extend(coverage_lines)

    parts.extend(_render_provenance_section(context))

    parts.append("")
    parts.append(
        "请严格遵守以上引用约束：不得仅凭有利解释判为已覆盖；存在强制未决缺口或核对不完整时"
        "不得判为已覆盖；已证实差异优先列明并保留未核实项。"
    )
    return "\n".join(parts)


def render_reference_prompt_section(
    context: dict | None,
    *,
    for_consensus: bool = False,
) -> str:
    """Render the reference section; legacy contexts stay byte-identical."""
    if not isinstance(context, dict) or not context:
        return ""
    judge = context.get("judge")
    judge = judge if isinstance(judge, dict) else {}
    explicit_entries = judge.get("explicit")
    inherited_entries = judge.get("inherited")
    has_explicit = isinstance(explicit_entries, list) and bool(explicit_entries)
    has_inherited = isinstance(inherited_entries, list) and bool(inherited_entries)
    if not has_explicit and not has_inherited:
        return _render_legacy_reference_prompt_section(context)

    parts: list[str] = [SECTION_TITLE]
    parts.extend(_A1_FIXED_RULES)
    status = _clean(context.get("status")) or "none"
    parts.append(f"- 引用解析状态：{status}")
    parts.append(
        "- 关键未决标记："
        + ("是" if context.get("critical_unresolved") is True else "否")
    )

    model = context.get("model") if isinstance(context.get("model"), dict) else {}
    normative = _constraints(model.get("normative"))
    parts.append("")
    parts.append("### 已确认的强制约束（参与差异判断）")
    if normative:
        parts.extend(f"- {item}" for item in normative)
    else:
        parts.append("- 无")

    explicit_lines = (
        render_explicit_judge_lines(explicit_entries) if has_explicit else []
    )
    inherited_lines = (
        render_inherited_judge_lines(inherited_entries) if has_inherited else []
    )
    parts.append("")
    parts.append("### 引用文件技术内容（需求侧技术断言）")
    parts.append("#### 父级显式引用")
    if explicit_lines:
        parts.extend(explicit_lines)
    else:
        parts.append("- 无")
    parts.append("#### 章节继承引用")
    if inherited_lines:
        parts.append(JUDGE_FIXED_NOTICE)
        parts.extend(inherited_lines)
    else:
        parts.append("- 无")

    gaps = _context_gaps(context)
    parts.append("")
    parts.append("### 未决项与引用缺口")
    if gaps:
        parts.extend(_gap_line(code, role) for code, role in gaps)
    else:
        parts.append("- 无")

    coverage_lines = _render_coverage(context.get("coverage"))
    if coverage_lines:
        parts.append("")
        parts.append("### 来源行核对")
        parts.extend(coverage_lines)

    parts.extend(_render_provenance_section(context))

    if for_consensus is True:
        parts.append("")
        parts.append(_A1_OUTPUT_TITLE)
        parts.extend(_A1_OUTPUT_RULES)

    parts.append("")
    parts.append(
        "请严格遵守以上规则：将引用文件中已核实的技术内容视为需求侧技术断言，"
        "并与匹配 EoICD 块逐项对照；已证实矛盾必须列为不一致，"
        "不得因来源或正文未复述而忽略或降格；未核实缺口不得猜测为矛盾或单独据此改判；"
        "存在强制未决缺口或核对不完整时不得判为已覆盖；已证实矛盾优先保留。"
    )
    return "\n".join(parts)


def reference_context_for_case(case: Any) -> dict | None:
    """Read ``hlr_requirement.reference_context`` from a ReverseCase (or dict)."""
    if case is None:
        return None
    hlr_req = (
        case.get("hlr_requirement") if isinstance(case, dict)
        else getattr(case, "hlr_requirement", None)
    )
    if not isinstance(hlr_req, dict):
        return None
    context = hlr_req.get("reference_context")
    if isinstance(context, dict) and context:
        return context
    return None


def review_context_by_case_id(cases: list[Any]) -> dict[str, dict]:
    """Map case_id -> non-empty reference_context for consensus review."""
    mapping: dict[str, dict] = {}
    for case in cases or []:
        case_id = case.get("case_id") if isinstance(case, dict) else getattr(case, "case_id", "")
        context = reference_context_for_case(case)
        if isinstance(case_id, str) and case_id and context:
            mapping[case_id] = context
    return mapping


def render_reference_gap_summary(
    context_or_contexts: Any,
    extra_codes: list[str] | None = None,
) -> str:
    """Compact safe summary of unverified reference gaps for analysis text.

    Never reads ``report`` content.  Returns ``""`` when there is nothing to
    retain.
    """
    contexts: list[dict] = []
    if isinstance(context_or_contexts, dict):
        if context_or_contexts:
            contexts.append(context_or_contexts)
    elif isinstance(context_or_contexts, list):
        contexts.extend(c for c in context_or_contexts if isinstance(c, dict) and c)

    lines: list[str] = []
    seen: set[str] = set()
    provenance_lines: list[str] = []
    seen_provenance: set[str] = set()
    for context in contexts:
        for code, role in _context_gaps(context):
            line = _gap_line(code, role)
            if line not in seen:
                seen.add(line)
                lines.append(line)
        coverage = context.get("coverage")
        if isinstance(coverage, dict) and not is_provenance_only_missing(context):
            for line in _render_coverage(coverage):
                if line not in seen:
                    seen.add(line)
                    lines.append(line)
        for line in provenance_summary_lines(context):
            if line not in seen_provenance:
                seen_provenance.add(line)
                provenance_lines.append(line)
    for raw in extra_codes or []:
        code = _safe_code(raw)
        role = "coverage" if code in {
            "MISSING_ROWS", "DUPLICATE_ROWS", "DUPLICATE_ROW_KEY", "OUT_OF_SCOPE_ROWS"
        } else "normative"
        line = _gap_line(code, role)
        if line not in seen:
            seen.add(line)
            lines.append(line)
    sections: list[str] = []
    if lines:
        sections.append("【未核实项 / 引用核对缺口】\n" + "\n".join(lines))
    if provenance_lines:
        sections.append(PROVENANCE_SUMMARY_TITLE + "\n" + "\n".join(provenance_lines))
    return "\n\n".join(sections)

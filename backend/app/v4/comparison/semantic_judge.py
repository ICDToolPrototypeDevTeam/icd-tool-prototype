# -*- coding: utf-8 -*-
"""Semantic judge: calls LLM via abstraction layer to judge each case."""

from __future__ import annotations

import json
import re
import time

import requests

from app.v4.llm.deadline import Deadline
from app.v4.llm.streaming import (
    StreamAborted,
    StreamHTTPError,
    StreamInterrupted,
)
from app.v4.matching.glossary_index import append_glossary_section
from app.v4.comparison.ssm_knowledge import append_ssm_knowledge
from app.v4.matching.hlr_classifier import (
    extract_bit_fields,
    extract_bit_range_assertions,
    extract_bit_value_assertions,
)
from app.v4.models import ReverseCase, ReverseJudgmentResult
from app.v4.reference_integration.prompt_section import (
    reference_context_for_case,
    render_reference_prompt_section,
)

# 调用参数指纹：既用于实际调用，也编入缓存 key（llm_cache.compute_key）。
# 改这里 ⇒ key 变化 ⇒ 旧缓存自动失效。
REVERSE_JUDGE_PARAMS = {"temperature": 0.1, "max_tokens": 8192}


def _to_float(v) -> float | None:
    """Parse a display string like '-512' / '12 Bits' / '1000 ms' to float."""
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group()) if m else None


def _append_bnr_sign_derivation(parts: list[str], merged: dict) -> None:
    """If the merged data-field attrs prove a signed BNR field (negative
    FullScaleRngMin), state the arithmetic consequence: the field is two's
    complement and its top physical bit is the sign bit.

    Pure derivation from the block's own numbers — a 12-bit field with
    LSB 0.25 unsigned can only span 0..1023.75, so a range min of -512
    forces signedness; the sign bit of two's complement is the MSB.
    """
    if not merged:
        return
    if str(merged.get("DataFormatType", "")).strip() != "BNR":
        return
    rng_min = _to_float(merged.get("FullScaleRngMin"))
    offset = _to_float(merged.get("BitOffsetWithinDS"))
    size = _to_float(merged.get("ParameterSize"))
    if rng_min is None or rng_min >= 0 or offset is None or size is None:
        return
    top_phys = int(offset + size)
    top_off = int(top_phys - 1)
    parts.append(
        f"- [推导] 数据字段 offset={int(offset)}, size={int(size)} ⇒ 覆盖物理第"
        f"{int(offset) + 1}~{top_phys}位；FullScaleRngMin={merged.get('FullScaleRngMin')} < 0 "
        f"(无符号 {int(size)} 位×LsbRes 只能取非负值) ⇒ 该字段为二进制补码有符号数，"
        f"最高位(0基 offset={top_off}，物理第{top_phys}位)为符号位，已包含在 "
        f"ParameterSize={merged.get('ParameterSize')} 之内。"
    )


def _append_sdi_layout_note(
    parts: list[str], merged: dict, proto_fields: list[dict] | None
) -> None:
    """Explain the word's SDI field when the block exposes it (anchor or
    ``SDIExpected``).

    ``SDIExpected`` is a per-channel expected-value list (e.g. "0/-1/-1/0"),
    where ``-1`` means that channel does not constrain SDI. Left as a bare
    merged attribute, judges read it as an undefined value and report the
    SDI bits (physical 9-10) as "EoICD 缺少 bit8/bit9". A429 defines SDI at
    0-based offset 8, width 2 — the anchor states the same thing from the
    ICD data, so this is a derivation, not an outside assumption.
    """
    sdi_expected = str(merged.get("SDIExpected", "") or "").strip()
    sdi_anchor = next(
        (
            pf for pf in proto_fields or []
            if str(pf.get("name", "")).upper() == "SDI"
        ),
        None,
    )
    if not sdi_expected and sdi_anchor is None:
        return

    attrs = (sdi_anchor or {}).get("attrs", {}) or {}
    offset = attrs.get("BitOffsetWithinDS", "8")
    size = attrs.get("ParameterSize", "2")
    off_num = _to_float(offset)
    size_num = _to_float(size)
    if off_num is not None and size_num is not None:
        span = (
            f"0 基 offset={int(off_num)}、宽度 {int(size_num)} bit"
            f"（物理第{int(off_num) + 1}~{int(off_num + size_num)}位）"
        )
    else:
        span = f"offset={offset}、宽度 {size}"

    line = (
        f"- [推导] SDI 位定义：本 word 的 SDI 字段为 {span}，"
        "是 A429 字结构字段，不是未定义的数据位。SWHLR 的位声明若覆盖"
        " offset 8~9（如 bit8/bit9、bit8~bit11），该位段即包含 SDI，"
        "应把 SDI 取值一并纳入比对；SWHLR 完全未写出该位段时按未提及处理。"
    )
    if sdi_expected:
        line += (
            f" SDIExpected={sdi_expected} 为各通道实例的期望 SDI 值（按通道顺序），"
            "其中 -1 表示该通道不约束 SDI，不代表该位缺失或未定义。"
        )
    coded = str(attrs.get("CodedSet", "") or "").strip()
    if coded:
        line += f" 该 word 的 SDI 编码定义：{coded}。"
    parts.append(line)


def _dedupe_coded_fields(
    matched_profiles: list[dict] | None, offset: int, size: int
) -> list[tuple[str, str]]:
    """Collect (field name, CodedSet) for protocol fields whose bit span
    equals ``offset``/``size``, deduped by first occurrence (no set
    iteration — order must stay deterministic for prompt/cache stability)."""
    seen: list[tuple[str, str]] = []
    for blk in matched_profiles or []:
        for pf in blk.get("word_protocol_fields", []) or []:
            attrs = pf.get("attrs", {}) or {}
            if _to_float(attrs.get("BitOffsetWithinDS")) != offset:
                continue
            if _to_float(attrs.get("ParameterSize")) != size:
                continue
            coded = str(attrs.get("CodedSet", "") or "").strip()
            if not coded:
                continue
            entry = (str(pf.get("name", "")), coded)
            if entry not in seen:
                seen.append(entry)
    return seen


def _append_bit_assembly_derivation(
    parts: list[str], hlr_content: str, matched_profiles: list[dict] | None
) -> None:
    """Spell out the deterministic bit-pair → code-value assembly for HLR
    assertions like "第9和10位分别设置为“1”和“0”" or "bit8=0，bit9=0".

    Judging this needs the chain bit-number → weight → assembled value →
    ICD CodedSet mapping. Left to each model's own mental arithmetic the
    chain is unstable (the same input has flipped verdicts across runs), so
    it is computed here from the word's own convention (larger bit number =
    more significant within the ARINC 429 word) and injected as data. The
    field's CodedSet definition is quoted only when it is unique across
    matched blocks — heterogeneous definitions cannot be summarized by
    joining them without ambiguity, and each block's own CodedSet is already
    visible in the matched evidence. A pure no-op when no qualifying
    assertion is present, keeping prompts of other cases byte-identical
    (and their cached judgments valid).
    """
    if not hlr_content:
        return
    for a in extract_bit_value_assertions(hlr_content):
        positions, values = a["positions"], a["values"]
        pair = dict(zip(positions, values))
        lo = min(positions)
        size = max(positions) - lo + 1
        terms = []
        assembled = 0
        for pos in sorted(positions):
            value = int(pair[pos])
            weight = 2 ** (pos - lo)
            terms.append(f"{value}×{weight}")
            assembled += value * weight
        # 中文"第N位"是 1 基物理位（offset=N-1）；英文 bitN 与 ICD 偏移同基准。
        offset = lo - 1 if a["convention"] == "cn-physical" else lo
        line = (
            f"- [推导] 位赋值组合：{a['text']} ⇒ 按位号约定（ARINC 429 字内位号"
            f"越大越高位）组装编码值 = {' + '.join(terms)} = {assembled}"
        )
        entries = _dedupe_coded_fields(matched_profiles, offset, size)
        if entries:
            line += (
                f"；该位置对应 EoICD 字段 {entries[0][0]}"
                f"（offset={offset}, size={size}）"
            )
            codedsets = [entries[0][1]]
            for _, coded in entries[1:]:
                if coded not in codedsets:
                    codedsets.append(coded)
            if len(codedsets) == 1:
                line += f"，其取值定义：{codedsets[0]}"
        line += f"。比对时请直接采用编码值 {assembled}，勿再按书写顺序自行组装位对。"
        parts.append(line)


def _append_bit_range_derivation(parts: list[str], hlr_content: str) -> None:
    """Spell out the normalized 0-based span for "bitN至bitM" range assertions.

    English bitN shares the ICD offset base (bitN = 0-based offset N =
    physical position N+1), but the anchor note only teaches the Chinese
    "第N位" physical→0-based conversion. Left to their own arithmetic the
    judges have applied that -1 to English range forms too — a range
    identical to the ICD field ("bit17至bit28" vs offset=17, size=12) was
    flipped to inconsistent by all three providers; another case showed the
    reverse over-conversion on the ICD side. Computed here once and injected
    as data. A pure no-op when no range assertion is present, keeping other
    prompts byte-identical (and their cached judgments valid).
    """
    if not hlr_content:
        return
    for a in extract_bit_range_assertions(hlr_content):
        lo, hi = a["lo"], a["hi"]
        parts.append(
            f"- [推导] 位段声明：{a['text']} ⇒ 英文 bitN 与 EoICD 位偏移"
            f"同一基准（bitN 即 0 基 offset N，对应物理第 N+1 位）"
            f"⇒ 归一化位段 = offset {lo}~{hi}"
            f"（物理第{lo + 1}~{hi + 1}位，共{hi - lo + 1}位）；"
            f"EoICD 可能同时提供 BitOffsetWithinMsg / BitOffsetWithinDS 两套基准，"
            f"该位段与其中任一可用基准吻合即判一致，与全部基准均不吻合才判不一致；"
            f"勿再自行做 ±1 换算。"
        )


def _extract_json(text: str) -> str:
    """Extract JSON object from text, with basic repair for truncated responses."""
    # Strip MiniMax/DeepSeek <think> reasoning blocks
    import re
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
    text = text.strip()
    # Remove markdown fences
    if text.startswith("```"):
        lines = text.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    else:
        # text 不以 ``` 开头（minimax re-review 场景）：```json fence 前可能有
        # 大段 markdown 分析。先在 text 内部搜索 ```json fence，提取其中的 {...}；
        # 若没有 fence，再退到找首个 { 的位置。
        fence_match = re.search(
            r'```(?:json)?\s*\n?(\{.*?\})\s*\n?```',
            text, flags=re.DOTALL,
        )
        if fence_match:
            text = fence_match.group(1).strip()
        else:
            brace_idx = text.find("{")
            if brace_idx > 0:
                text = text[brace_idx:]
    # Repair truncated JSON: close unterminated strings and missing braces
    if text and text[0] == "{":
        # Count unescaped quotes — if odd, the last string is unterminated
        in_string = False
        escape = False
        for i, ch in enumerate(text):
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
        if in_string:
            text = text + '"'
        # Close missing braces
        open_braces = text.count("{") - text.count("}")
        text = text + "}" * open_braces
    return text




_OFFSET_FRAME_ATTRS = ("BitOffsetWithinMsg", "BitOffsetWithinDS")


def _collect_offset_frames(
    side_views: list[dict],
) -> list[tuple[str, float, float | None, list[str]]]:
    """Collect every bit-offset frame the parser captured for one block.

    The same signal can carry a message-relative offset
    (``BitOffsetWithinMsg``, normally the Subscriber/RP row) and a
    data-set-relative offset (``BitOffsetWithinDS``, normally the
    Publisher/DP row). They are two coordinate frames of one definition,
    not two competing values: a receiver may well describe its parsing with
    the publisher's data-set offsets, so the judge must compare against
    both instead of picking one by direction/side. Deduped by
    (attribute, offset, size); provenance is kept for traceability.
    """
    frames: dict[tuple[str, float, float | None], list[str]] = {}
    for view in side_views:
        for side in ("dp", "rp"):
            attrs = view.get(side) or {}
            size = _to_float(attrs.get("ParameterSize"))
            for attr in _OFFSET_FRAME_ATTRS:
                off = _to_float(attrs.get(attr))
                if off is None:
                    continue
                sides = frames.setdefault((attr, off, size), [])
                label = side.upper()
                if label not in sides:
                    sides.append(label)
    return [
        (attr, off, size, sorted(sides))
        for (attr, off, size), sides in sorted(
            frames.items(),
            key=lambda kv: (
                kv[0][0], kv[0][1], -1.0 if kv[0][2] is None else kv[0][2]
            ),
        )
    ]


def _append_side_views(parts: list[str], side_views: list[dict]) -> None:
    """Render the parser's raw DP/RP snapshots for one block.

    ``merged_attributes`` is the post-P2.4 merged reference (RP only keeps
    Label/SDIExpected; everything else is overwritten by DP). These views
    show each side's own leaf name and whitelisted attributes so the judge
    can attribute a value to Publisher (DP) or Subscriber (RP) instead of
    assuming the merged value came from one side. When both offset frames
    exist, their spans are spelled out as data so neither frame is silently
    treated as the only coordinate system.
    """
    if not side_views:
        return
    parts.append(
        "- 分侧原始定义（DP=发布侧，RP=接收侧）：同一信号在两侧表中的原始"
        "名称与属性；merged_attributes 为合并后的参考值。两侧不一致时请在"
        "分析中说明。"
    )
    multi = len(side_views) > 1
    for idx, view in enumerate(side_views, 1):
        indent = "  "
        if multi:
            parts.append(f"  - 记录 {idx}:")
            indent = "    "
        for side, names_key in (("DP", "dp_names"), ("RP", "rp_names")):
            attrs = view.get(side.lower()) or {}
            names = view.get(names_key) or []
            if not attrs and not names:
                continue
            name_text = " / ".join(names) if names else "（未提供名称）"
            attr_text = ", ".join(f"{k}={v}" for k, v in attrs.items())
            line = f"{indent}- {side}: {name_text}"
            if attr_text:
                line += f" | {attr_text}"
            parts.append(line)

    frames = _collect_offset_frames(side_views)
    if frames:
        parts.append(
            "  - [推导] 可用位偏移基准（同一信号在不同坐标系下的定义；"
            "数值不同本身不是差异，SWHLR 位段与任一基准吻合即判一致）："
        )
        for attr, off, size, sides in frames:
            span = (
                f"，位宽 {int(size)} bit ⇒ {int(off)}~{int(off + size - 1)}"
                if size is not None else ""
            )
            parts.append(
                f"    - {attr} = {int(off)} Bits{span}"
                f"（来源：{'/'.join(sides)}）"
            )


def _build_reverse_user_prompt(case: ReverseCase) -> str:
    """Serialize a ReverseCase as the user prompt for ICD-centric reverse judgment.

    Structure: ICD Block (benchmark) FIRST → HLR (implementation) SECOND.
    The AI judges whether HLR correctly implements what ICD defines.
    """
    parts = []
    hlr = case.hlr_requirement
    anchor_note_added = False

    # ── ICD Block (benchmark) ──
    if case.matched_profiles:
        parts.append("## EoICD 信号块（基准定义）")
        parts.append("以下 EoICD Block 是接口定义的权威来源。请以此为准，检查 SWHLR 中的落实情况。")
        parts.append("")
        for i, blk in enumerate(case.matched_profiles, 1):
            parts.append(f"### EoICD Block {i}: {blk.get('signal_family', 'N/A')}")
            parts.append(f"- Block Key: {blk.get('block_key', 'N/A')}")
            parts.append(f"- Label号: {blk.get('label', 'N/A')}")
            parts.append(f"- 方向: {blk.get('direction', 'N/A')}")
            parts.append(f"- 总线类型: {', '.join(blk.get('bus_types', []))}")
            sources = blk.get("sources") or []
            if sources:
                parts.append(f"- 数据来源表: {', '.join(sources)}")
            words = blk.get("words") or []
            if words:
                parts.append(f"- 所属 A429 word: {', '.join(words)}")

            # Merged attributes (block level, common across all channels)
            merged = blk.get("merged_attributes", {})
            if merged:
                parts.append("- 信号级公共属性（Block 内合并参考值；下方有字内子信号明细时以子信号明细为准）:")
                for attr_name, attr_val in merged.items():
                    parts.append(f"  - {attr_name} = {attr_val}")
                _append_bnr_sign_derivation(parts, merged)

            _append_side_views(parts, blk.get("side_views") or [])

            # Sub-signals (bit-level layout within one A429 word)
            sub_signals = blk.get("sub_signals", [])
            if sub_signals:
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

            # Same-word protocol field definitions — context only, not a
            # matching object. Anchors expose the word's bit layout
            # (LABEL/SDI/SSM/PARITY offsets+size, SDI CodedSet) so the judge
            # can verify HLR assertions about protocol bits (e.g. "将第9和10位
            # 设置为1/0" → SDI=1) against ICD data alone.
            proto_fields = blk.get("word_protocol_fields", [])
            if proto_fields:
                parts.append("- 同 word 协议字段（EoICD 位偏移锚点，仅作比对上下文）:")
                for pf in proto_fields:
                    name = pf.get("name", "?")
                    attrs = pf.get("attrs", {})
                    parts.append(
                        f"  - {name}: "
                        + ", ".join(f"{k} = {v}" for k, v in attrs.items())
                    )
                if not anchor_note_added:
                    # 基制说明由上方 ICD 锚点数据直接支撑（如 LABEL offset=0 →
                    # 物理第1~8位、SDI offset=8 → 物理第9~10位），非外部规则。
                    # 两种写法必须分别说明：只讲中文“第N位”时，模型会把同一
                    # 换算套到英文 bitN 上，导致整表系统性差 1 位（HLR 680）。
                    parts.append(
                        "  位偏移约定：BitOffsetWithinDS 与 BitOffsetWithinMsg 均为"
                        "0 基偏移，offset=N 对应物理位第 N+1 位；二者是同一信号的"
                        "不同坐标基准，数值差本身不是差异。SWHLR 正文中文“第 N 位”/"
                        "“第N到M位”是 1 基物理位号，判定时换算为 0 基（第 N 位 → "
                        "offset=N-1）；英文 bitN/BitN 与 EoICD 同一基准，bitN 直接"
                        "对应 offset=N，不得再减 1。"
                    )
                    anchor_note_added = True

            _append_sdi_layout_note(parts, merged, proto_fields)

            parts.append("")
    else:
        parts.append("## EoICD 信号块（基准定义）")
        parts.append("（无匹配 — 匹配层未在 EoICD 中找到对应该 SWHLR 的信号定义）")
        parts.append("")

    # ── HLR (implementation to check) ──
    parts.append("## 软件高层需求 (SWHLR) — 待检查的软件实现")
    parts.append(f"- ID: {hlr.get('hlr_id', 'N/A')}")
    parts.append(f"- 内容: {hlr.get('content', 'N/A')}")
    hlr_rationale = hlr.get('rationale', '')
    if hlr_rationale:
        parts.append(f"- 基本原理: {hlr_rationale}")

    # HLR 正文位声明结构化呈现（已归一为 0 基 offset/size），让裁判直接
    # 比对本行与 ICD 锚点，避免各家自行换算时错位（如把第31位误当 PARITY
    # 的物理32位；或对英文 bitN 再减 1，整表系统性差 1 位）。
    bit_decls = extract_bit_fields(hlr.get('content', ''))
    if bit_decls:
        parts.append(
            "- SWHLR 位声明（已归一为 0 基 offset：中文“第N位”按 N-1，"
            "英文 bitN 按 N 原值；由正文提取，仅供比对）:"
        )
        for bf in bit_decls:
            parts.append(
                f"  - {bf.get('text', '?')} → offset={bf.get('offset')}, size={bf.get('size')}"
            )
    _append_bit_assembly_derivation(
        parts, hlr.get('content', ''), case.matched_profiles
    )
    _append_bit_range_derivation(parts, hlr.get('content', ''))
    append_ssm_knowledge(
        parts, hlr.get('content', ''), case.matched_profiles
    )
    append_glossary_section(parts, case.glossary_hits)
    parts.append("")

    # ── Match evidence ──
    parts.append("## 匹配证据")
    evidence = case.match_evidence
    mt = evidence.get('match_type', 'N/A')
    parts.append(f"- 匹配类型: {mt}")
    if mt == "待确定":
        parts.append("- ⚠ 此匹配置信度较低（部分维度命中或分数偏低），请谨慎判断，confidence 适当下调")
        parts.append("- 若能确认 EoICD 要求已在 SWHLR 中落实或不一致，正常判断即可")
    parts.append(f"- SWHLR Labels: {evidence.get('hlr_labels', [])}")
    parts.append(f"- 匹配 Block 数: {evidence.get('matched_block_count', 0)}")

    top_scores = evidence.get("top_scores", [])
    if top_scores:
        parts.append("- 最高分匹配:")
        for ts in top_scores:
            parts.append(f"  - {ts.get('block_key', '?')}: {ts.get('total', 0)}分 "
                         f"(信号族={ts.get('signal_family', '?')})")

    parts.append("")
    mt = evidence.get("match_type", "")
    if mt == "待确定":
        parts.append("请以 EoICD 信号块为基准，判断其定义的接口要求是否在 SWHLR 中得到了落实。")
        parts.append("注意：此匹配的可靠度较低，SWHLR 可能仅笼统引用了 Label 号而未描述具体信号，请据此调整 confidence。")
    else:
        parts.append("请以 EoICD 信号块为基准，判断其定义的接口要求是否在 SWHLR 中得到了正确落实，并输出 JSON。")

    prompt = "\n".join(parts)
    section = render_reference_prompt_section(reference_context_for_case(case))
    if section:
        return prompt + "\n\n" + section
    return prompt


def _http_error_type(status: int) -> str:
    """Map an HTTP status to the shared error taxonomy."""
    if status in (401, 403):
        return "AUTH"
    if status == 429:
        return "RATE_LIMITED"
    if status in (400, 404, 422):
        return "BAD_OUTPUT"
    return "NETWORK"


def _reverse_error(
    case_id: str,
    source_fields: dict,
    error_type: str,
    message: str,
) -> ReverseJudgmentResult:
    return ReverseJudgmentResult(
        case_id=case_id,
        coverage_status="error",
        analysis=f"[{error_type}] {message}",
        confidence=0.0,
        error_type=error_type,
        **source_fields,
    )


def _call_reverse_judge_api(
    llm,
    system_prompt: str,
    user_prompt: str,
    case: ReverseCase,
    *,
    budget: Deadline | None = None,
    json_max_retries: int = 1,
) -> ReverseJudgmentResult:
    """Call the LLM and parse JSON for one reverse judgment.

    Transport retries and truncation growth live in ``chat_with_retry``. This
    layer only retries when a complete response was not valid JSON; terminal
    transport failures return an error result carrying ``error_type``.

    Populates source data (hlr_id, hlr_content, matched_profiles) on the result
    so the report is self-contained and traceable.
    """
    case_id = case.case_id
    hlr = case.hlr_requirement
    report_evidence = {k: v for k, v in case.match_evidence.items() if k != "top_scores"}
    source_fields = dict(
        hlr_id=hlr.get("hlr_id", ""),
        hlr_content=hlr.get("content", ""),
        signal_category=hlr.get("signal_category", ""),
        matched_profiles_summary=[b.get("block_key", "") for b in case.matched_profiles],
        match_evidence=report_evidence,
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    for attempt in range(json_max_retries + 1):
        try:
            response = llm.chat(
                messages=messages,
                temperature=0.1,
                max_tokens=8192,
                deadline=budget,
            )
        except StreamHTTPError as exc:
            return _reverse_error(
                case_id,
                source_fields,
                _http_error_type(exc.status_code),
                str(exc),
            )
        except StreamAborted as exc:
            return _reverse_error(
                case_id, source_fields, "STREAM_ABORTED", str(exc)
            )
        except StreamInterrupted as exc:
            return _reverse_error(
                case_id, source_fields, exc.error_type, str(exc)
            )
        except requests.Timeout as exc:
            return _reverse_error(case_id, source_fields, "TIMEOUT", str(exc))
        except requests.RequestException as exc:
            return _reverse_error(case_id, source_fields, "NETWORK", str(exc))
        except Exception as exc:  # noqa: BLE001 — contract: never raise here
            return _reverse_error(case_id, source_fields, "UNKNOWN", str(exc))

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
                return _reverse_error(
                    case_id,
                    source_fields,
                    "TRUNCATED",
                    f"finish_reason=length: {exc}",
                )
            if attempt < json_max_retries and (
                budget is None or not budget.hard_expired()
            ):
                time.sleep(1.0)
                continue
            return _reverse_error(
                case_id,
                source_fields,
                "BAD_OUTPUT",
                f"JSON parse error: {exc}",
            )

        return ReverseJudgmentResult(
            case_id=case_id,
            coverage_status=data.get("coverage_status", "needs_review"),
            difference_type=data.get("difference_type", "需确认"),
            missing_points=data.get("missing_points", []),
            inconsistent_points=data.get("inconsistent_points", []),
            analysis=data.get("analysis", ""),
            suggested_action=data.get("suggested_action", ""),
            confidence=float(data.get("confidence", 0.5)),
            error_type="",
            **source_fields,
        )

    return _reverse_error(
        case_id, source_fields, "UNKNOWN", "Max retries exceeded"
    )

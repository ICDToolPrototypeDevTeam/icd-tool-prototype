# -*- coding: utf-8 -*-
"""Pydantic models for EoICD and HLR requirement outputs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


# ============================================================
# EoICD Models
# ============================================================

class EoICDRequirement(BaseModel):
    """A single itemized requirement extracted from EoICD Excel."""

    ird_id: str                       # IRD-{bus}-{layer_abbr}-{seq:04d}
    side: str                         # "DP" | "RP"
    sheet_name: str
    bus_type: str
    layer_type: str                   # leaf layer type
    attribute_name: str               # English attribute name
    attribute_value: Any
    unit: str | None = None
    description: str                  # {signal}的{中文（English）}应为{value}{unit}
    source: str                       # "Publisher Table" or "Subscriber Table"
    is_dp_ref: bool = False           # True if this is a Subscriber dp_ref attribute
    dp_ref_name: str = ""             # DP sub-signal name from pub_names (P2.4)
    signal_name: str = ""  # hierarchical signal path from Software to current layer
    layer_path_types: list[str] = Field(default_factory=list)  # layer_type per level (Software→leaf); additive, forward-only


class EoICDOutput(BaseModel):
    """Top-level output from EoICD Excel parsing (merged Publisher + Subscriber)."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_generated: int
    total_raw: int
    total_after_dedup: int
    duplicates_removed: int
    sheet_statistics: dict[str, dict[str, int]]
    requirements: list[EoICDRequirement]

    # Same-word protocol anchors (LABEL/SDI/SSM/PARITY) collected during the
    # Subscriber-table pass. These rows are deliberately kept out of
    # ``requirements`` (Rule 9 frame-structure filtering), but their bit
    # layout / SDI CodedSet is needed by the reverse judge. In-memory only:
    # excluded from serialization so the itemized JSON stays byte-identical.
    protocol_anchors: dict = Field(default_factory=dict, exclude=True)

    # Reverse-only DP/RP snapshot: {RP signal path: [{dp_name, rp_name,
    # dp: {attr: value}, rp: {attr: value}}, ...]}, captured by the parser
    # before P2.4 overwrites RP attributes with DP values. In-memory only;
    # persisted to ``eoicd_side_pairs.json`` (see ``write_side_pairs``) so a
    # resumed run rebuilds identical judge input.
    side_pairs: dict = Field(default_factory=dict, exclude=True)


# ============================================================
# HLR Models
# ============================================================

class HLRRequirement(BaseModel):
    """A single requirement from the HLR Word document."""

    requirement_id: str = ""
    content: str = ""
    object_type: str = ""
    is_derived: str = ""
    rationale: str = ""
    is_safety_related: str = ""
    verification_method: str = ""
    implementation_method: str = ""
    source_file: str = ""
    # FGMC 引入的新字段（AMS 全部 default ""，向后兼容）
    code: str = ""
    source: str = ""
    covered_ids: str = ""
    notes: str = ""
    input_data: str = ""
    output_data: str = ""
    # Reference-integration runtime-only fields.  Excluded from every dump so
    # legacy hlr_requirements.json remains byte-identical.
    internal_key: str = Field(default="", exclude=True)
    match_content: str = Field(default="", exclude=True)
    reference_context: dict = Field(default_factory=dict, exclude=True)
    reference_match_clues: list[str] = Field(default_factory=list, exclude=True)


class HLRGlossaryEntry(BaseModel):
    """A glossary term from the HLR document."""

    abbreviation: str
    english_name: str
    chinese_description: str


class HLRTermEntry(BaseModel):
    """A domain term from the HLR document's terminology table.

    Kept separate from :class:`HLRGlossaryEntry` so abbreviation-only
    profiles keep their existing artifact shape: ``terms`` is omitted from
    ``hlr_requirements.json`` when the document has no terminology table.
    """

    term: str
    definition: str = ""
    english_name: str = ""


class HLRLabel(BaseModel):
    """AI-generated structured labels for one HLR requirement."""

    hlr_id: str
    bus_types: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    devices: list[str] = Field(default_factory=list)
    signal_keywords: list[str] = Field(default_factory=list)
    attr_categories: list[str] = Field(default_factory=list)
    direction_keywords: list[str] = Field(default_factory=list)
    enriched_text: str = ""
    # Script-extracted fields (hlr_classifier.py)
    signal_category: str = ""  # "A429显式"|"模拟量"|"离散量"|"A429隐式"|"逻辑/非通信"
    bit_fields: list[dict] = Field(default_factory=list)  # [{offset, size, text}]
    sdi_value: str = ""  # extracted SDI value
    extracted_direction: str = ""  # "发送"|"接收"|"" (regex-determined)

    @property
    def bus_types_set(self) -> set[str]:
        return {b.lower() for b in self.bus_types}

    @property
    def devices_set(self) -> set[str]:
        return {d.lower() for d in self.devices}

    @property
    def signal_keywords_set(self) -> set[str]:
        return {s.lower() for s in self.signal_keywords}

    @property
    def attr_categories_set(self) -> set[str]:
        return {a.lower() for a in self.attr_categories}

    @property
    def direction_keywords_set(self) -> set[str]:
        return {d.lower() for d in self.direction_keywords}


class HLRLabelOutput(BaseModel):
    """Persisted AI labeling results."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_labeled: int
    labels: dict[str, HLRLabel]  # hlr_id → HLRLabel


class HLROutput(BaseModel):
    """Top-level output from HLR Word parsing."""

    source_file: str
    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_count: int
    requirements: list[HLRRequirement]
    glossary: list[HLRGlossaryEntry]
    # 术语表（「术语 | 定义」）。仅当文档确有术语表且被识别时非空；
    # 写盘方（pipeline._parse_hlr）在为空时不写入 JSON，保证旧产物字节不变。
    terms: list[HLRTermEntry] = Field(default_factory=list)
    # 解析登记（仅当 profile 打开 requirement_scan.register_skipped 或
    # hook 侧解析降级时才可能非空；默认 []）。写盘方（pipeline._parse_hlr）
    # 只在非空时写入 JSON，保证未启用登记的 profile 产物逐字节不变。
    # 条目形如 {"table_index": 4, "kind": "no_requirement_fields",
    #           "reason": "...", "sample": "..."}。
    parse_warnings: list[dict] = Field(default_factory=list)


# ============================================================
# Reverse Matching Models (HLR → EoICD)
# ============================================================


class HLRCoverageResult(BaseModel):
    """Coverage result for one HLR requirement against EoICD signal profiles (matching only)."""

    hlr_id: str
    hlr_content: str
    hlr_rationale: str = ""               # HLR rationale for AI context
    signal_category: str = ""          # 4-path classification
    match_type: str = ""               # "精确匹配" | "语义匹配" | "无匹配"
    matched_profile_keys: list[str] = Field(default_factory=list)
    matched_profile_count: int = 0
    match_evidence: dict = Field(default_factory=dict)  # match details (labels, scores, etc.)
    overall: str = ""                  # "matched" | "unmatched"
    summary: str = ""                  # human-readable summary
    internal_key: str = Field(default="", exclude=True)


class ReverseMatchOutput(BaseModel):
    """Top-level output from reverse matching (HLR → EoICD, matching only)."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_hlr: int
    total_eoicd_profiles: int
    stats: dict[str, int] = Field(default_factory=dict)
    results: list[HLRCoverageResult] = Field(default_factory=list)
    eoicd_unmatched_profile_keys: list[str] = Field(default_factory=list)


# ============================================================
# Reverse Judgment Models (Agent output)
# ============================================================


class ReverseJudgmentResult(BaseModel):
    """AI judgment output for one reverse case (HLR → EoICD profiles)."""

    case_id: str
    # ── Source data (from case) ──
    hlr_id: str = ""
    hlr_content: str = ""
    signal_category: str = ""
    matched_profiles_summary: list[str] = Field(default_factory=list)
    match_evidence: dict = Field(default_factory=dict)
    # ── Agent judgment ──
    coverage_status: str = ""          # "covered" | "inconsistent" | "needs_review" | "无匹配" (match-layer) | "error" (失败兜底)
    difference_type: str = ""          # 无差异 | 不一致 | 需确认
    missing_points: list[str] = Field(default_factory=list)
    inconsistent_points: list[str] = Field(default_factory=list)
    analysis: str = ""
    suggested_action: str = ""
    confidence: float = 0.0
    error_type: str = ""               # "" on success; TIMEOUT/NETWORK/... on failure


class ReverseJudgmentOutput(BaseModel):
    """Persisted reverse judgment results."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_cases: int
    summary: dict = Field(default_factory=dict)  # overall judgment summary
    results: list[ReverseJudgmentResult] = Field(default_factory=list)


class ReverseCase(BaseModel):
    """One HLR requirement paired with matched EoICD profiles for AI judgment."""

    case_id: str                       # "REV-0001"
    hlr_requirement: dict              # {hlr_id, content, signal_category, labels, ...}
    matched_profiles: list[dict]       # serialized SignalProfile summaries
    match_evidence: dict = Field(default_factory=dict)
    # 本 case 命中的文档术语/缩略语（仅用于理解 SWHLR 用词，非 EoICD 依据）。
    # 为空时裁判/复查 prompt 不新增任何内容，保证未命中 case 的缓存 key 不变。
    glossary_hits: list[dict] = Field(default_factory=list)


# ============================================================
# Consensus & Pipeline Models (Phase 1 architecture scaffolding)
# ============================================================


class MultiJudgeResult(BaseModel):
    """One case judged by multiple providers.

    F3-04 additive authoritative adoption metadata (all optional; old JSON and
    old constructors keep working).  ``adopted_order is None`` means legacy /
    unknown history; an explicit list (including ``[]`` for K=0) marks an
    authoritative new-path result whose ``judgments`` hold exactly the actual
    adopted valid successes in that order.  ``candidate_providers`` /
    ``failures`` are non-secret audit diagnostics only and never vote sources.
    """

    case_id: str
    judgments: dict[str, dict] = Field(default_factory=dict)  # provider_name → judgment dict
    adopted_order: list[str] | None = None   # authoritative actual adopted instance ids (success order); None = legacy
    target: int | None = None                # frozen target successes min(3, len(candidates)); None = legacy
    candidate_providers: list[str] = Field(default_factory=list)  # frozen candidate instance ids (audit only)
    failures: list[dict] = Field(default_factory=list)  # sanitized failure/unadopted diagnostics (never votes)
    attempt_id: str | None = None            # real per-case execution attempt id (None only for explicit aggregate composite)
    decision: str | None = None              # scheduler decision reason value (audit only; "merged" for composite)
    # R3a composite provenance (additive default []): non-empty is the ONLY explicit
    # aggregate-composite marker. Each row exactly {"case_id": nonempty real source
    # case id, "attempt_id": nonempty real W2 per-case attempt id} in matched-unit
    # order; requires len>=2, unique case_id and attempt_id, decision=="merged" and
    # attempt_id is None. Absent/[] keeps ordinary strict non-empty attempt_id rules.
    aggregate_sources: list[dict] = Field(default_factory=list)


class MultiJudgeOutput(BaseModel):
    """Top-level output from multi-agent judging panel.

    F3-04 additive attempt metadata.  ``providers`` keeps legacy meaning;
    new-path adoption is never inferred from it (use
    ``panel_contract.resolve_multi_output_panel``).  ``adopted_order`` is the
    ordered union of per-case adopted instance ids (case order, then adoption
    order); ``metadata`` is JSON-safe non-secret audit data.
    """

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_cases: int
    providers: list[str] = Field(default_factory=list)
    results: list[MultiJudgeResult] = Field(default_factory=list)
    candidates: list[str] | None = None      # frozen run candidates; None = legacy
    target: int | None = None                # frozen target min(3, len(candidates)); None = legacy
    attempt_id: str | None = None            # execution attempt id; None = legacy
    adopted_order: list[str] | None = None   # overall ordered union of per-case adopted ids
    metadata: dict = Field(default_factory=dict)  # JSON-safe non-secret attempt metadata


class InconsistentAttribute(BaseModel):
    """EoICD-HLR 事实差异字段（ADR-004 v3 fusion 主字段）。

    review LLM 扫描各 provider 的 analysis / inconsistent_points，提取
    HLR 与 ICD 之间存在事实不一致的具体 EoICD 属性。不**管 3 个 provider
    是否对同一字段达成共识，只要 HLR 描述与 ICD 定义不符即填入。
    用于 Word 报告"判断"列与"不一致属性"列。
    """

    attribute: str                  # EoICD 属性名（英文，如 "Direction"）
    detail: str = ""                # 一句话说明不一致内容
    providers: list[str] = Field(default_factory=list)  # 识别出该差异的 provider（审计用）
    origin: str = ""                # 冲突来源（如 explicit_reference / inherited_reference）


class ReferenceConflict(BaseModel):
    """引用侧已证实的技术矛盾（ADR-015 A1）。"""

    attribute: str = ""
    detail: str = ""
    providers: list[str] = Field(default_factory=list)
    origin: str = ""


class FieldDisagreement(BaseModel):
    """字段级 provider 间意见分歧（ADR-004 v3 fusion 辅助字段）。

    review LLM 对比各 provider 的判断/值，提取对同一字段给出不同结论的条目。
    与 InconsistentAttribute 完全独立：本结构只描述 provider 之间的分歧，
    不描述 EoICD-HLR 之间的差异。仅入 JSON，不渲染到 Word 报告"判断"列。
    """

    field: str                                         # 字段名（如 "Direction"）
    category: Literal["key", "non_key", "vague"]      # 字段类型（ADR-004 v2/v3）
    providers: list[str] = Field(default_factory=list)  # 涉及哪些 provider
    values: list[str] = Field(default_factory=list)      # 各 provider 给出的值
    detail: str = ""                                      # 一句话说明


class ConsensusResult(BaseModel):
    """共识复核结果（Phase 2-3，Review Agent 输出）。

    5 星体系（ADR-004 v3 fusion）：
    - star_rating ∈ {1, 2, 3, 4, 5}；由 agreement_level（v0 语义规则）+
      field_disagreements 联合映射（见 review_agent._map_star_rating）。
    - inconsistent_attributes 列出 HLR 与 ICD 事实差异字段（主字段），用于报告渲染。
    - field_disagreements 列出 provider 之间字段级别的分歧（辅助字段，仅入 JSON）。
    """

    case_id: str
    model_results: dict[str, dict] = Field(default_factory=dict)
    agreement_level: str = ""     # "full" | "majority" | "split" | "single_source" | "no_consensus" (降级覆写)
    star_rating: int = 0          # 1-5（ADR-004 v3 fusion；老 1-3 体系）
    inconsistent_attributes: list[InconsistentAttribute] = Field(default_factory=list)
    reference_conflicts: list[ReferenceConflict] = Field(default_factory=list)
    field_disagreements: list[FieldDisagreement] = Field(default_factory=list)
    final_coverage_status: str = ""
    final_analysis: str = ""
    confidence: float = 0.0
    consistent_agents: list[str] = Field(default_factory=list)
    divergent_agents: list[str] = Field(default_factory=list)
    # ── F3-04 additive authoritative reviewer attribution ──────────────────
    # Defaults are None/[] so legacy JSON/history is never mistaken for a real
    # new-path reviewer success.  Reviewer identity never enters model_results,
    # judge votes or head-count statistics.
    review_source: str | None = None              # "fresh" | "cache" | "fallback" | "conservative" | "mock"
    reviewer_instance_id: str | None = None       # actual frozen reviewer instance id (None: legacy/terminal fallback/conservative/mock)
    reviewer_configured_model: str | None = None  # frozen effective configured model of that instance
    reviewer_returned_model: str | None = None    # only when the provider response actually supplied a non-conflicting returned model
    reviewer_model: str | None = None             # attributed model: returned if supplied else configured; None when unknown (returned_model_conflict); "mock" for synthetic mock
    reviewer_model_source: str | None = None      # "returned" | "configured" | "unknown" (trusted transport reported conflict) | "synthetic" (explicit mock runtime) | None
    reviewer_mock: bool = False                   # synthetic mock reply; never a real provider success
    adopted_order: list[str] | None = None        # authoritative actual adopted judge ids; None = legacy
    adopted_count: int | None = None              # actual adopted K used for caps; None = legacy
    judge_failures: list[dict] = Field(default_factory=list)  # sanitized non-secret judge failure diagnostics (never votes)
    role_usage: list[dict] = Field(default_factory=list)      # JSON-safe reviewer attempt/settlement events


class ConsensusOutput(BaseModel):
    """Top-level output from review agent.

    F3-04 additive audit projection: ``authoritative`` is True only for the
    frozen-snapshot new path; ``actual_reviewers`` lists unique reviewer
    instance ids that actually produced/reused a successful result (never
    mock, terminal fallback or K=0); ``role_usage`` aggregates all per-case
    events; ``metadata`` is JSON-safe non-secret summary data.
    """

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_cases: int
    summary: dict = Field(default_factory=dict)  # {star_distribution, agreement_stats, etc.}
    results: list[ConsensusResult] = Field(default_factory=list)
    authoritative: bool = False
    actual_reviewers: list[str] = Field(default_factory=list)
    role_usage: list[dict] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


# ============================================================
# Human-readable inconsistency report (Step 6)
# ============================================================


class AnalysisReportBlock(BaseModel):
    """One EoICD block rendered as a fact sheet in the report."""

    block_key: str
    signal_family: str = ""
    label: str = ""
    direction: str = ""
    bus_types: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    words: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)
    sub_signals: list[dict] = Field(default_factory=list)
    side_views: dict = Field(default_factory=dict)


class AnalysisReportEntry(BaseModel):
    """One inconsistent HLR rendered in the human-readable report.

    ``analysis`` is produced by one dedicated DeepSeek call per entry; when the
    call is unavailable / invalid it falls back to the factual
    ``inconsistent_attributes`` details (``narrative_source="fallback"``).
    """

    case_id: str
    hlr_id: str
    hlr_content: str
    hlr_rationale: str = ""
    difference_type: str = ""
    analysis: str = ""
    blocks: list[AnalysisReportBlock] = Field(default_factory=list)
    inconsistent_attributes: list[InconsistentAttribute] = Field(default_factory=list)
    narrative_source: str = ""   # "llm" | "cache" | "fallback" | "mock"
    narrative_error: str = ""


class AnalysisReportData(BaseModel):
    """Persisted intermediate for the human-readable inconsistency report.

    Kept after the task completes (small file) so a later phase can build a
    filtered/confirmed export without re-reading the deleted
    ``eoicd_requirements.json``.
    """

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    system_name: str = ""
    hlr_file: str = ""
    publisher_file: str = ""
    subscriber_file: str = ""
    total_hlr: int = 0
    inconsistent_count: int = 0
    narrative_provider: str = "deepseek"
    narrative_model: str = ""
    mock: bool = False
    entries: list[AnalysisReportEntry] = Field(default_factory=list)


class PipelineResult(BaseModel):
    """管线执行结果摘要。"""

    parsed_count: int = 0
    match_count: int = 0
    judged_count: int = 0
    report_path: str = ""
    errors: list[str] = Field(default_factory=list)
    # 解析产物的条目数，随结果回传给调用方（runner 收尾要用）。
    # 单独两个字段而不是复用 parsed_count：反向管线里 parsed_count 是 HLR 条数、
    # 正向管线里是 blocks.total_blocks，含义不同；调用方只想要「EoICD 条数 / HLR 条数」
    # 这两个稳定语义。默认 0 保证旧调用点不受影响（BUG-20260923-008）。
    eoicd_count: int = 0
    hlr_count: int = 0
    # 引用解析增强的安全计数摘要；仅在启用且成功时由 pipeline 返回。
    reference_summary: dict | None = None


# ============================================================
# Forward Completeness Models (EoICD → HLR)
# ============================================================


class ForwardIdentity(BaseModel):
    """Standardized EoICD business identity for one ForwardICDBlock.

    identity_key is the stable business_object_id, derived from protocol +
    protocol-stable fields (NOT from traceability FullName, and NOT using hash()).
    """

    identity_key: str
    protocol: str                     # A429 | A825 | Analog | Discrete | A664 | unknown
    label: str = ""                   # A429 label value (e.g. "121")
    signal_family: str = ""
    device: str = ""                  # Software segment
    port: str = ""                    # port / message
    message: str = ""
    channel: str = ""
    signal: str = ""                  # leaf name
    # A429 sub-object identity (正向统一判定规则). Empty means N/A or no evidence.
    sdi: str = ""                     # block SDI value ("1"/"2"/"3"/"0"); "" if N/A or none
    bit_fields: list[dict] = Field(default_factory=list)  # own bit ranges [{offset,size}]
    sdi_is_discriminator: bool = False  # label has >1 distinct non-NA SDI value


class ForwardScopeItem(BaseModel):
    """One traceability FullName resolved against parsed EoICD, with candidate HLRs.

    candidate_hlr_ids keeps the RAW trace-referenced HLR ids (for audit).
    missing_hlr_ids are the raw candidates NOT present in the uploaded HLR doc;
    only the remaining (analyzable) ids participate in matching / AI review
    (正向缺陷修正 #4).
    """

    icd_fullname: str
    protocol: str = ""
    erd_ids: list[str] = Field(default_factory=list)
    candidate_hlr_ids: list[str] = Field(default_factory=list)
    missing_hlr_ids: list[str] = Field(default_factory=list)
    located_eoicd_signal_names: list[str] = Field(default_factory=list)


class ForwardScopeOutput(BaseModel):
    """C2 stage output: analysis scope + mode + candidate HLR set."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    analysis_mode: str = ""           # "trace" | "full"
    scope_source: str = ""
    total_scope_fullnames: int = 0
    total_candidate_hlrs: int = 0
    scope_items: list[ForwardScopeItem] = Field(default_factory=list)
    input_errors: list[dict] = Field(default_factory=list)  # {kind, detail}


class IdentityToken(BaseModel):
    """A single identity evidence token extracted from HLR text/index."""

    value: str
    normalized_value: str = ""
    source: str = ""                  # literal | regex | glossary | synonym | mapped | llm_cache | llm_label
    confidence: float = 1.0


class ForwardICDBlock(BaseModel):
    """Business-signal-level detection unit (not per-attribute)."""

    business_object_id: str
    identity: ForwardIdentity
    dp_signal_names: list[str] = Field(default_factory=list)
    rp_signal_names: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    dp_entry_ids: list[str] = Field(default_factory=list)
    rp_entry_ids: list[str] = Field(default_factory=list)
    variants: list[str] = Field(default_factory=list)   # A429 channels A1/A2/B1/B2
    devices: list[str] = Field(default_factory=list)
    trace: ForwardScopeItem | None = None
    unsupported: bool = False         # native A664 etc.


class ForwardBlocksOutput(BaseModel):
    """C3 stage output."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    analysis_mode: str = ""
    total_blocks: int = 0
    blocks: list[ForwardICDBlock] = Field(default_factory=list)


class ForwardCandidatesOutput(BaseModel):
    """C5 stage output: block_id → recalled candidate HLR ids."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_blocks: int = 0
    candidates: dict[str, list[str]] = Field(default_factory=dict)


class ForwardDeterministicResult(BaseModel):
    """C6 stage per-block deterministic rule result."""

    business_object_id: str
    rule_level: str = ""              # exact_fullname | exact_signal | ... | no_evidence
    coverage_status: str = ""         # covered_direct | covered_aggregate | parent_referenced | possible | uncovered
    matched_hlr_ids: list[str] = Field(default_factory=list)
    candidate_hlr_ids: list[str] = Field(default_factory=list)
    candidate_truncated: bool = False
    needs_ai: bool = False
    identity_tokens: list[IdentityToken] = Field(default_factory=list)
    reason: str = ""                  # human-readable explanation (missing candidate / channel / conflict)


class ForwardDeterministicOutput(BaseModel):
    """C6 stage output."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_blocks: int = 0
    stats: dict = Field(default_factory=dict)
    results: list[ForwardDeterministicResult] = Field(default_factory=list)


class ForwardAIReviewResult(BaseModel):
    """C7 stage per-block AI three-state review."""

    business_object_id: str
    review_verdict: str = ""          # covered | not_same_object | unconfirmed
    matched_hlr_ids: list[str] = Field(default_factory=list)
    rejected_hlr_ids: list[str] = Field(default_factory=list)
    identity_evidence: list[dict] = Field(default_factory=list)
    confidence: float = 0.0
    rationale: str = ""
    error: str | None = None


class ForwardAIReviewOutput(BaseModel):
    """C7 stage raw AI review results."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_reviewed: int = 0
    stats: dict = Field(default_factory=dict)  # ai_review_total/ai_success/ai_timeout/ai_error
    results: list[ForwardAIReviewResult] = Field(default_factory=list)


class ForwardCoverageResult(BaseModel):
    """Final coverage result for one ForwardICDBlock."""

    business_object_id: str
    analysis_status: str = "supported"  # supported | unsupported | input_error
    coverage_status: str = ""           # final: covered_* | parent_referenced | possible | uncovered
    matched_hlr_ids: list[str] = Field(default_factory=list)
    evidence: list[IdentityToken] = Field(default_factory=list)
    source: str = "rule"                # rule | ai
    rule_level: str = ""
    candidate_truncated: bool = False
    referenced_variants: list[str] = Field(default_factory=list)
    unconfirmed_variants: list[str] = Field(default_factory=list)
    ai_review: ForwardAIReviewResult | None = None
    reason: str = ""                  # human-readable explanation (missing candidate / channel / conflict)
    error: str | None = None


class ForwardCoverageOutput(BaseModel):
    """C7/C8 final coverage result set."""

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    analysis_mode: str = ""
    scope_source: str = ""
    stats: dict = Field(default_factory=dict)
    unsupported: list[dict] = Field(default_factory=list)
    input_errors: list[dict] = Field(default_factory=list)
    # Two independent AI call counters (正向缺陷修正 #8 audit)：HLR 标签调用 +
    # 正向三态复核调用。由 pipeline 在 consolidate 之后回填。
    hlr_label_calls: int = 0
    ai_review_calls: int = 0
    results: list[ForwardCoverageResult] = Field(default_factory=list)


class HLRIdentityEntry(BaseModel):
    """Identity extraction for one HLR requirement.

    signal_tokens are deterministic (regex / CN→EN map); llm_label_tokens are
    AI-derived (label_hlrs + enrich_all_labels) and can ONLY enhance candidate
    recall — they never support a covered conclusion.
    """

    hlr_id: str
    labels: list[str] = Field(default_factory=list)          # ["L275", ...] (regex)
    signal_tokens: list[str] = Field(default_factory=list)   # English + Chinese-mapped tokens
    llm_label_tokens: list[str] = Field(default_factory=list)  # AI labels (source="llm_label")
    direction: str = ""                                       # 发送 | 接收 | ""
    signal_category: str = ""                                 # A429显式 | 模拟量 | ...
    # A429 sub-object identity (正向统一判定规则). Extracted deterministically.
    sdi_value: str = ""                                       # extracted SDI value
    bit_fields: list[dict] = Field(default_factory=list)      # [{offset,size,text}]
    channel_mention: bool = False                             # HLR mentions channel condition (审计信息)


class HLRIdentityIndex(BaseModel):
    """C4 stage output: deterministic HLR identity + inverted token index.

    token_index maps deterministic tokens; llm_token_index maps AI-derived
    tokens (source="llm_label") that only broaden recall, never coverage.
    """

    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    total_hlrs: int = 0
    entries: dict[str, HLRIdentityEntry] = Field(default_factory=dict)
    token_index: dict[str, list[str]] = Field(default_factory=dict)  # token -> [hlr_id] (deterministic)
    llm_token_index: dict[str, list[str]] = Field(default_factory=dict)  # token -> [hlr_id] (llm_label)

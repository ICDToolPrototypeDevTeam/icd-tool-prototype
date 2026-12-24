"""Controller profile data structures and loaders."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ProfileLoadError(Exception):
    """Raised when a profile cannot be loaded or found."""


@dataclass(frozen=True)
class GlossaryLocateConfig:
    """How ``HLRWordParser`` locates the abbreviation-glossary table.

    ``index`` (default = legacy behaviour): use ``glossary_table_index``
    plus the ``glossary_header_keywords`` gate.
    ``keyword_scan``: scan all tables in document order and take the FIRST
    one whose first row hits ``glossary_header_keywords`` (still gated on
    >=3 columns).  No hit → empty glossary.  Locating the glossary no
    longer constrains the requirement-scan range (see RequirementScanConfig).
    """

    mode: str = "index"  # "index" | "keyword_scan"


@dataclass(frozen=True)
class RequirementScanConfig:
    """How ``HLRWordParser`` identifies requirement tables, plus optional
    registration of skipped tables (written to ``HLROutput.parse_warnings``).

    ``after_glossary`` (default = legacy behaviour): scan tables after
    ``glossary_table_index``.  Exception: document table 0 is also scanned
    when it already looks like a requirement table (id + content row
    labels).  ``all_tables``: scan the whole document — requirement tables
    decoupled from glossary/catalog-table positions.

    ``id_pattern``: optional regex the FINAL extracted id must match — the
    value that becomes ``HLRRequirement.requirement_id`` (the last col-0
    row label resolving to std_field ``id``), not the first id row's value.
    A non-empty value that does not match rejects the table (strong signal,
    registered as ``id_pattern_rejected`` when ``register_skipped`` is on).

    ``required_fields``: std_field names that must ALL appear among the
    table's col-0 row labels before the table is considered a requirement
    table.  Empty (default) keeps the legacy "has an id row" criterion.
    When set, it constrains both identification (``requirement_indices``)
    and extraction, so a table with an id row but no content row is
    rejected even without ``require_content_value``.

    ``require_content_value``: when True, extraction returns None for a
    table whose ``content`` value is empty / whitespace-only.  False
    (default) keeps the legacy behaviour.

    ``register_skipped``: when True, tables that look like requirement
    tables but were not collected are registered as parse warnings (weak
    signal ``no_requirement_fields``: exactly 2 columns, >= ``warn_min_rows``
    rows, no id header row).  Wide tables (>=3 cols) and empty/small tables
    produce no warnings — catalog tables are recognised content handled by
    the profile hook, not "unrecognised" material.
    """

    mode: str = "after_glossary"  # "after_glossary" | "all_tables"
    id_pattern: str = ""
    register_skipped: bool = False
    warn_min_rows: int = 5
    required_fields: tuple[str, ...] = ()
    require_content_value: bool = False


@dataclass(frozen=True)
class HLRParserConfig:
    glossary_table_index: int
    field_map: dict[str, tuple[str, ...]]
    filter_non_requirement: bool = False
    non_requirement_value: str = "否"
    skip_requirement_when_empty: bool = True
    # Header keywords that mark the table at ``glossary_table_index`` as an
    # abbreviation glossary: it is parsed only when any first-row cell
    # contains one of these keywords.  Guards against a non-glossary table
    # (revision log, change record) sitting at that index and being read as
    # garbage glossary entries.  Empty tuple = legacy behaviour (parse
    # whenever the table has >=3 columns), so controllers that do not
    # declare keywords are unaffected.
    glossary_header_keywords: tuple[str, ...] = ()
    # std_field names whose value is the "is this a requirement?" indicator.
    # The parser picks the first alias that resolves to a std_field present
    # in the table headers.  Replaces the previous hardcoded Chinese-literal
    # fallback so new controllers can declare any column name they use.
    non_requirement_field_aliases: tuple[str, ...] = ("is_requirement",)
    # 整篇文档适配维度（默认 = 现状行为；仅声明它们的 profile 生效）。
    glossary_locate: GlossaryLocateConfig = field(
        default_factory=GlossaryLocateConfig
    )
    requirement_scan: RequirementScanConfig = field(
        default_factory=RequirementScanConfig
    )


@dataclass(frozen=True)
class ClassifierKeywords:
    analog: tuple[str, ...] = ()
    discrete: tuple[str, ...] = ()
    bus: tuple[str, ...] = ()
    direction_send: tuple[str, ...] = ()
    direction_receive: tuple[str, ...] = ()


@dataclass(frozen=True)
class SheetMatchConfig:
    by_name_keywords: tuple[str, ...] = ()
    fallback_index: int = 0


@dataclass(frozen=True)
class TraceabilityTableConfig:
    filename_patterns: tuple[str, ...]
    sheet_match: SheetMatchConfig
    columns: dict[str, int]
    skip_module: tuple[str, ...] = ()
    data_start_row: int = 1


@dataclass(frozen=True)
class TraceabilityConfig:
    table1: TraceabilityTableConfig  # ERD ↔ ICD
    table2: TraceabilityTableConfig  # ERD ↔ HLR


@dataclass(frozen=True)
class AILabelingConfig:
    device_examples: tuple[str, ...] = ()
    signal_examples: tuple[str, ...] = ()


@dataclass(frozen=True)
class HLRParserDriverConfig:
    """Selects the HLR parser implementation.

    Defaults to ``docx`` (legacy behaviour, ``HLRWordParser``). RPDU-style
    controllers whose HLR lives in an Excel sheet declare ``driver: xlsx``
    so the factory dispatches to ``HLRExcelParser``.

    Adding a new driver is opt-in: profiles that omit this section keep
    the existing Word-only path.
    """

    driver: str = "docx"  # "docx" | "xlsx"


@dataclass(frozen=True)
class MatcherEnhancementConfig:
    """Profile-specific knobs for the reverse-matcher scorer.

    Legacy scoring opt-in flags default to False / 20 so profiles that omit
    this section keep legacy scoring. RPDU opts into the three legacy scoring
    flags; AMS opts into the internal-channel pre-filter (R_norm). The D2
    evidence-priority flags at the end default to True and can be disabled
    per profile; they do not change scoring thresholds, weights or formulas.

    Attributes:
        enable_cn_suffix_strip: Strip common Chinese suffixes
            ("状态", "命令", "值", ...) from HLR signal keywords and family
            strings before boundary matching. Lets an HLR that writes
            ``EDP_TCB_STATUS_034状态`` correctly match a family named
            ``EDP_TCB_STATUS_034``.
        enable_direction_soft_on_exact_signal: When HLR direction
            contradicts the block's direction but the signal name already
            matches exactly (>= 30 pts), DON'T drop the candidate. Tag it
            with ``direction_conflict`` so the AI judge can review the
            inconsistency (used for "注入故障" / 文档笔误 scenarios).
        enable_signal_number_bonus: Award extra points when the HLR
            content contains a 3+ digit signal number that also appears in
            the block's signal_family. Skips protocol constants like
            "200", "429", "664" to avoid noise.
        top_k: Override the hardcoded ``_TOP_K = 20`` for candidates
            passed downstream. RPDU raises this to 50 because its HLR
            catalogue expects a wider candidate window.
        enable_internal_channel_detection: AMS-only pre-filter (R_norm).
            When enabled, an HLR whose same clause contains at least
            ``internal_channel_min_terms`` distinct channel terms and a
            data-path verb is marked 无匹配 with
            ``match_evidence["internal_channel"] = True`` before any block
            scoring. An optional exclude pattern can veto clauses.
            Internally transmitted cross-channel data is not an EoICD
            Pub/Sub interface, so Label-number hits are coincidental.
        internal_channel_terms: Channel terms counted by the pre-filter.
            Defaults to empty; AMS config supplies
            ("邻通道", "对侧通道", "对邻通道").
        internal_channel_min_terms: Minimum distinct channel terms in one
            clause. Defaults to 3; AMS uses 2 to cover the
            "对侧通道 + 对邻通道 + 收到" source-selection writing.
        internal_channel_data_path_pattern: Data-path verb pattern that
            must appear in the same clause. Defaults to A429 + receive /
            send / parse / write; AMS adds "收到".
        internal_channel_exclude_pattern: Clause context that vetoes the
            match. Empty (default) disables the veto; AMS currently leaves
            it empty so alarm/warning clauses are not excluded.

    ``enable_internal_bus_detection`` / ``internal_bus_terms`` are a
    separate, all-controller shared pre-filter (2026-11): HLRs that mention
    RS422/RS232/RS485/SCI/UART/串口/串行总线/内部总线 are marked 无匹配 with
    ``match_evidence.internal_bus=true`` before Block scoring. It is
    independent from ``internal_channel_*`` (which stays AMS-only) and
    defaults to enabled; profiles may disable it or append literal terms.

    D2 matching-evidence flags: ``enable_label_conflict_reroute``,
    ``enable_single_dim_exact_identity_exemption`` and
    ``enable_message_scope_fallback`` default to True;
    ``identity_min_tokens`` / ``message_scope_min_member_matches`` require
    integers >= 1 (defaults 2 and 1); ``identity_stop_tokens`` defaults to
    an empty tuple (no built-in stop words).
    """

    enable_cn_suffix_strip: bool = False
    enable_direction_soft_on_exact_signal: bool = False
    enable_signal_number_bonus: bool = False
    top_k: int = 20  # default matches legacy hardcoded constant

    # AMS internal-channel pre-filter (R_norm, 2026-10-29; AMS 2-term
    # + "收到" since 2026-11-09). All defaults keep the legacy matcher
    # path, so non-AMS profiles are unaffected.
    enable_internal_channel_detection: bool = False
    internal_channel_terms: tuple[str, ...] = ()
    internal_channel_min_terms: int = 3
    internal_channel_data_path_pattern: str = r"(?:A429\s*)?(?:接收|发送|解析|写入)"
    internal_channel_exclude_pattern: str = ""

    # 全控制器共享的内部串行总线前置过滤（2026-11 引入）。默认开启：
    # HLR 正文命中 RS422 / RS232 / RS485 / SCI / 串口 / 串行总线 / 内部总线
    # 等内部串行总线（且未引用显式 A429 Label）时，按「无匹配 + 内部接口」
    # 处理，不进入 Block 评分与 AI 裁判。与上面的 AMS 内部通道规则相互
    # 独立：本字段默认 True，AMS 行为只受 internal_channel_* 控制。
    enable_internal_bus_detection: bool = True
    # 追加的字面词（大小写不敏感）；内置串行总线模式始终生效。留空表示
    # 只用内置模式；需要关闭整个规则时使用 enable_internal_bus_detection。
    internal_bus_terms: tuple[str, ...] = ()

    # D2 通用反向匹配修复（均默认开启，profile 可单独关闭）：
    # 仅依赖结构字段、共享归一化和通用 tokenizer，不包含系统/协议特判。
    enable_label_conflict_reroute: bool = True
    enable_single_dim_exact_identity_exemption: bool = True
    enable_message_scope_fallback: bool = True
    identity_min_tokens: int = 2
    identity_stop_tokens: tuple[str, ...] = ()
    message_scope_min_member_matches: int = 1


@dataclass(frozen=True)
class LabelCatalogConfig:
    """声明化参数：profile hook 识别/解析「标签总览」目录表（LBL→octal 映射）。

    Table-level judgement uses ``min_columns`` / ``min_rows`` (catalog
    tables are wide, multi-row; 8x2 requirement tables are excluded by
    ``min_columns``).  Column-level location is **header-keyword semantic**
    (``header_keywords`` maps a role → keyword list; the role's column is
    the LEFTMOST header cell containing any keyword).  Roles:
    ``name`` / ``octal`` are core (without both, the table falls back to
    within-row scanning); ``sdi`` / ``ssm`` / ``signal`` are enhancements
    (resolved-only, never guessed — 宁缺毋错).  ``channel_suffix_pattern``
    is the name-transform regex (e.g. ``_R\\d+$``) used to also insert the
    suffix-stripped form.

    Defaults mirror the pre-config constants so profiles that omit this
    section behave exactly as before; ``header_keywords`` defaults to empty
    (no semantic resolution → row-scan fallback).  Controller-specific
    keyword lists live in ``profiles/{id}/config.yaml``, not here.
    """

    min_columns: int = 3
    min_rows: int = 2
    header_keywords: dict[str, tuple[str, ...]] = field(default_factory=dict)
    channel_suffix_pattern: str = r"_R\d+$"


@dataclass(frozen=True)
class HLRPreprocessConfig:
    """Optional HLR pre-processing configuration for profile-specific transformations.

    Used by `apply_hlr_preprocess_hook()` in profiles/__init__.py. The pipeline
    invokes the hook after HLR Word parsing and before AI labeling, so any
    rewriting of `hlr.content` flows downstream into classifier/labeler/matcher.

    Attributes:
        enabled: Whether this profile declares an HLR preprocess step.
        extra_mappings: dict mapping symbolic HLR terms (e.g. ``LBL_DIS_00_SYS1``)
            to their canonical EoICD-encoded form (e.g. ``L145_DIS_00_SYS1``).
            The hook substitutes occurrences in ``hlr.content`` (append_aliases
            strategy: original text + appended aliased form, so AI labeler still
            sees both forms).
        auto_parse_hlr_table_0: If True, parse HLR Word table[0] as an LABEL
            catalog (cols: name | octal | ...), using ``table0_name_column``
            and ``table0_octal_column`` as field positions. Combined with
            ``extra_mappings`` (Table 0 entries act as the base, extra_mappings
            extend/override).
        table0_name_column: 0-based column index for symbolic label name.
        table0_octal_column: 0-based column index for octal label number.
        apply_to_fields: which HLR fields to rewrite; default ``("content",)``.
            Other fields (``signal_keywords``, ``labels``) are filled in by the
            AI labeler / classifier after the hook runs.
    """

    enabled: bool = False
    extra_mappings: tuple[tuple[str, str], ...] = ()
    auto_parse_hlr_table_0: bool = False
    table0_name_column: int = 1
    table0_octal_column: int = 2
    apply_to_fields: tuple[str, ...] = ("content",)
    # 标签总览目录表识别/解析参数（profile hook 消费；默认 = 现状常量）。
    label_catalog: LabelCatalogConfig = field(default_factory=LabelCatalogConfig)


@dataclass(frozen=True)
class ControllerProfile:
    profile_id: str
    display_name: str
    version: str
    hlr_parser: HLRParserConfig
    classifier_keywords: ClassifierKeywords
    traceability: TraceabilityConfig
    ai_labeling: AILabelingConfig
    hlr_preprocess: HLRPreprocessConfig = field(
        default_factory=HLRPreprocessConfig
    )
    hlr_parser_driver: HLRParserDriverConfig = field(
        default_factory=HLRParserDriverConfig
    )
    matcher: MatcherEnhancementConfig = field(
        default_factory=MatcherEnhancementConfig
    )
    # Trace strategy: "profile_columns" (legacy, controlled by columns: cfg)
    # or "header_adaptive" (RPDU-style: scan header row for ERD/ICD/HLR
    # keywords to locate columns automatically).
    trace_strategy: str = "profile_columns"
    # Issue #74 (RPDU): run Group A matching per-HLR instead of union-pool.
    # Each HLR sees only its own traced EoICD blocks, preventing unrelated
    # blocks (from other HLRs sharing the same EoICD) from polluting the
    # candidate pool and overflowing top_k=50 with status/noise signals.
    # Defaults to False so AMS/FGMC/HSCU keep legacy union-pool semantics.
    prefilter_per_hlr: bool = False
    # Auto-detection config: used by coverage.py _detect_system_type to
    # identify which profile matches an uploaded HLR Word file.
    # None means this profile does not support auto-detection.
    auto_detect: dict | None = None


def _to_tuple(value: Any) -> tuple:
    """Convert list to tuple, pass through other types."""
    if value is None:
        return ()
    if isinstance(value, list):
        return tuple(value)
    return value


def _parse_glossary_locate(data: dict[str, Any] | None) -> GlossaryLocateConfig:
    if not data:
        return GlossaryLocateConfig()
    mode = str(data.get("mode", "index")).lower().strip()
    if mode not in ("index", "keyword_scan"):
        raise ProfileLoadError(
            f"hlr_parser.glossary_locate.mode must be 'index' or 'keyword_scan', "
            f"got {mode!r}"
        )
    return GlossaryLocateConfig(mode=mode)


def _parse_requirement_scan(data: dict[str, Any] | None) -> RequirementScanConfig:
    if not data:
        return RequirementScanConfig()
    mode = str(data.get("mode", "after_glossary")).lower().strip()
    if mode not in ("after_glossary", "all_tables"):
        raise ProfileLoadError(
            f"hlr_parser.requirement_scan.mode must be 'after_glossary' or "
            f"'all_tables', got {mode!r}"
        )
    id_pattern = str(data.get("id_pattern", "") or "")
    if id_pattern:
        try:
            re.compile(id_pattern)
        except re.error as e:
            raise ProfileLoadError(
                f"hlr_parser.requirement_scan.id_pattern is not a valid regex: "
                f"{id_pattern!r} ({e})"
            ) from e
    warn_min_rows_raw = data.get("warn_min_rows", 5)
    try:
        warn_min_rows = int(warn_min_rows_raw)
    except (TypeError, ValueError) as e:
        raise ProfileLoadError(
            f"hlr_parser.requirement_scan.warn_min_rows must be an integer, "
            f"got {warn_min_rows_raw!r}"
        ) from e
    return RequirementScanConfig(
        mode=mode,
        id_pattern=id_pattern,
        register_skipped=bool(data.get("register_skipped", False)),
        warn_min_rows=warn_min_rows,
        required_fields=_to_tuple(data.get("required_fields", [])),
        require_content_value=bool(data.get("require_content_value", False)),
    )


def _parse_hlr_parser(data: dict[str, Any]) -> HLRParserConfig:
    field_map_raw = data.get("field_map", {})
    field_map = {k: tuple(v) for k, v in field_map_raw.items()}
    return HLRParserConfig(
        glossary_table_index=int(data.get("glossary_table_index", 0)),
        field_map=field_map,
        filter_non_requirement=bool(data.get("filter_non_requirement", False)),
        non_requirement_value=str(data.get("non_requirement_value", "否")),
        skip_requirement_when_empty=bool(data.get("skip_requirement_when_empty", True)),
        glossary_header_keywords=_to_tuple(
            data.get("glossary_header_keywords", [])
        ),
        non_requirement_field_aliases=_to_tuple(
            data.get("non_requirement_field_aliases", ["is_requirement"])
        ),
        glossary_locate=_parse_glossary_locate(data.get("glossary_locate")),
        requirement_scan=_parse_requirement_scan(data.get("requirement_scan")),
    )


def _parse_classifier_keywords(data: dict[str, Any]) -> ClassifierKeywords:
    return ClassifierKeywords(
        analog=_to_tuple(data.get("analog", [])),
        discrete=_to_tuple(data.get("discrete", [])),
        bus=_to_tuple(data.get("bus", [])),
        direction_send=_to_tuple(data.get("direction_send", [])),
        direction_receive=_to_tuple(data.get("direction_receive", [])),
    )


def _parse_sheet_match(data: dict[str, Any]) -> SheetMatchConfig:
    return SheetMatchConfig(
        by_name_keywords=_to_tuple(data.get("by_name_keywords", [])),
        fallback_index=int(data.get("fallback_index", 0)),
    )


def _parse_traceability_table(data: dict[str, Any]) -> TraceabilityTableConfig:
    sheet_match_data = data.get("sheet_match", {})
    columns = {k: int(v) for k, v in (data.get("columns", {}) or {}).items()}
    return TraceabilityTableConfig(
        filename_patterns=_to_tuple(data.get("filename_patterns", [])),
        sheet_match=_parse_sheet_match(sheet_match_data),
        columns=columns,
        skip_module=_to_tuple(data.get("skip_module", [])),
        data_start_row=int(data.get("data_start_row", 1)),
    )


def _parse_traceability(data: dict[str, Any]) -> TraceabilityConfig:
    return TraceabilityConfig(
        table1=_parse_traceability_table(data.get("table1", {})),
        table2=_parse_traceability_table(data.get("table2", {})),
    )


def _parse_ai_labeling(data: dict[str, Any]) -> AILabelingConfig:
    return AILabelingConfig(
        device_examples=_to_tuple(data.get("device_examples", [])),
        signal_examples=_to_tuple(data.get("signal_examples", [])),
    )


def _parse_hlr_parser_driver(data: dict[str, Any] | None) -> HLRParserDriverConfig:
    if not data:
        return HLRParserDriverConfig()
    driver = str(data.get("driver", "docx")).lower().strip()
    if driver not in ("docx", "xlsx"):
        raise ProfileLoadError(
            f"hlr_parser_driver.driver must be 'docx' or 'xlsx', got {driver!r}"
        )
    return HLRParserDriverConfig(driver=driver)


def _parse_matcher_enhancement(data: dict[str, Any] | None) -> MatcherEnhancementConfig:
    if not data:
        return MatcherEnhancementConfig()
    top_k_raw = data.get("top_k", 20)
    try:
        top_k = int(top_k_raw)
    except (TypeError, ValueError) as e:
        raise ProfileLoadError(
            f"matcher.top_k must be an integer, got {top_k_raw!r}"
        ) from e

    terms_raw = data.get("internal_channel_terms", ())
    if terms_raw is None:
        terms_raw = ()
    elif isinstance(terms_raw, str):
        terms_raw = (terms_raw,)
    if not isinstance(terms_raw, (list, tuple)):
        raise ProfileLoadError(
            "matcher.internal_channel_terms must be a list of strings, "
            f"got {type(terms_raw).__name__}"
        )
    if not all(isinstance(term, str) for term in terms_raw):
        raise ProfileLoadError(
            "matcher.internal_channel_terms must contain only strings"
        )
    internal_channel_terms = tuple(
        term.strip() for term in terms_raw if term.strip()
    )

    min_terms_raw = data.get("internal_channel_min_terms", 3)
    try:
        internal_channel_min_terms = int(min_terms_raw)
    except (TypeError, ValueError) as e:
        raise ProfileLoadError(
            "matcher.internal_channel_min_terms must be an integer, "
            f"got {min_terms_raw!r}"
        ) from e
    if internal_channel_min_terms < 1:
        raise ProfileLoadError(
            "matcher.internal_channel_min_terms must be >= 1, "
            f"got {internal_channel_min_terms}"
        )

    enable_internal_channel_detection = bool(
        data.get("enable_internal_channel_detection", False)
    )
    if (
        enable_internal_channel_detection
        and len(internal_channel_terms) < internal_channel_min_terms
    ):
        raise ProfileLoadError(
            "matcher.internal_channel_terms defines "
            f"{len(internal_channel_terms)} term(s), fewer than "
            f"internal_channel_min_terms={internal_channel_min_terms}"
        )

    data_path_pattern = str(
        data.get(
            "internal_channel_data_path_pattern",
            r"(?:A429\s*)?(?:接收|发送|解析|写入)",
        )
    ).strip()
    exclude_pattern = str(
        data.get("internal_channel_exclude_pattern", "")
    ).strip()
    if enable_internal_channel_detection and not data_path_pattern:
        raise ProfileLoadError(
            "matcher.internal_channel_data_path_pattern must not be empty "
            "when internal-channel detection is enabled"
        )
    for key, pattern in (
        ("internal_channel_data_path_pattern", data_path_pattern),
        ("internal_channel_exclude_pattern", exclude_pattern),
    ):
        if not pattern:
            continue
        try:
            re.compile(pattern)
        except re.error as e:
            raise ProfileLoadError(
                f"matcher.{key} is not a valid regex: {pattern!r} ({e})"
            ) from e

    # 全控制器共享的内部串行总线前置过滤：默认开启；profile 可关闭或
    # 追加字面词（内置模式始终生效）。
    enable_internal_bus_detection = bool(
        data.get("enable_internal_bus_detection", True)
    )
    bus_terms_raw = data.get("internal_bus_terms", ())
    if bus_terms_raw is None:
        bus_terms_raw = ()
    elif isinstance(bus_terms_raw, str):
        bus_terms_raw = (bus_terms_raw,)
    if not isinstance(bus_terms_raw, (list, tuple)):
        raise ProfileLoadError(
            "matcher.internal_bus_terms must be a list of strings, "
            f"got {type(bus_terms_raw).__name__}"
        )
    if not all(isinstance(term, str) for term in bus_terms_raw):
        raise ProfileLoadError(
            "matcher.internal_bus_terms must contain only strings"
        )
    internal_bus_terms = tuple(
        term.strip() for term in bus_terms_raw if term.strip()
    )

    def _positive_int(key: str, default: int) -> int:
        raw = data.get(key, default)
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ProfileLoadError(
                f"matcher.{key} must be an integer, got {raw!r}"
            )
        if raw < 1:
            raise ProfileLoadError(f"matcher.{key} must be >= 1, got {raw}")
        return raw

    identity_min_tokens = _positive_int("identity_min_tokens", 2)
    message_scope_min_member_matches = _positive_int(
        "message_scope_min_member_matches", 1
    )
    stop_tokens_raw = data.get("identity_stop_tokens", ())
    if stop_tokens_raw is None:
        stop_tokens_raw = ()
    elif isinstance(stop_tokens_raw, str):
        stop_tokens_raw = (stop_tokens_raw,)
    if not isinstance(stop_tokens_raw, (list, tuple)):
        raise ProfileLoadError(
            "matcher.identity_stop_tokens must be a list of strings, "
            f"got {type(stop_tokens_raw).__name__}"
        )
    if not all(isinstance(term, str) for term in stop_tokens_raw):
        raise ProfileLoadError(
            "matcher.identity_stop_tokens must contain only strings"
        )
    identity_stop_tokens = tuple(
        term.strip().lower() for term in stop_tokens_raw if term.strip()
    )

    return MatcherEnhancementConfig(
        enable_cn_suffix_strip=bool(data.get("enable_cn_suffix_strip", False)),
        enable_direction_soft_on_exact_signal=bool(
            data.get("enable_direction_soft_on_exact_signal", False)
        ),
        enable_signal_number_bonus=bool(data.get("enable_signal_number_bonus", False)),
        top_k=top_k,
        enable_internal_channel_detection=enable_internal_channel_detection,
        internal_channel_terms=internal_channel_terms,
        internal_channel_min_terms=internal_channel_min_terms,
        internal_channel_data_path_pattern=data_path_pattern,
        internal_channel_exclude_pattern=exclude_pattern,
        enable_internal_bus_detection=enable_internal_bus_detection,
        internal_bus_terms=internal_bus_terms,
        enable_label_conflict_reroute=bool(
            data.get("enable_label_conflict_reroute", True)
        ),
        enable_single_dim_exact_identity_exemption=bool(
            data.get("enable_single_dim_exact_identity_exemption", True)
        ),
        enable_message_scope_fallback=bool(
            data.get("enable_message_scope_fallback", True)
        ),
        identity_min_tokens=identity_min_tokens,
        identity_stop_tokens=identity_stop_tokens,
        message_scope_min_member_matches=message_scope_min_member_matches,
    )


def _parse_label_catalog(data: dict[str, Any] | None) -> LabelCatalogConfig:
    if not data:
        return LabelCatalogConfig()
    hk_raw = data.get("header_keywords", {}) or {}
    if not isinstance(hk_raw, dict):
        raise ProfileLoadError(
            f"hlr_preprocess.label_catalog.header_keywords must be a dict, "
            f"got {type(hk_raw).__name__}"
        )
    header_keywords = {str(k): _to_tuple(v) for k, v in hk_raw.items()}
    pattern = str(data.get("channel_suffix_pattern", r"_R\d+$"))
    try:
        re.compile(pattern)
    except re.error as e:
        raise ProfileLoadError(
            f"hlr_preprocess.label_catalog.channel_suffix_pattern is not a "
            f"valid regex: {pattern!r} ({e})"
        ) from e
    return LabelCatalogConfig(
        min_columns=int(data.get("min_columns", 3)),
        min_rows=int(data.get("min_rows", 2)),
        header_keywords=header_keywords,
        channel_suffix_pattern=pattern,
    )


def _parse_hlr_preprocess(data: dict[str, Any] | None) -> HLRPreprocessConfig:
    if not data:
        return HLRPreprocessConfig()
    extra_raw = data.get("extra_mappings", {}) or {}
    if not isinstance(extra_raw, dict):
        raise ProfileLoadError(
            f"hlr_preprocess.extra_mappings must be a dict, got {type(extra_raw).__name__}"
        )
    extra_mappings = tuple((str(k), str(v)) for k, v in extra_raw.items())
    return HLRPreprocessConfig(
        enabled=bool(data.get("enabled", True)),
        extra_mappings=extra_mappings,
        auto_parse_hlr_table_0=bool(data.get("auto_parse_hlr_table_0", False)),
        table0_name_column=int(data.get("table0_name_column", 1)),
        table0_octal_column=int(data.get("table0_octal_column", 2)),
        apply_to_fields=_to_tuple(data.get("apply_to_fields", ["content"])),
        label_catalog=_parse_label_catalog(data.get("label_catalog")),
    )


def load_profile_from_yaml(yaml_path: Path) -> ControllerProfile:
    """Parse a single profile config.yaml into a ControllerProfile.

    Raises ProfileLoadError if the file is missing or invalid.
    """
    if not yaml_path.exists():
        raise ProfileLoadError(f"Profile config not found: {yaml_path}")
    try:
        with yaml_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise ProfileLoadError(f"YAML parse error in {yaml_path}: {e}") from e

    profile_meta = data.get("profile", {})
    if "id" not in profile_meta:
        raise ProfileLoadError(f"Profile config missing 'profile.id': {yaml_path}")

    return ControllerProfile(
        profile_id=str(profile_meta["id"]),
        display_name=str(profile_meta.get("display_name", profile_meta["id"])),
        version=str(profile_meta.get("version", "1.0")),
        hlr_parser=_parse_hlr_parser(data.get("hlr_parser", {})),
        classifier_keywords=_parse_classifier_keywords(data.get("classifier_keywords", {})),
        traceability=_parse_traceability(data.get("traceability", {})),
        ai_labeling=_parse_ai_labeling(data.get("ai_labeling", {})),
        hlr_preprocess=_parse_hlr_preprocess(data.get("hlr_preprocess")),
        hlr_parser_driver=_parse_hlr_parser_driver(data.get("hlr_parser_driver")),
        matcher=_parse_matcher_enhancement(data.get("matcher")),
        trace_strategy=str(data.get("trace_strategy", "profile_columns")),
        prefilter_per_hlr=bool(data.get("prefilter_per_hlr", False)),
        auto_detect=data.get("auto_detect"),
    )

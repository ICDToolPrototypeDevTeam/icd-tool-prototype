# -*- coding: utf-8 -*-
"""HLR AI pre-labeling: one-time batch labeling of HLR requirements via DeepSeek API."""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from app.job_manager import raise_if_cancelled
from app.v4.concurrency import DynamicConcurrency, run_parallel_ordered
from app.v4.degradation.config import DegradationConfig
from app.v4.llm.factory import get_llm, use_mock_llm
from app.v4.llm_cache import (
    KIND_HLR_LABEL,
    LLMCache,
    ReuseTracker,
    compute_key,
    resolve_model,
)
from app.v4.models import HLRLabel, HLRLabelOutput, HLRRequirement
from app.v4.reference_integration.keys import analysis_text, req_internal_key

DEFAULT_DEVICE_EXAMPLES = ("风扇", "RFAN", "FCM", "ADC")
DEFAULT_SIGNAL_EXAMPLES = ("速度", "SPEED", "RPM", "温度", "状态")

LABEL_PROVIDER = "deepseek"
# 与发送给模型的参数保持同一常量来源，确保 llm_cache key 编入的就是实际参数
LABEL_PARAMS = {"temperature": 0.1, "max_tokens": 2048}

# 逐条节流间隔（真实模式）。MOCK 模式下取 0：实测 16 条 HLR 白等 3.1s（15 次
# 节流等待，末条不等待；理论 3.0s），且随 HLR 数线性增长（500 条 = 100s）。
# 真实模式必须保留，避免触发模型服务速率限制。
_LABEL_THROTTLE_S = 0.2


def _throttle_seconds() -> float:
    """按**当前**模式判定节流间隔，不做缓存。

    不缓存是必需的：runner 会在同一进程内按前端参数切换 ``USE_MOCK_LLM``，
    模块级缓存的常量会读到错误模式。
    """
    return 0.0 if use_mock_llm() else _LABEL_THROTTLE_S


SYSTEM_PROMPT_TEMPLATE = """你是一个航空/车辆接口控制文档（EoICD）的领域专家。你的任务是对一条软件高层需求（SWHLR）提取结构化标签，用于后续的匹配和检索。

对每条 SWHLR 需求正文，提取以下标签，输出严格 JSON：

{{
  "bus_types": ["涉及的通信总线/协议类型"],
  "labels": ["涉及的A429 Label号，如L32、L34"],
  "devices": ["涉及的设备/组件/子系统名称"],
  "signal_keywords": ["涉及的信号/参数/数据项关键词，中英文均可"],
  "attr_categories": ["涉及的属性类别"],
  "direction_keywords": ["表示数据流向的实际动词，如发送、接收、采集、写入等"]
}}

字段说明：
- bus_types: 从 A429, A664, A825, Analog, Discrete 中选择（可多选）。其中 CAN 总线统一归为 A825，AFDX 统一归为 A664，ARINC429 统一归为 A429。未明确提到总线名称但涉及通信的，根据上下文推断后使用上述标准名称。
- labels: 提取 A429 Label 标识，如 "L32", "L34"。不要编造不存在的 Label。
- devices: 提取设备/组件/子系统，如 "{device_examples}"。设备名称保持原文形式，中文原文保留中文，英文保留英文。
- signal_keywords: 提取信号/参数/数据项关键词语，中英文都可以，如 "{signal_examples}"。
- attr_categories: 从以下类别中选择：时序, 大小, 数据布局, 位宽, 数据格式, 范围, 编码/状态, Label号, SDI, SSM, 硬件/配置, 通信协议。只选择明确涉及的类别。
- direction_keywords: 从原文中提取表示数据流向的实际动词，如 "发送", "写入", "接收", "采集", "解析" 等。

重要：
- 只输出 JSON，不要输出任何解释文字。
- 只提取原文中确实存在或可合理推断的标签，不要凭空编造。
- 如果某字段没有对应的内容，输出空列表 []。"""


def _build_system_prompt(profile: "ControllerProfile | None") -> str:
    if profile is None:
        device_examples = ", ".join(DEFAULT_DEVICE_EXAMPLES)
        signal_examples = ", ".join(DEFAULT_SIGNAL_EXAMPLES)
    else:
        profile_devices = profile.ai_labeling.device_examples
        profile_signals = profile.ai_labeling.signal_examples
        device_examples = ", ".join(profile_devices) if profile_devices else ", ".join(DEFAULT_DEVICE_EXAMPLES)
        signal_examples = ", ".join(profile_signals) if profile_signals else ", ".join(DEFAULT_SIGNAL_EXAMPLES)
    return SYSTEM_PROMPT_TEMPLATE.format(
        device_examples=device_examples,
        signal_examples=signal_examples,
    )


SYSTEM_PROMPT = _build_system_prompt(None)


# 词内下划线后紧跟空白（Word/PDF 断行或排版导致，如 "FGMC_ CHB"）。
# 空白会把一个标识符切成两段，标注时导致设备/关键词漏标或只标出一半
# （如 devices 漏 FGMC），同一需求不同文档排版下标注不对称。送 LLM 前
# 把 "_\s+" 压缩为 "_"，让标识符恢复连续。
_WHITESPACE_IN_IDENTIFIER_RE = re.compile(r"_\s+")


def _normalize_label_input_text(text: str) -> str:
    return _WHITESPACE_IN_IDENTIFIER_RE.sub("_", text or "")


def _build_label_prompt(hlr: HLRRequirement) -> str:
    return (
        f"需求ID: {hlr.requirement_id}\n"
        f"需求正文: {_normalize_label_input_text(analysis_text(hlr))}"
    )


def _call_label_api(
    llm,
    hlr: HLRRequirement,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    max_retries: int = 2,
    error_sink: list[str] | None = None,
) -> HLRLabel | None:
    """Call the labeler LLM via factory `llm` to label one HLR requirement.

    Goes through `app.v4.llm.factory.get_llm` so retries / URL construction /
    response unwrapping live in exactly one place. Outer retry loop catches:
      - JSON parse errors (model returned garbage)
      - any other exception (network, factory `ValueError` when missing key)
    Factory internal retry is disabled (max_retries=0) to avoid 3x3 retry storm.

    Returns None when all attempts fail —— 调用方须用空标签兜底且不得把该
    失败结果写入 llm_cache，否则失败会被固化成「已完成」。``error_sink`` 非空
    时把最终失败原因写入列表由调用方汇总（候选回退时不直接按 error 级别打印）。
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    for attempt in range(max_retries + 1):
        try:
            response = llm.chat(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                max_retries=0,
            )
            content = (response["content"] or "").strip()

            # Strip markdown fences that some models wrap JSON in
            if content.startswith("```"):
                lines = content.split("\n")
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                content = "\n".join(lines)

            data = json.loads(content)
            return _build_label_from_api(hlr, data)

        except (json.JSONDecodeError, KeyError, IndexError) as e:
            if attempt < max_retries:
                time.sleep(1.0)
                continue
            message = f"JSON parse error — {e}"
            if error_sink is not None:
                error_sink.append(message)
            else:
                print(f"  [label] {hlr.requirement_id}: {message}", file=sys.stderr)
        except Exception as e:
            if attempt < max_retries:
                time.sleep(2.0)
                continue
            message = f"API error — {e}"
            if error_sink is not None:
                error_sink.append(message)
            else:
                print(f"  [label] {hlr.requirement_id}: {message}", file=sys.stderr)

    return None


def _build_label_from_api(hlr: HLRRequirement, data: dict) -> HLRLabel:
    """Build HLRLabel from AI response, with validation."""
    bus_types = data.get("bus_types", []) or []
    labels = data.get("labels", []) or []
    devices = data.get("devices", []) or []
    signal_keywords = data.get("signal_keywords", []) or []
    attr_categories = data.get("attr_categories", []) or []
    direction_keywords = data.get("direction_keywords", []) or []

    # Build enriched_text from the runtime analysis copy; structured labels
    # are handled by the 6 dims.
    enriched = analysis_text(hlr)

    return HLRLabel(
        hlr_id=hlr.requirement_id,
        bus_types=bus_types,
        labels=labels,
        devices=devices,
        signal_keywords=signal_keywords,
        attr_categories=attr_categories,
        direction_keywords=direction_keywords,
        enriched_text=enriched,
    )


def _fallback_label(hlr: HLRRequirement) -> HLRLabel:
    """Fallback: empty labels, enriched_text = runtime analysis copy."""
    return HLRLabel(
        hlr_id=hlr.requirement_id,
        enriched_text=analysis_text(hlr),
    )


def label_hlrs(
    hlr_reqs: list[HLRRequirement],
    cache_path: Path | None = None,
    profile: "ControllerProfile | None" = None,
    cache: LLMCache | None = None,
    tracker: ReuseTracker | None = None,
    cache_kind: str = KIND_HLR_LABEL,
    dynamic: DynamicConcurrency | None = None,
    cache_context_digest: str | None = None,
) -> dict[str, HLRLabel]:
    """Label all HLR requirements via the LLM factory, with caching.

    Args:
        hlr_reqs: Parsed HLR requirements.
        cache_path: Path to hlr_labels.json cache file（整批结果，全部标注完成后才落盘）。
        profile: Optional controller profile. When provided, the SYSTEM_PROMPT
            is rebuilt from `profile.ai_labeling.device_examples` /
            `.signal_examples`. When None, AMS-default examples are used
            (backward-compatible).
        cache: Optional 单条标注的内容寻址缓存（llm_cache.jsonl）。中断恢复时
            命中即复用该条标注、不再调用模型；None 时不读不写（CLI 等调用方行为不变）。
        tracker: Optional 复用计数回调，仅恢复运行传入。
        cache_kind: 缓存 kind，编入 key；调用方显式传入（缺省 KIND_HLR_LABEL）。

    Returns:
        dict mapping hlr_id → HLRLabel.

    When a frozen task snapshot is bound to the runtime context (new reverse
    tasks), the labeler role chain ``snapshot.roles["labeler"]`` is used in
    order with first-success fallback; otherwise the historical single
    ``deepseek`` env-driven client is used unchanged.
    """
    # Try batch cache first.  When a reference-context digest is supplied,
    # the recorded digest must match exactly; missing/mismatched digests are
    # treated as a cache miss so affected labels get relabeled.
    if cache_path and cache_path.exists():
        print(f"  [label] Loading cached labels from {cache_path}")
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if cache_context_digest is None or data.get("cache_context_digest") == cache_context_digest:
                loaded = {hlr_id: HLRLabel(**lbl) for hlr_id, lbl in data.get("labels", {}).items()}
                # 整批标注来自中断前 → 计入复用（tracker 仅恢复运行非 None）
                if tracker is not None and loaded:
                    tracker.add(reused=len(loaded))
                return loaded
            print("  [label] Cache context changed, re-labeling...", file=sys.stderr)
        except Exception:
            print(f"  [label] Cache invalid, re-labeling...", file=sys.stderr)

    # Build profile-aware system prompt once for the batch.
    system_prompt = _build_system_prompt(profile)

    # Resolve the labeler candidate chain. New snapshot tasks use the frozen
    # roles["labeler"] chain (registry order, first success wins; default YAML
    # has only deepseek, so behavior/output stays unchanged). Tasks without a
    # bound snapshot keep the historical env-driven single provider path.
    try:
        from app.runtime_context import current_model_snapshot
        snapshot = current_model_snapshot()
    except Exception:  # noqa: BLE001 — context lookup is best-effort only
        snapshot = None

    candidate_specs: list[dict] = []
    if snapshot is not None:
        for instance_id in tuple(getattr(snapshot, "roles", {}).get("labeler") or ()):
            binding = snapshot.resolve_client(instance_id)
            candidate_specs.append({
                "id": instance_id,
                "model": str(getattr(binding, "model", "") or ""),
                "binding": binding,
                "legacy": False,
            })
    else:
        candidate_specs.append({
            "id": LABEL_PROVIDER,
            "model": resolve_model(LABEL_PROVIDER) if cache is not None else "",
            "binding": None,
            "legacy": True,
        })

    clients: list[tuple[dict, object]] = []
    for cand in candidate_specs:
        try:
            if cand["legacy"]:
                llm = get_llm(LABEL_PROVIDER)
            else:
                llm = get_llm(cand["id"], binding=cand["binding"])
        except Exception as e:
            # factory raises ValueError when API key is missing and mock is off;
            # try the next candidate, otherwise fall back to empty labels.
            print(f"  [label] {type(e).__name__}: {e} — candidate {cand['id']} unavailable", file=sys.stderr)
            continue
        clients.append((cand, llm))
    if not clients:
        print("  [label] no labeler candidate available — using fallback (empty labels)", file=sys.stderr)
        return {req_internal_key(hlr): _fallback_label(hlr) for hlr in hlr_reqs}

    labels: dict[str, HLRLabel] = {}
    total = len(hlr_reqs)
    hits = 0
    # 同一任务同一时刻只处于一个阶段：Step 2 的并行峰值只取决于当前额度。
    # ADR-012：Celery 模式下使用全局公平分配的动态额度；inline / CLI 仍用 env。
    if dynamic is not None:
        label_concurrency = max(1, int(dynamic.max_workers))
        throttle_s = 0.0
    else:
        label_concurrency = DegradationConfig.from_env().label_concurrency
        # 逐条节流只在串行时保留：并行本身已把请求摊到多个线程，再让每个线程
        # 各睡 0.2s 只会把并行收益吃掉。
        throttle_s = _throttle_seconds() if label_concurrency <= 1 else 0.0

    primary_llm = clients[0][1]
    print(f"  [label] Labeling {total} SWHLRs via {primary_llm.model}...")
    if len(clients) > 1:
        chain_desc = " → ".join(f"{cand['id']}({cand['model']})" for cand, _ in clients)
        print(f"  [label] Labeler chain: {chain_desc}")
    # 第一遍在主线程过缓存（每条一个取消检查点，命中即成形）；未命中的条目
    # 收进 pending 统一下发到线程池。缓存命中的判定与计数只在主线程发生，
    # 日志顺序与串行版本一致，tracker 的 reused 计数也不会被并发打乱。
    pending: list[tuple[int, HLRRequirement, str, dict[str, str]]] = []
    for idx, hlr in enumerate(hlr_reqs):
        # 每条一个取消检查点：单条标注就是一次秒级模型调用，检查只是一次 Event 读取，
        # 成本可忽略。原先按步长（每 20 条）落位时，十几条的批次在整批之内只有 idx=0
        # 那一次检查 —— 用户点终止后要等剩余条目全部标完才停。
        raise_if_cancelled()
        user_prompt = _build_label_prompt(hlr)
        keys: dict[str, str] = {}
        hit_lbl: HLRLabel | None = None
        if cache is not None:
            for cand, _ in clients:
                key = compute_key(
                    kind=cache_kind,
                    provider=cand["id"],
                    model=cand["model"],
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    params=LABEL_PARAMS,
                )
                keys[cand["id"]] = key
                if hit_lbl is not None:
                    continue
                payload = cache.get(key)
                if payload is not None:
                    hit_lbl = HLRLabel(**payload)
        if hit_lbl is not None:
            hits += 1
            if tracker is not None:
                tracker.add(reused=1)
            labels[req_internal_key(hlr)] = hit_lbl
            print(f"  [label] {idx + 1}/{total} {hlr.requirement_id} HIT "
                  f"bus={hit_lbl.bus_types} devices={hit_lbl.devices[:3]}...")
            continue
        pending.append((idx, hlr, user_prompt, keys))

    def _label_one(item: tuple[int, HLRRequirement, str, dict[str, str]]) -> HLRLabel:
        _, hlr, user_prompt, keys = item
        failures: list[str] = []
        for cand, llm in clients:
            candidate_errors: list[str] = []
            lbl = _call_label_api(
                llm, hlr, system_prompt, user_prompt,
                error_sink=candidate_errors, **LABEL_PARAMS,
            )
            if lbl is not None:
                if failures:
                    print(f"  [label] {hlr.requirement_id} 前序候选失败"
                          f"（{'；'.join(failures)}），已由 {cand['id']}({cand['model']}) 替补成功")
                if cache is not None:
                    cache.put(
                        keys[cand["id"]],
                        kind=cache_kind,
                        provider=cand["id"],
                        model=cand["model"],
                        case_id=hlr.requirement_id,
                        payload=lbl.model_dump(),
                        params=LABEL_PARAMS,
                    )
                return lbl
            reason = "；".join(candidate_errors) or "调用失败"
            failures.append(f"{cand['id']}({cand['model']}): {reason}")
        # 全部候选失败才回落空标签；失败结果不写缓存，下次运行仍会重试。
        print(f"  [label] {hlr.requirement_id}: 所有标签候选均失败"
              f"（{'；'.join(failures) or '无可用候选'}），使用空标签兜底", file=sys.stderr)
        return _fallback_label(hlr)

    def _on_labeled(_pos: int, item: tuple[int, HLRRequirement, str, dict[str, str]], lbl: HLRLabel) -> None:
        idx, hlr = item[0], item[1]
        if tracker is not None:
            tracker.add(rerun=1)
        labels[req_internal_key(hlr)] = lbl
        print(f"  [label] {idx + 1}/{total} {hlr.requirement_id} "
              f"bus={lbl.bus_types} devices={lbl.devices[:3]}...")

    if pending:
        run_parallel_ordered(
            pending,
            _label_one,
            max_workers=label_concurrency,
            thread_name_prefix="hlr-label",
            serial_delay=throttle_s,
            on_result=_on_labeled,
            limit_provider=dynamic.limit_provider if dynamic else None,
            acquire_lease=dynamic.acquire_lease if dynamic else None,
            release_lease=dynamic.release_lease if dynamic else None,
        )

    # 并行时 labels 的插入顺序是完成顺序；按入参顺序重建，保证产物与串行版本
    # 逐字节一致（下游可能按 dict 顺序遍历）。
    labels = {req_internal_key(hlr): labels[req_internal_key(hlr)] for hlr in hlr_reqs}

    # 仅命中时打汇总（miss 不打印）：首跑与恢复未命中的日志格式一致，避免「全 MISS」歧义
    if cache is not None and hits:
        print(f"  [label] Cache: {hits} hit")

    # Persist cache
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        output = HLRLabelOutput(
            total_labeled=len(labels),
            labels=labels,
        )
        if cache_context_digest is None:
            cache_text = output.model_dump_json(indent=2, ensure_ascii=False)
        else:
            payload = json.loads(output.model_dump_json())
            payload["cache_context_digest"] = cache_context_digest
            cache_text = json.dumps(payload, ensure_ascii=False, indent=2)
        cache_path.write_text(cache_text, encoding="utf-8")
        print(f"  [label] Labels cached to {cache_path}")

    return labels
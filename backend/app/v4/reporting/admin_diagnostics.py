# -*- coding: utf-8 -*-
"""F3-05 管理员专用任务诊断读模型（只读、按需、白名单投影）。

事实只来自任务目录内已经落盘的最终产物：

* ``output/role_usage_audit.json``（命名空间 ``f3-04.task-role-usage.v1``，版本 1）；
* 同目录规范最终 ``multi_judge_results.json`` / ``consensus_results.json``；
* ``job.json`` 仅用于完成状态门槛与冻结的公开展示名（若存在）。

本模块不调用模型、不读当前注册表、不读日志 / job.error / 部分 ledger / Excel，
也不缓存任何投影结果。返回内容全部经过字段白名单、封闭枚举、限长安全字符串与
有界计数；原始消息、error_type、usage、提示词、判断全文永不进入响应。

两种读模型：

``load_admin_diagnostics(job_id)``
    任务级总览：``{schema_version, available, reason_code, overview}``。
``query_judge_requirements(job_id, ...)``
    逐需求页：额外带 ``schema_version/available/reason_code``；不可用时仍为正常页
    形状（``items=[]``、``total=0``），不伪造诊断行。

不可用原因固定为 ``not_complete``（仍在内存运行 / 任务清单尚未完成）或
``not_recorded``（旧任务、审计损坏 / 未知版本、规范最终结果缺失或损坏）。
任务不存在或 ID 非法由 :class:`TaskNotFoundError` 表达，由路由在管理员鉴权之后
映射为 404；未授权请求在到达本模块之前已被拒绝。
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.v4.config import get_output_root

# ---------------------------------------------------------------------------
# 固定契约常量
# ---------------------------------------------------------------------------
ADMIN_DIAGNOSTICS_SCHEMA_VERSION = 1

JOB_MANIFEST_FILENAME = "job.json"
ADMIN_DIAGNOSTICS_OUTPUT_SUBDIR = "output"
ADMIN_DIAGNOSTICS_AUDIT_FILENAME = "role_usage_audit.json"
ADMIN_DIAGNOSTICS_MULTI_FILENAME = "multi_judge_results.json"
ADMIN_DIAGNOSTICS_CONSENSUS_FILENAME = "consensus_results.json"

ADMIN_DIAGNOSTICS_AUDIT_NAMESPACE = "f3-04.task-role-usage.v1"
ADMIN_DIAGNOSTICS_AUDIT_SCHEMA_VERSION = 1
AUDIT_PUBLIC_MODEL_NAMES_KEY = "public_model_names"
AUDIT_REQUIREMENT_IDS_KEY = "requirement_ids"

UNSHOWABLE_LABEL = "不可展示的标识"
MAX_MODEL_LABEL_LENGTH = 200
MAX_QUERY_LENGTH = 200
MAX_CAUSE_FILTER_LENGTH = 64
DEFAULT_PAGE = 1
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
MAX_PAGE_DIGITS = 18
MAX_COUNT = 1_000_000_000
MAX_RETURNED_MODELS = 8
MAX_MODELS_PER_ROLE = 256
MAX_CANDIDATES_PER_ROW = 64
MAX_ACTUAL_INSTANCES = 256
MAX_DISPLAY_NAME_ENTRIES = 512
MAX_REQUIREMENT_ID_ENTRIES = 200_000

ROLE_NAMES = ("judge", "reviewer", "re_review", "narrator")

# 封闭状态码。``fallback``/``conservative``/``returned``/``configured`` 是保留的
# 固定枚举值：无身份的模板/规则回退只进 coverage，不冒充某个模型的状态。
STATUS_CODES = (
    "succeeded",
    "restored",
    "completed",
    "cache",
    "mock",
    "failed",
    "fallback",
    "conservative",
    "skipped",
    "not_invoked",
    "returned",
    "configured",
    "unknown",
)

# 封闭原因码。``adopted`` 只作为原因过滤词匹配“存在实际采用模型”的需求行；
# ``authentication``/``incomplete`` 是保留码：现有审计的 auth_or_config 合并
# 类别映射为 ``configuration``，不猜测更细的供应商原因。
CAUSE_CODES = (
    "authentication",
    "configuration",
    "timeout",
    "rate_limit",
    "server",
    "transport",
    "invalid_output",
    "incomplete",
    "early_stop",
    "budget",
    "cancelled",
    "grace_expired",
    "late_background",
    "adopted",
    "invoked_not_adopted",
    "restored_details_unavailable",
    "unknown",
)

# 与 app.v4.comparison.panel_contract.FAILURE_CATEGORIES 保持同一封闭集合；
# 本地声明避免服务层导入模型/供应商编排模块。
_FAILURE_CATEGORIES = frozenset({
    "auth_or_config",
    "rate_limit",
    "timeout",
    "transport",
    "invalid_output",
    "provider_error",
    "cancelled",
    "unknown",
})
_CATEGORY_TO_CAUSE = {
    "auth_or_config": "configuration",
    "rate_limit": "rate_limit",
    "timeout": "timeout",
    "transport": "transport",
    "invalid_output": "invalid_output",
    "provider_error": "server",
    "cancelled": "cancelled",
    "unknown": "unknown",
}
# 仅用于“没有真实尝试事件”的流程原因；不是供应商报错类别。
_FLOW_CAUSE = {
    "target_reached": "early_stop",
    "grace_expired": "grace_expired",
    "case_deadline": "budget",
    "total_budget": "budget",
    "cancelled": "cancelled",
}
_MODEL_SOURCES = frozenset({"returned", "unknown", "synthetic", "configured"})
_EVENT_KINDS = frozenset({"attempt", "settlement"})
_EVENT_OUTCOMES = frozenset({"succeeded", "failed", "skipped"})
_EVENT_SOURCES = frozenset({"llm", "mock", "cache", "fallback", "conservative"})

_JOB_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_PAGE_DIGITS_RE = re.compile(r"[0-9]{1,18}")
# 标识中绝不应出现的端点/凭据形态；普通模型标识（含 org/model、版本点号、
# 合法长实例名和中文展示名）不受影响。不能直接以共享 redact_text 的“全文改变”
# 拒绝标识：它会把 40+ 字符合法模型名当不透明令牌，并规范内部空白。
_SCHEME_PREFIX_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://")
_AUTH_VALUE_RE = re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=\-]{4,}")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:api[_\- ]?key|apikey|access[_\- ]?key|secret[_\- ]?key|"
    r"client[_\- ]?secret|secret|password|passwd|access[_\- ]?token|"
    r"refresh[_\- ]?token|token|private[_\- ]?key)\s*[:=]\s*\S+"
)
_CREDENTIAL_SHAPE_RE = re.compile(
    r"(?i)(?:"
    r"(?:^|[^a-z0-9])(?:sk|pk|rk|hf|gh[pousr]|glpat|npm)[_-][a-z0-9_\-]{8,}"
    r"|\bgithub_pat_[a-z0-9_]{20,}\b"
    r"|\bxox[baprs]-[a-z0-9\-]{10,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bAIza[0-9A-Za-z_\-]{20,}\b"
    r"|\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r")"
)

# 不可见 / 控制 / 代理 / 行分隔字符。除去它们后仍需非空且不超长才可展示。
_DROP_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


class TaskNotFoundError(LookupError):
    """任务不存在、ID 非法或任务目录没有可识别清单。路由映射为管理员 404。"""


class AdminDiagnosticsQueryError(ValueError):
    """分页 / 过滤参数不合法。消息为固定内部文案，不携带用户原值；路由映射 422。"""


# ---------------------------------------------------------------------------
# 安全字符串 / 计数的原子工具
# ---------------------------------------------------------------------------
def _sanitize_visible(value: Any, *, max_len: int = MAX_MODEL_LABEL_LENGTH) -> str:
    """返回去除控制类字符并修整首尾空白的可见字符串；非法/超长返回空串。"""
    if not isinstance(value, str):
        return ""
    cleaned = "".join(
        ch for ch in value if unicodedata.category(ch) not in _DROP_CATEGORIES
    ).strip()
    if not cleaned or len(cleaned) > max_len:
        return ""
    return cleaned


def _looks_sensitive_identifier(value: str) -> bool:
    """只看明确的端点/凭据形态；不把任意长标识或连续空格当秘密。"""
    return bool(
        _SCHEME_PREFIX_RE.search(value)
        or _CREDENTIAL_SHAPE_RE.search(value)
        or _AUTH_VALUE_RE.search(value)
        or _SECRET_ASSIGNMENT_RE.search(value)
    )


def _clean_identifier(value: Any) -> str | None:
    """模型名/实例名/展示名：去控制字符、有界、保留合法长标识与内部空格；
    仅明确的端点或凭据形态整个拒绝，不做部分打码。"""
    cleaned = _sanitize_visible(value, max_len=MAX_MODEL_LABEL_LENGTH)
    if not cleaned or _looks_sensitive_identifier(cleaned):
        return None
    return cleaned


def _public_identifier(value: Any) -> str:
    """模型与实例标识的公开投影；敏感形态统一回退固定占位。"""
    return _clean_identifier(value) or UNSHOWABLE_LABEL


def _public_business_id(value: Any) -> str:
    """case / 规范需求编号是业务可读标识：只去控制字符并限长，不做凭据猜测。"""
    return _sanitize_visible(value, max_len=MAX_MODEL_LABEL_LENGTH) or UNSHOWABLE_LABEL


def _strict_nonnegative_int(value: Any, *, default: int | None = None) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    if value < 0:
        return default
    return min(value, MAX_COUNT)


def _strict_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _read_json(path: Path) -> Any:
    """尽力读取 JSON；缺失 / 非普通文件 / 坏编码 / 坏 JSON / 太深嵌套均返回 None。"""
    try:
        if not path.is_file():
            return None
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:  # noqa: BLE001 — 不可读等价于无正式记录，失败关闭
        return None


def _memory_job_status(job_id: str) -> str | None:
    """当前进程内存里的任务状态；磁盘历史在重启后没有内存项。"""
    try:
        from app.job_manager import job_manager

        job = job_manager.get_job(job_id)
    except Exception:  # noqa: BLE001 — 诊断读取不应因可选内存态异常而 500
        return None
    if job is None:
        return None
    status = getattr(job, "status", None)
    value = getattr(status, "value", status)
    return value if isinstance(value, str) else "unknown"


# ---------------------------------------------------------------------------
# 磁盘事实读取与版本门槛
# ---------------------------------------------------------------------------
def _valid_audit_document(audit: Any) -> bool:
    return (
        isinstance(audit, Mapping)
        and audit.get("namespace") == ADMIN_DIAGNOSTICS_AUDIT_NAMESPACE
        and type(audit.get("schema_version")) is int
        and audit.get("schema_version") == ADMIN_DIAGNOSTICS_AUDIT_SCHEMA_VERSION
        and isinstance(audit.get("roles"), Mapping)
    )


def _valid_results_document(document: Any) -> bool:
    if not isinstance(document, Mapping):
        return False
    results = document.get("results")
    if not isinstance(results, list):
        return False
    seen: set[str] = set()
    for result in results:
        if not isinstance(result, Mapping):
            return False
        case_id = result.get("case_id")
        if not isinstance(case_id, str) or not case_id or case_id in seen:
            return False
        seen.add(case_id)
    return True


def _load_admin_state(job_id: Any) -> tuple[str | None, dict[str, Any], Mapping[str, Any] | None, Mapping[str, Any] | None, Mapping[str, Any] | None]:
    """返回 (不可用原因或 None, 清单, 审计, 最终裁判文档, 最终评审文档)。"""
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        raise TaskNotFoundError("task not found")

    memory_status = _memory_job_status(job_id)
    job_dir = Path(get_output_root()) / "v4" / job_id
    manifest = _read_json(job_dir / JOB_MANIFEST_FILENAME)
    if memory_status is None and not isinstance(manifest, Mapping):
        raise TaskNotFoundError("task not found")
    if memory_status is not None and memory_status != "completed":
        return "not_complete", {}, None, None, None
    if not isinstance(manifest, Mapping) or manifest.get("status") != "completed":
        return "not_complete", {}, None, None, None

    output_dir = job_dir / ADMIN_DIAGNOSTICS_OUTPUT_SUBDIR
    audit = _read_json(output_dir / ADMIN_DIAGNOSTICS_AUDIT_FILENAME)
    if not _valid_audit_document(audit):
        return "not_recorded", manifest, None, None, None
    multi = _read_json(output_dir / ADMIN_DIAGNOSTICS_MULTI_FILENAME)
    consensus = _read_json(output_dir / ADMIN_DIAGNOSTICS_CONSENSUS_FILENAME)
    if not _valid_results_document(multi) or not _valid_results_document(consensus):
        return "not_recorded", manifest, None, None, None
    return None, manifest, audit, multi, consensus


# ---------------------------------------------------------------------------
# 冻结展示名与需求编号（最终审计随附的冻结公开值优先；旧/手工记录才回退参数）
# ---------------------------------------------------------------------------
def _extract_display_names(
    manifest: Mapping[str, Any], audit: Mapping[str, Any] | None = None
) -> dict[str, str]:
    names: dict[str, str] = {}
    params = manifest.get("params")

    def collect_models(value: Any) -> None:
        if not isinstance(value, Mapping):
            return
        for index, (raw_id, model) in enumerate(value.items()):
            if index >= MAX_DISPLAY_NAME_ENTRIES:
                break
            key = _clean_identifier(raw_id)
            if key is None or not isinstance(model, Mapping):
                continue
            label = _clean_identifier(model.get("display_name"))
            if label is None:
                continue
            names.setdefault(key, label)

    def collect_names(value: Any) -> None:
        if not isinstance(value, Mapping):
            return
        for index, (raw_id, raw_name) in enumerate(value.items()):
            if index >= MAX_DISPLAY_NAME_ENTRIES:
                break
            key = _clean_identifier(raw_id)
            if key is not None and key not in names:
                label = _clean_identifier(raw_name)
                if label is not None:
                    names[key] = label

    # 新任务的最终审计保存了创建快照时的公开 id→display_name；优先于任何
    # 历史/手工 params 形状，避免展示名退化成实例 ID。
    if isinstance(audit, Mapping):
        collect_names(audit.get(AUDIT_PUBLIC_MODEL_NAMES_KEY))
    if isinstance(params, Mapping):
        for key in ("model_snapshot", "snapshot_public"):
            container = params.get(key)
            if isinstance(container, Mapping):
                collect_models(container.get("models"))
        collect_models(params.get("models"))
        collect_names(params.get("display_names"))
        selection = params.get("judge_selection")
        if isinstance(selection, Mapping):
            collect_models(selection.get("models"))
            collect_names(selection.get("display_names"))
    return names


def _extract_requirement_ids(audit: Mapping[str, Any]) -> dict[str, str]:
    """最终审计里 case_id→规范 hlr_id 的冻结对应；仅内存索引，返回时仍受白名单约束。"""
    raw = audit.get(AUDIT_REQUIREMENT_IDS_KEY)
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, str] = {}
    for index, (case_id, requirement_id) in enumerate(raw.items()):
        if index >= MAX_REQUIREMENT_ID_ENTRIES:
            break
        if (
            isinstance(case_id, str) and case_id
            and isinstance(requirement_id, str) and requirement_id.strip()
        ):
            result[case_id] = requirement_id
    return result


# ---------------------------------------------------------------------------
# 角色事件白名单（不保留任何自由文本 / usage / error_type / failure_type）
# ---------------------------------------------------------------------------
def _sanitize_events(raw: Any, *, expected_role: str) -> list[dict[str, Any]]:
    if not isinstance(raw, (list, tuple)):
        return []
    events: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        if item.get("role") != expected_role:
            continue
        kind = item.get("event")
        if not isinstance(kind, str) or kind not in _EVENT_KINDS:
            continue
        outcome = item.get("outcome")
        if not isinstance(outcome, str) or outcome not in _EVENT_OUTCOMES:
            outcome = None
        source = item.get("source")
        if not isinstance(source, str) or source not in _EVENT_SOURCES:
            source = None
        model_source = item.get("model_source")
        if not isinstance(model_source, str) or model_source not in _MODEL_SOURCES:
            model_source = None
        raw_category = item.get("failure_category")
        category = (
            raw_category
            if isinstance(raw_category, str) and raw_category in _FAILURE_CATEGORIES
            else None
        )
        raw_instance = item.get("instance_id")
        instance_id = _public_identifier(raw_instance) if isinstance(raw_instance, str) and raw_instance else None
        raw_configured = item.get("configured_model")
        configured = _public_identifier(raw_configured) if isinstance(raw_configured, str) and raw_configured else None
        raw_returned = item.get("returned_model")
        returned = _public_identifier(raw_returned) if isinstance(raw_returned, str) and raw_returned else None
        raw_case = item.get("case_id")
        events.append({
            "event": kind,
            "outcome": outcome,
            "source": source,
            "instance_id": instance_id,
            "configured_model": configured,
            "returned_model": returned,
            "model_source": model_source,
            "synthetic_mock": item.get("synthetic_mock") is True,
            "failure_category": category,
            "case_id": raw_case if isinstance(raw_case, str) else None,
        })
    return events


def _is_mock_event(event: Mapping[str, Any]) -> bool:
    return bool(
        event.get("synthetic_mock") is True
        or event.get("model_source") == "synthetic"
        or event.get("source") == "mock"
    )


def _trusted_returned(event: Mapping[str, Any]) -> str | None:
    if _is_mock_event(event):
        return None
    if event.get("model_source") == "returned":
        return event.get("returned_model")
    return None


def _cause_of(event: Mapping[str, Any]) -> str:
    return _CATEGORY_TO_CAUSE.get(event.get("failure_category"), "unknown")


def _failure_cause(events: list[Mapping[str, Any]]) -> str:
    """真实失败事件的封闭原因；优先首个非取消类别，其次取消，否则 unknown。"""
    mapped = [_cause_of(event) for event in events]
    for cause in mapped:
        if cause not in ("unknown", "cancelled"):
            return cause
    if "cancelled" in mapped:
        return "cancelled"
    return "unknown"


# ---------------------------------------------------------------------------
# 有界模型聚合
# ---------------------------------------------------------------------------
class _ModelAccumulator:
    def __init__(self) -> None:
        self.order: list[str] = []
        self._seen: set[str] = set()
        self._configured: dict[str, str] = {}
        self._returned: dict[str, list[str]] = {}
        self._counts: dict[tuple[str, str], int] = {}

    def seed(self, instance_id: str | None) -> None:
        if not instance_id or instance_id in self._seen:
            return
        if len(self.order) >= MAX_MODELS_PER_ROLE:
            return
        self._seen.add(instance_id)
        self.order.append(instance_id)

    def observe(
        self,
        instance_id: Any,
        *,
        configured_model: Any = None,
        returned_model: Any = None,
    ) -> None:
        key = instance_id if isinstance(instance_id, str) and instance_id else None
        if key is None:
            return
        self.seed(key)
        if key not in self._seen:
            return
        configured = _public_identifier(configured_model) if isinstance(configured_model, str) and configured_model else None
        if configured is not None:
            previous = self._configured.get(key)
            if previous is None or (previous == UNSHOWABLE_LABEL and configured != UNSHOWABLE_LABEL):
                self._configured[key] = configured
        if isinstance(returned_model, str) and returned_model:
            bucket = self._returned.setdefault(key, [])
            public_returned = _public_identifier(returned_model)
            if len(bucket) < MAX_RETURNED_MODELS and public_returned not in bucket:
                bucket.append(public_returned)

    def add(self, instance_id: str | None, status_code: str, count: int = 1) -> None:
        if not instance_id or status_code not in STATUS_CODES or count <= 0:
            return
        key = (instance_id, status_code)
        previous = self._counts.get(key, 0)
        self._counts[key] = min(MAX_COUNT, previous + count)

    def render(self, display_names: Mapping[str, str]) -> list[dict[str, Any]]:
        rendered: list[dict[str, Any]] = []
        for instance_id in self.order:
            positive = 0
            for status_code in STATUS_CODES:
                count = self._counts.get((instance_id, status_code), 0)
                if count <= 0:
                    continue
                if len(rendered) >= MAX_MODELS_PER_ROLE:
                    return rendered
                positive += 1
                rendered.append({
                    "instance_id": instance_id,
                    "display_name": display_names.get(instance_id, instance_id),
                    "configured_model": self._configured.get(instance_id),
                    "returned_models": list(self._returned.get(instance_id, ())),
                    "status_code": status_code,
                    "count": count,
                })
            if positive == 0 and len(rendered) < MAX_MODELS_PER_ROLE:
                # 只有“实际实例”名单证实身份，却没有可计数事件：中性未知零次。
                rendered.append({
                    "instance_id": instance_id,
                    "display_name": display_names.get(instance_id, instance_id),
                    "configured_model": self._configured.get(instance_id),
                    "returned_models": list(self._returned.get(instance_id, ())),
                    "status_code": "unknown",
                    "count": 0,
                })
        return rendered


def _observed_instances(raw: Any, display_names: Mapping[str, str], acc: _ModelAccumulator) -> None:
    if not isinstance(raw, (list, tuple)):
        return
    for index, value in enumerate(raw):
        if index >= MAX_ACTUAL_INSTANCES:
            break
        if not isinstance(value, str) or not value:
            continue
        instance_id = _public_identifier(value)
        acc.seed(instance_id)
        acc.observe(instance_id, configured_model=None, returned_model=None)


def _role_record(roles: Mapping[str, Any], role: str) -> Mapping[str, Any] | None:
    record = roles.get(role)
    return record if isinstance(record, Mapping) and record else None


def _project_event_models(
    events: list[Mapping[str, Any]],
    acc: _ModelAccumulator,
    *,
    count_successes: bool = True,
) -> None:
    """下游角色（评审 / 重审 / 叙述）的通用“事件→模型状态”投影。

    成功以 settlement 为准（attempt succeeded 只是调用返回，不单独算完成）；
    失败只计真实 attempt failed，一个尝试事件最多一次。若某审计片段完全没有
    settlement，则以 succeeded attempt 兜底计数，避免把“返回成功”显示为未知。
    叙述角色已有规范化 ``entries`` 时由 entries 计成功（``count_successes=False``），
    事件仍用于失败尝试、身份与归属，避免同一完成被两条事实重复计数。
    """
    for event in events:
        instance_id = event.get("instance_id")
        if not instance_id:
            continue
        acc.observe(
            instance_id,
            configured_model=event.get("configured_model"),
            returned_model=_trusted_returned(event),
        )

    for event in events:
        if event.get("event") != "attempt" or event.get("outcome") != "failed":
            continue
        instance_id = event.get("instance_id")
        if not instance_id:
            continue
        if _is_mock_event(event):
            acc.add(instance_id, "mock")
        else:
            cause = _cause_of(event)
            acc.add(instance_id, "skipped" if cause == "cancelled" else "failed")

    if not count_successes:
        return

    success_keys: set[tuple[str, str]] = set()
    for event in events:
        if event.get("event") != "settlement" or event.get("outcome") != "succeeded":
            continue
        instance_id = event.get("instance_id")
        if not instance_id:
            continue
        if _is_mock_event(event):
            status = "mock"
        elif event.get("source") == "llm":
            status = "succeeded"
        elif event.get("source") == "cache":
            status = "cache"
        elif event.get("source") in ("fallback", "conservative"):
            continue
        else:
            status = "unknown"
        acc.add(instance_id, status)
        success_keys.add((instance_id, str(event.get("source"))))

    if success_keys:
        return
    for event in events:
        if event.get("event") != "attempt" or event.get("outcome") != "succeeded":
            continue
        instance_id = event.get("instance_id")
        if not instance_id:
            continue
        if _is_mock_event(event):
            status = "mock"
        elif event.get("source") == "llm":
            status = "succeeded"
        elif event.get("source") == "cache":
            status = "cache"
        else:
            status = "unknown"
        acc.add(instance_id, status)


# ---------------------------------------------------------------------------
# 裁判角色：总览模型覆盖 + 逐需求规范采用/其他候选
# ---------------------------------------------------------------------------
def _normalize_attribution_map(raw: Any) -> dict[str, Mapping[str, Any]]:
    if not isinstance(raw, Mapping):
        return {}
    normalized: dict[str, Mapping[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(key, str) and key and isinstance(value, Mapping):
            normalized[key] = value
    return normalized


def _re_review_final_attributions(
    multi_meta: Mapping[str, Any], roles: Mapping[str, Any]
) -> dict[str, dict[str, Mapping[str, Any]]]:
    """最终重审替换后的归属：re_review.audit.attributions（只含成功替换者）。"""
    candidates: list[Any] = []
    rr_role = roles.get("re_review")
    if isinstance(rr_role, Mapping):
        rr_audit = rr_role.get("audit")
        if isinstance(rr_audit, Mapping):
            candidates.append(rr_audit.get("attributions"))
    rr_meta = multi_meta.get("re_review")
    if isinstance(rr_meta, Mapping):
        candidates.append(rr_meta.get("attributions"))
    for raw in candidates:
        if not isinstance(raw, Mapping):
            continue
        result: dict[str, dict[str, Mapping[str, Any]]] = {}
        for case_id, judges in raw.items():
            if isinstance(case_id, str) and case_id and isinstance(judges, Mapping):
                result[case_id] = _normalize_attribution_map(judges)
        if result:
            return result
    return {}


def _adopted_for_case(
    result: Mapping[str, Any], meta: Mapping[str, Any] | None
) -> tuple[str, list[tuple[str, str]]]:
    """返回 (adoption_state, [(raw_id, public_id)])；None/非列表不是权威零采用。"""
    raw = result.get("adopted_order")
    if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
        return "unknown", []
    adopted: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw_id in raw:
        public_id = _public_identifier(raw_id)
        if public_id in seen:
            continue
        seen.add(public_id)
        adopted.append((raw_id, public_id))
        if len(adopted) >= MAX_CANDIDATES_PER_ROW:
            break
    return ("with" if adopted else "without"), adopted


def _classify_other_candidate(
    *,
    restored: bool,
    key_events: list[Mapping[str, Any]],
    decision: str | None,
    invocations: int | None,
    attempt_events_count: int,
) -> tuple[str, str]:
    if restored:
        return "restored", "restored_details_unavailable"

    failed = [
        event for event in key_events
        if event.get("event") == "attempt" and event.get("outcome") == "failed"
    ]
    failed_real = [event for event in failed if not _is_mock_event(event)]
    failed_mock = [event for event in failed if _is_mock_event(event)]
    succeeded_real = [
        event for event in key_events
        if event.get("event") in ("attempt", "settlement")
        and event.get("outcome") == "succeeded"
        and not _is_mock_event(event)
    ]
    succeeded_mock = [
        event for event in key_events
        if event.get("event") in ("attempt", "settlement")
        and event.get("outcome") == "succeeded"
        and _is_mock_event(event)
    ]

    if failed_real:
        cause = _failure_cause(failed_real)
        return ("skipped" if cause == "cancelled" else "failed"), cause
    if failed_mock:
        return "mock", _failure_cause(failed_mock)
    if succeeded_real or succeeded_mock:
        status = "mock" if (succeeded_mock and not succeeded_real) else "completed"
        if decision == "cancelled":
            return status, "cancelled"
        if decision == "target_reached":
            return status, "late_background"
        return status, "invoked_not_adopted"

    flow_cause = _FLOW_CAUSE.get(decision or "")
    if flow_cause is None:
        return "unknown", "unknown"
    pending = None if invocations is None else invocations - attempt_events_count
    status = "not_invoked" if pending is not None and pending <= 0 else "unknown"
    return status, flow_cause


def _judge_projection(
    multi_doc: Mapping[str, Any],
    audit: Mapping[str, Any],
    roles: Mapping[str, Any],
    display_names: Mapping[str, str],
    requirement_ids: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], bool | None]:
    """返回 (逐需求内部行, coverage, models, executed)。"""
    record = _role_record(roles, "judge")
    multi_meta = multi_doc.get("metadata")
    if not isinstance(multi_meta, Mapping):
        multi_meta = {}

    raw_cases_meta = multi_meta.get("cases")
    meta_index: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_cases_meta, list):
        for item in raw_cases_meta:
            if not isinstance(item, Mapping):
                continue
            raw_case_id = item.get("case_id")
            if isinstance(raw_case_id, str) and raw_case_id not in meta_index:
                meta_index[raw_case_id] = item

    rr_attrs = _re_review_final_attributions(multi_meta, roles)
    raw_actual = record.get("actual_instances") if record is not None else None
    raw_record_events = record.get("role_usage") if record is not None else None
    if isinstance(raw_record_events, list):
        aggregate_events = _sanitize_events(raw_record_events, expected_role="judge")
    elif isinstance(multi_meta.get("judge_usage"), list):
        aggregate_events = _sanitize_events(multi_meta.get("judge_usage"), expected_role="judge")
    else:
        aggregate_events = []
    raw_candidates_global = audit.get("candidates")
    if not isinstance(raw_candidates_global, list):
        raw_candidates_global = []
    task_is_mock = multi_meta.get("use_mock") is True or multi_meta.get("mode") == "mock"

    acc = _ModelAccumulator()
    _observed_instances(raw_actual, display_names, acc)
    rows: list[dict[str, Any]] = []
    with_adopted = 0
    without_adopted = 0
    unknown_adoption = 0
    restored_cases = 0
    any_adopted = False
    any_restored = False

    for result in multi_doc["results"]:
        raw_case_id = result["case_id"]
        public_case = _public_business_id(raw_case_id)
        meta = meta_index.get(raw_case_id)
        requirement_raw = None
        if meta is not None:
            requirement_raw = meta.get("requirement_id") or meta.get("hlr_id")
        if not isinstance(requirement_raw, str) or not requirement_raw:
            requirement_raw = result.get("requirement_id") or result.get("hlr_id")
        if not isinstance(requirement_raw, str) or not requirement_raw:
            requirement_raw = (requirement_ids or {}).get(raw_case_id)
        public_requirement = _public_business_id(requirement_raw) if isinstance(requirement_raw, str) and requirement_raw else public_case

        restored = bool(
            meta is not None
            and (meta.get("status") == "restored" or meta.get("recovered") is True)
        )
        if restored:
            restored_cases += 1
            any_restored = True

        if meta is not None and isinstance(meta.get("role_usage"), list):
            events = _sanitize_events(meta.get("role_usage"), expected_role="judge")
        else:
            events = [event for event in aggregate_events if event.get("case_id") == raw_case_id]

        # 最终归属：初赛元数据 + 忠实重审成功替换后的规范归属。
        raw_attrs: dict[str, Mapping[str, Any]] = {}
        if meta is not None:
            raw_attrs.update(_normalize_attribution_map(meta.get("attributions")))
        raw_attrs.update(rr_attrs.get(raw_case_id, {}))

        adoption_state, adopted_raw = _adopted_for_case(result, meta)
        adopted_keys: set[str] = set()
        adopted_public: list[dict[str, str]] = []
        for raw_id, public_id in adopted_raw:
            if public_id in adopted_keys:
                continue
            adopted_keys.add(public_id)
            attr = raw_attrs.get(raw_id)
            configured = returned = None
            synthetic = False
            if isinstance(attr, Mapping):
                configured_raw = attr.get("configured_model")
                configured = configured_raw if isinstance(configured_raw, str) and configured_raw else None
                synthetic = attr.get("synthetic_mock") is True or attr.get("model_source") == "synthetic"
                if attr.get("model_source") == "returned" and not synthetic:
                    returned_raw = attr.get("returned_model")
                    returned = returned_raw if isinstance(returned_raw, str) and returned_raw else None
            acc.observe(public_id, configured_model=configured, returned_model=returned)
            if restored:
                acc.add(public_id, "restored")
            elif synthetic or (attr is None and task_is_mock):
                acc.add(public_id, "mock")
            else:
                acc.add(public_id, "succeeded")
            adopted_public.append({"instance_id": public_id, "display_name": display_names.get(public_id, public_id)})

        for event in events:
            if event.get("instance_id"):
                acc.observe(
                    event["instance_id"],
                    configured_model=event.get("configured_model"),
                    returned_model=_trusted_returned(event),
                )

        # 真实失败尝试：无论该实例是否在别案 / 本案被采用，都保留可见。
        for event in events:
            instance_id = event.get("instance_id")
            if not instance_id or event.get("event") != "attempt" or event.get("outcome") != "failed":
                continue
            if _is_mock_event(event):
                acc.add(instance_id, "mock")
            else:
                cause = _cause_of(event)
                acc.add(instance_id, "skipped" if cause == "cancelled" else "failed")

        # 成功调用但最终未采用：仅背景完成（每案每实例一次），永不进 adopted。
        late_success_seen: set[str] = set()
        for event in events:
            instance_id = event.get("instance_id")
            if (
                not instance_id
                or instance_id in adopted_keys
                or instance_id in late_success_seen
                or event.get("outcome") != "succeeded"
                or event.get("event") not in ("attempt", "settlement")
            ):
                continue
            late_success_seen.add(instance_id)
            if _is_mock_event(event):
                # mock 来源不进真实 actual 模型；由逐需求 others 标出模拟状态。
                continue
            acc.add(instance_id, "completed")

        # 其他候选：冻结候选顺序（案件元数据优先，其次结果行，再任务级名单），
        # 再补事件 / 归属中出现但不在候选名单的实例；不把任务级名单无条件并进
        # 已有逐案候选的案件。
        candidate_ids: list[str] = []
        seen_candidates: set[str] = set()
        primary_candidates: Any = None
        if meta is not None and isinstance(meta.get("candidates"), list):
            primary_candidates = meta.get("candidates")
        elif isinstance(result.get("candidate_providers"), list):
            primary_candidates = result.get("candidate_providers")
        elif isinstance(raw_candidates_global, list):
            primary_candidates = raw_candidates_global
        candidate_sources: list[Any] = [
            primary_candidates if primary_candidates is not None else [],
            [event.get("instance_id") for event in events if event.get("instance_id")],
            list(raw_attrs.keys()),
        ]
        for source in candidate_sources:
            if not isinstance(source, (list, tuple)):
                continue
            for raw_id in source:
                if not isinstance(raw_id, str) or not raw_id:
                    continue
                public_id = _public_identifier(raw_id)
                if public_id in adopted_keys or public_id in seen_candidates:
                    continue
                seen_candidates.add(public_id)
                candidate_ids.append(public_id)
                if len(candidate_ids) >= MAX_CANDIDATES_PER_ROW:
                    break
            if len(candidate_ids) >= MAX_CANDIDATES_PER_ROW:
                break

        decision_raw = None
        if meta is not None:
            decision_raw = meta.get("decision")
        if not isinstance(decision_raw, str) or not decision_raw:
            decision_raw = result.get("decision")
        decision = decision_raw if isinstance(decision_raw, str) and decision_raw else None
        invocations = None
        if meta is not None:
            invocations = _strict_nonnegative_int(meta.get("invocations"), default=None)
        attempt_events_count = sum(
            1 for event in events
            if event.get("event") == "attempt" and event.get("outcome") in ("succeeded", "failed")
        )

        others_public: list[dict[str, str]] = []
        for public_id in candidate_ids:
            key_events = [event for event in events if event.get("instance_id") == public_id]
            status_code, cause_code = _classify_other_candidate(
                restored=restored,
                key_events=key_events,
                decision=decision,
                invocations=invocations,
                attempt_events_count=attempt_events_count,
            )
            others_public.append({
                "instance_id": public_id,
                "display_name": display_names.get(public_id, public_id),
                "status_code": status_code,
                "cause_code": cause_code,
            })

        if adoption_state == "with":
            with_adopted += 1
            any_adopted = True
        elif adoption_state == "without":
            without_adopted += 1
        else:
            unknown_adoption += 1

        rows.append({
            "public": {
                "case_id": public_case,
                "requirement_id": public_requirement,
                "adopted": adopted_public,
                "others": others_public,
            },
            "adoption_state": adoption_state,
        })

    coverage: dict[str, Any] = {
        "requirements_total": len(rows),
        "with_adopted": with_adopted,
        "without_adopted": without_adopted,
        "unknown_adoption": unknown_adoption,
    }
    if isinstance(raw_cases_meta, list):
        coverage["restored_cases"] = restored_cases

    if record is None:
        executed: bool | None = None
    else:
        # 明确的采用 / 事件 / 实际实例证据才算执行过；只有恢复案件（尤其 K=0）
        # 而没有任何新证据时，空事件不能证明“从未调用” → None。
        raw_actual_present = isinstance(raw_actual, (list, tuple)) and any(
            isinstance(value, str) and value for value in raw_actual
        )
        raw_events_present = isinstance(raw_record_events, (list, tuple)) and len(raw_record_events) > 0
        if raw_actual_present or raw_events_present or aggregate_events or any_adopted:
            executed = True
        elif any_restored:
            executed = None
        else:
            executed = False

    return rows, coverage, acc.render(display_names), executed


# ---------------------------------------------------------------------------
# 评审 / 重审 / 叙述：阶段汇总 + 已关联到案件的结构化计数
# ---------------------------------------------------------------------------
def _reviewer_projection(
    consensus_doc: Mapping[str, Any],
    roles: Mapping[str, Any],
    display_names: Mapping[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool | None]:
    record = _role_record(roles, "reviewer")
    if record is None:
        return {}, [], None
    raw_events = record.get("role_usage")
    events = _sanitize_events(raw_events, expected_role="reviewer")
    raw_actual = record.get("actual_instances")
    acc = _ModelAccumulator()
    _observed_instances(raw_actual, display_names, acc)
    _project_event_models(events, acc)

    metadata = record.get("metadata")
    if not isinstance(metadata, Mapping):
        metadata = consensus_doc.get("metadata")
    if not isinstance(metadata, Mapping):
        metadata = {}

    raw_sources = metadata.get("sources") if isinstance(metadata.get("sources"), Mapping) else {}
    sources = {
        key: _strict_nonnegative_int(raw_sources.get(key), default=0)
        for key in ("fresh", "cache", "fallback", "conservative", "mock")
    }
    raw_k = metadata.get("k_distribution") if isinstance(metadata.get("k_distribution"), Mapping) else {}
    k_distribution = {
        key: _strict_nonnegative_int(raw_k.get(key), default=0)
        for key in ("0", "1", "2", "3")
    }
    failed_attempts = _strict_nonnegative_int(metadata.get("failed_role_attempts"), default=0)
    coverage: dict[str, Any] = {
        "requirements_total": len(consensus_doc["results"]),
        "sources": sources,
        "k_distribution": k_distribution,
        "failed_role_attempts": failed_attempts,
    }
    evidence = bool(
        events
        or (isinstance(raw_events, (list, tuple)) and len(raw_events) > 0)
        or (isinstance(raw_actual, (list, tuple)) and len(raw_actual) > 0)
        or any(value > 0 for value in sources.values())
        or any(value > 0 for value in k_distribution.values())
        or failed_attempts > 0
    )
    executed = True if evidence else False
    return coverage, acc.render(display_names), executed


def _re_review_projection(
    multi_doc: Mapping[str, Any],
    roles: Mapping[str, Any],
    display_names: Mapping[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool | None]:
    record = _role_record(roles, "re_review")
    if record is None:
        return {}, [], None
    raw_events = record.get("role_usage")
    events = _sanitize_events(raw_events, expected_role="re_review")
    raw_actual = record.get("actual_instances")
    acc = _ModelAccumulator()
    _observed_instances(raw_actual, display_names, acc)
    _project_event_models(events, acc)

    audit = record.get("audit")
    if not isinstance(audit, Mapping) or not audit:
        multi_meta = multi_doc.get("metadata")
        fallback = multi_meta.get("re_review") if isinstance(multi_meta, Mapping) else None
        audit = fallback if isinstance(fallback, Mapping) else {}

    raw_sources = audit.get("sources") if isinstance(audit.get("sources"), Mapping) else {}
    sources = {
        key: _strict_nonnegative_int(raw_sources.get(key), default=0)
        for key in ("fresh", "cache", "mock", "failed")
    }
    attempted_cases = _strict_nonnegative_int(audit.get("attempted_cases"), default=0)
    updated_cases = _strict_nonnegative_int(audit.get("updated_cases"), default=0)
    raw_updated = audit.get("updated_judges")
    updated_judges = 0
    if isinstance(raw_updated, Mapping):
        for value in raw_updated.values():
            if isinstance(value, (list, tuple)):
                updated_judges += len(value)
            else:
                updated_judges += _strict_nonnegative_int(value, default=0)
        updated_judges = min(updated_judges, MAX_COUNT)
    else:
        updated_judges = _strict_nonnegative_int(raw_updated, default=0)
    raw_skipped = audit.get("skipped_zero_judge_cases")
    if isinstance(raw_skipped, (list, tuple)):
        skipped_zero = min(len(raw_skipped), MAX_COUNT)
    else:
        skipped_zero = _strict_nonnegative_int(raw_skipped, default=0)

    coverage: dict[str, Any] = {
        "attempted_cases": attempted_cases,
        "updated_cases": updated_cases,
        "updated_judges": updated_judges,
        "skipped_zero_judge_cases": skipped_zero,
        "sources": sources,
    }
    evidence = bool(
        events
        or (isinstance(raw_events, (list, tuple)) and len(raw_events) > 0)
        or (isinstance(raw_actual, (list, tuple)) and len(raw_actual) > 0)
        or any(value > 0 for value in sources.values())
        or attempted_cases > 0
        or updated_cases > 0
        or updated_judges > 0
    )
    explicit = _strict_bool(record.get("executed"))
    if evidence:
        executed: bool | None = True
    elif explicit is not None:
        # executed:false 只在没有任何尝试 / 实际实例证据时成立。
        executed = explicit
    else:
        executed = None if not audit else False
    return coverage, acc.render(display_names), executed


def _narrator_projection(
    roles: Mapping[str, Any],
    display_names: Mapping[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool | None]:
    record = _role_record(roles, "narrator")
    if record is None:
        return {}, [], None
    raw_events = record.get("role_usage")
    events = _sanitize_events(raw_events, expected_role="narrator")
    raw_actual = record.get("actual_instances")
    raw_entries = record.get("entries")
    entries = raw_entries if isinstance(raw_entries, list) else []
    has_usable_entries = any(isinstance(entry, Mapping) for entry in entries)
    acc = _ModelAccumulator()
    _observed_instances(raw_actual, display_names, acc)
    _project_event_models(events, acc, count_successes=not has_usable_entries)
    source_counts = {key: 0 for key in ("llm", "cache", "fallback", "conservative", "mock", "unknown")}

    if has_usable_entries:
        for entry in entries:
            if not isinstance(entry, Mapping):
                source_counts["unknown"] = min(MAX_COUNT, source_counts["unknown"] + 1)
                continue
            narrative_source = entry.get("narrative_source")
            source_key = narrative_source if isinstance(narrative_source, str) and narrative_source in source_counts else "unknown"
            source_counts[source_key] = min(MAX_COUNT, source_counts[source_key] + 1)

            raw_instance = entry.get("narrator_instance_id")
            instance_id = _public_identifier(raw_instance) if isinstance(raw_instance, str) and raw_instance else None
            model_source = entry.get("narrator_model_source")
            mock_flag = (
                entry.get("narrator_mock") is True
                or model_source == "synthetic"
                or narrative_source == "mock"
            )
            configured = entry.get("narrator_configured_model")
            configured_raw = configured if isinstance(configured, str) and configured else None
            returned_raw = entry.get("narrator_returned_model")
            returned = (
                returned_raw
                if isinstance(returned_raw, str)
                and returned_raw
                and model_source == "returned"
                and not mock_flag
                else None
            )
            if instance_id is not None:
                acc.observe(instance_id, configured_model=configured_raw, returned_model=returned)

            if narrative_source == "llm":
                if instance_id is not None:
                    acc.add(instance_id, "mock" if mock_flag else "succeeded")
            elif narrative_source == "cache":
                if instance_id is not None:
                    acc.add(instance_id, "mock" if mock_flag else "cache")
            elif narrative_source == "mock":
                if instance_id is not None:
                    acc.add(instance_id, "mock")
            elif narrative_source in ("fallback", "conservative"):
                # 模板 / 规则回退没有模型身份，只体现在 sources 计数。
                continue
            elif narrative_source == "unknown" or narrative_source is None:
                if instance_id is not None:
                    acc.add(instance_id, "unknown")
            else:
                if instance_id is not None:
                    acc.add(instance_id, "unknown")
    # 若 entries 完全缺失 / 全是非对象，成功计数已由 settlement 事件兜底完成；
    # 不根据 narrative_error 或自由文案反推来源。

    raw_failed_attempts = sum(
        1 for event in events
        if event.get("event") == "attempt" and event.get("outcome") == "failed"
    )
    coverage: dict[str, Any] = {
        "entries_total": min(len(entries), MAX_COUNT),
        "sources": source_counts,
        "failed_role_attempts": min(raw_failed_attempts, MAX_COUNT),
    }
    evidence = bool(
        events
        or (isinstance(raw_events, (list, tuple)) and len(raw_events) > 0)
        or (isinstance(raw_actual, (list, tuple)) and len(raw_actual) > 0)
        or len(entries) > 0
    )
    if evidence:
        executed: bool | None = True
    elif record.get("available") is True:
        executed = False
    else:
        # available:false 表示分析报告未产出：不把“没有叙述”冒充执行失败。
        executed = None
    return coverage, acc.render(display_names), executed


# ---------------------------------------------------------------------------
# 对外服务入口
# ---------------------------------------------------------------------------
def _build_overview(
    manifest: Mapping[str, Any],
    audit: Mapping[str, Any],
    multi_doc: Mapping[str, Any],
    consensus_doc: Mapping[str, Any],
) -> dict[str, Any]:
    display_names = _extract_display_names(manifest, audit)
    requirement_ids = _extract_requirement_ids(audit)
    roles = audit.get("roles") if isinstance(audit.get("roles"), Mapping) else {}
    _, judge_coverage, judge_models, judge_executed = _judge_projection(
        multi_doc, audit, roles, display_names, requirement_ids
    )
    reviewer_coverage, reviewer_models, reviewer_executed = _reviewer_projection(consensus_doc, roles, display_names)
    rereview_coverage, rereview_models, rereview_executed = _re_review_projection(multi_doc, roles, display_names)
    narrator_coverage, narrator_models, narrator_executed = _narrator_projection(roles, display_names)
    return {
        "roles": [
            {"role": "judge", "executed": judge_executed, "models": judge_models, "coverage": judge_coverage},
            {"role": "reviewer", "executed": reviewer_executed, "models": reviewer_models, "coverage": reviewer_coverage},
            {"role": "re_review", "executed": rereview_executed, "models": rereview_models, "coverage": rereview_coverage},
            {"role": "narrator", "executed": narrator_executed, "models": narrator_models, "coverage": narrator_coverage},
        ]
    }


def _unavailable_envelope(reason_code: str) -> dict[str, Any]:
    return {
        "schema_version": ADMIN_DIAGNOSTICS_SCHEMA_VERSION,
        "available": False,
        "reason_code": reason_code,
        "overview": None,
    }


def load_admin_diagnostics(job_id: str) -> dict[str, Any]:
    """管理员任务诊断总览读模型（纯读取，每次重新核实磁盘正式事实）。"""
    reason, manifest, audit, multi_doc, consensus_doc = _load_admin_state(job_id)
    if reason is not None:
        return _unavailable_envelope(reason)
    # _load_admin_state 仅在 reason is None 时返回三个合法文档。
    assert audit is not None and multi_doc is not None and consensus_doc is not None
    return {
        "schema_version": ADMIN_DIAGNOSTICS_SCHEMA_VERSION,
        "available": True,
        "reason_code": None,
        "overview": _build_overview(manifest, audit, multi_doc, consensus_doc),
    }


def _parse_page_bound(raw: Any, *, default: int, minimum: int, maximum: int | None) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise AdminDiagnosticsQueryError("invalid pagination")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        stripped = raw.strip()
        if not _PAGE_DIGITS_RE.fullmatch(stripped):
            raise AdminDiagnosticsQueryError("invalid pagination")
        value = int(stripped)
    else:
        raise AdminDiagnosticsQueryError("invalid pagination")
    if value < minimum or (maximum is not None and value > maximum):
        raise AdminDiagnosticsQueryError("invalid pagination")
    return value


def parse_requirements_query(
    *,
    page: int | str | None = None,
    page_size: int | str | None = None,
    model_id: str | None = None,
    cause_code: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """校验并规范化逐需求分页 / 过滤参数；不合法抛 AdminDiagnosticsQueryError。

    默认 page=1、page_size=50，page>=1（最多 18 位十进制数字），1<=page_size<=100。
    过滤值只接受长度有界的字符串；原因必须是封闭枚举。服务层不接收 / 回显
    客户端原始错误内容。
    """
    parsed_page = _parse_page_bound(page, default=DEFAULT_PAGE, minimum=1, maximum=None)
    parsed_page_size = _parse_page_bound(
        page_size, default=DEFAULT_PAGE_SIZE, minimum=1, maximum=MAX_PAGE_SIZE
    )

    parsed_model: str | None = None
    if model_id is not None:
        if not isinstance(model_id, str) or len(model_id) > MAX_MODEL_LABEL_LENGTH:
            raise AdminDiagnosticsQueryError("invalid model filter")
        if _sanitize_visible(model_id, max_len=MAX_MODEL_LABEL_LENGTH):
            # 非空但敏感/不可展示的过滤值必须明确 422，不能静默放宽成全量。
            cleaned_model = _clean_identifier(model_id)
            if cleaned_model is None:
                raise AdminDiagnosticsQueryError("invalid model filter")
            parsed_model = cleaned_model

    parsed_cause: str | None = None
    if cause_code is not None:
        if not isinstance(cause_code, str) or len(cause_code) > MAX_CAUSE_FILTER_LENGTH:
            raise AdminDiagnosticsQueryError("invalid cause filter")
        cleaned = _sanitize_visible(cause_code, max_len=MAX_CAUSE_FILTER_LENGTH)
        if cleaned:
            if cleaned not in CAUSE_CODES:
                raise AdminDiagnosticsQueryError("invalid cause filter")
            parsed_cause = cleaned

    parsed_query: str | None = None
    if query is not None:
        if not isinstance(query, str) or len(query) > MAX_QUERY_LENGTH:
            raise AdminDiagnosticsQueryError("invalid query filter")
        cleaned = _sanitize_visible(query, max_len=MAX_QUERY_LENGTH)
        parsed_query = cleaned or None

    return {
        "page": parsed_page,
        "page_size": parsed_page_size,
        "model_id": parsed_model,
        "cause_code": parsed_cause,
        "query": parsed_query,
    }


def _row_matches(row: Mapping[str, Any], *, model_id: str | None, cause_code: str | None, query: str | None) -> bool:
    adopted = row["adopted"]
    others = row["others"]
    if model_id is not None:
        if not any(item["instance_id"] == model_id for item in adopted):
            if not any(item["instance_id"] == model_id for item in others):
                return False
    if cause_code is not None:
        if cause_code == "adopted":
            if not adopted:
                return False
        elif not any(item["cause_code"] == cause_code for item in others):
            return False
    if query is not None:
        needle = query.casefold()
        if needle not in row["case_id"].casefold() and needle not in row["requirement_id"].casefold():
            return False
    return True


def query_judge_requirements(
    job_id: str,
    *,
    page: int | str = DEFAULT_PAGE,
    page_size: int | str = DEFAULT_PAGE_SIZE,
    model_id: str | None = None,
    cause_code: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """管理员逐需求页读模型：先权限（路由）→ 参数校验 → 服务端过滤 → 稳定分页。

    不可用（未完成 / 未记录）仍是合法 200 页：available=false、固定 reason_code、
    items=[]、total=0，保留规范化后的分页 / 过滤回显。可用时每行仅含规范白名单
    字段；顺序始终是 multi_judge_results.json 的原始需求顺序。
    """
    parsed = parse_requirements_query(
        page=page,
        page_size=page_size,
        model_id=model_id,
        cause_code=cause_code,
        query=query,
    )
    filters: dict[str, Any] = {}
    if parsed["model_id"] is not None:
        filters["model_id"] = parsed["model_id"]
    if parsed["cause_code"] is not None:
        filters["cause_code"] = parsed["cause_code"]
    if parsed["query"] is not None:
        filters["query"] = parsed["query"]

    reason, manifest, audit, multi_doc, consensus_doc = _load_admin_state(job_id)
    if reason is not None:
        return {
            "schema_version": ADMIN_DIAGNOSTICS_SCHEMA_VERSION,
            "available": False,
            "reason_code": reason,
            "items": [],
            "total": 0,
            "page": parsed["page"],
            "page_size": parsed["page_size"],
            "filters": filters,
        }
    assert audit is not None and multi_doc is not None
    roles = audit.get("roles") if isinstance(audit.get("roles"), Mapping) else {}
    display_names = _extract_display_names(manifest, audit)
    requirement_ids = _extract_requirement_ids(audit)
    internal_rows, _coverage, _models, _executed = _judge_projection(
        multi_doc, audit, roles, display_names, requirement_ids
    )
    matched = [
        row["public"]
        for row in internal_rows
        if _row_matches(
            row["public"],
            model_id=parsed["model_id"],
            cause_code=parsed["cause_code"],
            query=parsed["query"],
        )
    ]
    start = (parsed["page"] - 1) * parsed["page_size"]
    if start >= len(matched):
        page_items: list[dict[str, Any]] = []
    else:
        page_items = matched[start:start + parsed["page_size"]]
    return {
        "schema_version": ADMIN_DIAGNOSTICS_SCHEMA_VERSION,
        "available": True,
        "reason_code": None,
        "items": page_items,
        "total": len(matched),
        "page": parsed["page"],
        "page_size": parsed["page_size"],
        "filters": filters,
    }

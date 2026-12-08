# -*- coding: utf-8 -*-
"""内部串行总线需求识别（全控制器共享前置过滤）。

与 ``internal_channel``（AMS 的跨通道内部数据规则）不同，本模块识别的是
SCI / UART / RS-422 / RS-232 / RS-485 / 串口等**内部串行总线**。这些总线
不在 EoICD Pub/Sub 表中，按 Label 号或信号关键词命中的 Block 只是巧合，
应在 Block 评分之前分流。

规则（所有 profile 默认开启；可用 ``matcher.enable_internal_bus_detection
= false`` 关闭）：

1. HLR 正文命中内置模式即判为内部接口。大小写不敏感；SCI 支持
   ``SCIA/SCIB/SCIC/SCID``、``SCI1/SCI2``、``SCI-A/SCI_A/SCI A`` 等
   通道/编号写法，但不会把 ``SCIENTIFIC`` / ``SCISSOR`` 这类英文单词
   误判为 SCI。
2. 排除保护：正文出现显式 A429 Label 引用（``Label 123`` /
   ``标签270`` / ``L240`` / ``L325_1``）时不判内部接口 —— 这类需求
   可能同时引用 EoICD 信号，应继续进入匹配。
3. ``internal_bus_terms`` 可追加 profile 专属的字面词（仍大小写不敏感）。

命中后由 ``reverse_matcher.match_reverse`` 输出 ``match_type=无匹配``
与 ``match_evidence.internal_bus=true``，不生成 ``ReverseCase``、不调用
裁判。
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.v4.profiles.base import MatcherEnhancementConfig


# 内置模式按“前缀/后缀边界”设计，避免把普通英文单词误判为内部总线。
_BUILTIN_INTERNAL_BUS_PATTERNS = (
    # RS-422 / RS422 / RS 422 / rs_422 / RS–422，允许后面跟通道字母或编号
    r"(?<![A-Za-z])RS\s*[-–—−_]?\s*422",
    r"(?<![A-Za-z])RS\s*[-–—−_]?\s*232",
    r"(?<![A-Za-z])RS\s*[-–—−_]?\s*485",
    # 中文写法：422总线 / 422A总线 / 422接口 / 232通道 / 485串口
    r"(?<![0-9])(?:422|232|485)[A-Z]?\s*(?:总线|接口|通道|串口)",
    # 省略 RS 前缀的口语写法：通过422发送 / 使用485接口（不匹配 Label 422 /
    # 422号设备 / 422路 这类编号）
    r"(?:通过|经由|使用|采用|经|走)\s*(?:422|232|485)(?![0-9])(?!号|路|次)",
    # SCI / SCIA / SCIB / SCIC / SCID / SCI1 / SCI123 / SCI-A / SCI_A / SCI A
    # / SCI123A。后缀最多两个字母 + 两个数字（数字后允许一个通道字母），
    # 且后面不能再跟字母/数字，避免 SCIENTIFIC / SCISSOR 误命中；ASCII
    # 因前置字母被 lookbehind 排除。
    r"(?<![A-Za-z])SCI(?:[\s_\-–—−]?[A-Z]{1,2}[0-9]{0,2}|[0-9]{1,3}[A-Z]?)?(?![A-Za-z0-9])",
    # UART / USART（串口的通用英文名），允许 UART0 / UART1 这类编号
    r"(?<![A-Za-z])U(?:S)?ART[0-9]?(?![A-Za-z])",
    # 中文串行总线写法
    r"串口",
    r"串行(?:口|总线|通信|通讯|接口|数据)",
    r"内部总线",
    r"内部串行",
)

_INTERNAL_BUS_RE = re.compile(
    "|".join(_BUILTIN_INTERNAL_BUS_PATTERNS), re.IGNORECASE
)

# 显式 A429 Label 引用：命中则不判内部接口（保护“429 接收 + 422 转发”
# 这类混合需求）。L 后至少两位数字，避免把“左1号”之类的 L1 误当 Label。
_LABEL_VETO_RE = re.compile(
    r"(?:Label|Lable|标签)\s*[A-Z]?\s*\d{1,3}(?!\d)"
    r"|(?<![A-Za-z])L\d{2,3}(?!\d)",
    re.IGNORECASE,
)

# 否定语境：“不通过 RS422”“非内部总线”“禁止使用 SCI”不是在描述内部
# 传输，不应据此过滤。只检查命中词前面的短窗口，避免跨句误伤。
_NEGATION_PREFIX_RE = re.compile(
    r"(?:不|(?<!除)非|未|没有|无需|无须|禁止|不得|不应|不要)\s*"
    r"(?:通过|使用|采用|经|由|走|依赖|连接|是)?\s*$"
)


@lru_cache(maxsize=32)
def _extra_terms_re(terms: tuple[str, ...]) -> re.Pattern[str]:
    """Compile profile-supplied literal terms (case-insensitive)."""
    return re.compile("|".join(re.escape(t) for t in terms), re.IGNORECASE)


def _has_non_negated_match(regex: re.Pattern[str], text: str) -> bool:
    """Return True when ``regex`` matches outside a negated context."""
    for match in regex.finditer(text):
        prefix = text[max(0, match.start() - 12):match.start()]
        if not _NEGATION_PREFIX_RE.search(prefix):
            return True
    return False


def is_internal_bus_requirement(
    text: str,
    config: "MatcherEnhancementConfig | None" = None,
) -> bool:
    """Return True when ``text`` is an internal serial-bus requirement.

    ``config=None`` uses the built-in defaults. A profile may disable the
    whole rule (``enable_internal_bus_detection=False``) or append literal
    terms via ``internal_bus_terms``.
    """
    if config is not None and not getattr(
        config, "enable_internal_bus_detection", True
    ):
        return False
    if not text:
        return False
    if _LABEL_VETO_RE.search(text):
        return False
    if _has_non_negated_match(_INTERNAL_BUS_RE, text):
        return True
    terms = tuple(getattr(config, "internal_bus_terms", ()) or ())
    if terms:
        return _has_non_negated_match(_extra_terms_re(terms), text)
    return False


def is_internal_match_evidence(evidence: dict | None) -> bool:
    """Return True for either internal-interface evidence key.

    ``internal_channel`` = AMS 跨通道内部数据；``internal_bus`` = 全控制器
    共享的内部串行总线。统计、追溯回退排除等判断必须同时覆盖两者。
    """
    if not evidence:
        return False
    return bool(evidence.get("internal_channel") or evidence.get("internal_bus"))

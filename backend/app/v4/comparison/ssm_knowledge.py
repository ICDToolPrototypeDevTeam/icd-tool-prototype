# -*- coding: utf-8 -*-
"""ARINC 429 SSM 先验知识的 case 级条件注入。

弱模型常见错误：把 BNR 的 SSM 编码 11（NO 正常操作）当成故障，或把
离散量的 11（FW 故障警告）当成正常。本模块只在 case 确实涉及 SSM 时，
把 ``prompts/a429_ssm.md`` 的通用位定义追加到初判/复查 user prompt；
不涉及的 case prompt 逐字节不变（缓存不受影响）。

触发条件（满足任一）：
1. HLR 正文出现 ``SSM`` / ``状态矩阵`` / ``符号位``；
2. HLR 正文出现物理第 29/30/31 位，且同时具备 A429 语境（正文含
   ``429`` / ``ARINC`` / Label，或存在匹配 Block）。

注意：不能仅凭“匹配 Block 带 SSM 协议锚点”触发 —— 每个 A429 word 的
``word_protocol_fields`` 都带 SSM 位布局，按 Block 暴露触发会让几乎所有
A429 case 都注入本段知识。触发必须以 HLR 正文的 SSM/位声明为准。
"""
from __future__ import annotations

import re

from app.v4.prompts import load_prompt

_SSM_EXPLICIT_RE = re.compile(r"SSM|状态矩阵|符号位", re.IGNORECASE)
_SSM_BIT_RE = re.compile(
    # 中文“第30位”“第30和31位”“第29~31位”；不把“第30字节”当成位声明
    r"第\s*(?:29|30|31)\s*位"
    r"|第\s*(?:29|30|31)\s*[和、与到至~～\-—]\s*第?\s*(?:29|30|31)\s*位"
    r"|[Bb]it\s*(?:29|30|31)(?![0-9])"
)
_A429_CONTEXT_RE = re.compile(
    r"429|ARINC|Label|Lable|标签", re.IGNORECASE
)

_ssm_knowledge: str | None = None


def _knowledge_text() -> str:
    global _ssm_knowledge
    if _ssm_knowledge is None:
        _ssm_knowledge = load_prompt("a429_ssm").strip()
    return _ssm_knowledge


def case_involves_ssm(
    hlr_content: str,
    matched_profiles: list[dict] | None = None,
) -> bool:
    """Return True when the case should receive the SSM prior knowledge."""
    text = hlr_content or ""
    if _SSM_EXPLICIT_RE.search(text):
        return True
    if _SSM_BIT_RE.search(text) and (
        _A429_CONTEXT_RE.search(text) or bool(matched_profiles)
    ):
        return True
    return False


def append_ssm_knowledge(
    parts: list[str],
    hlr_content: str,
    matched_profiles: list[dict] | None = None,
) -> bool:
    """Append the SSM knowledge section when the case involves SSM.

    Returns True when appended. A pure no-op otherwise, keeping prompts of
    non-SSM cases byte-identical.
    """
    if not case_involves_ssm(hlr_content, matched_profiles):
        return False
    parts.append("")
    parts.append(_knowledge_text())
    return True

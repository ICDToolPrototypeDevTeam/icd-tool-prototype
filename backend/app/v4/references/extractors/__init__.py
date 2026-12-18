# -*- coding: utf-8 -*-
"""Extractor package: shared document content indexing."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ExtractedDocument:
    blocks: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

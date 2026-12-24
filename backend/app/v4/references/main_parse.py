# -*- coding: utf-8 -*-
"""Single-parse orchestration for the main HLR document."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import docx
import openpyxl

from app.v4.parsers import create_hlr_parser
from app.v4.profiles import apply_hlr_preprocess_hook
from app.v4.profiles.base import ControllerProfile

from .extractors.excel import ExcelExtractor
from .extractors.formula_probe import probe_uncached_formulas
from .extractors.word import WordExtractor
from .models import DocumentInfo
from .options import ReferenceOptions

_VERSION_RE = re.compile(r"(?<![A-Za-z0-9])[Vv](\d+(?:\.\d+)*)")


@dataclass
class MainParseResult:
    hlr_out: Any
    document_info: DocumentInfo
    blocks: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    pre_hook_contents: list[str] = field(default_factory=list)
    locations: list[dict] = field(default_factory=list)


def infer_version(name: str, metadata: dict | None = None) -> str:
    m = _VERSION_RE.search(name or "")
    if m:
        return m.group(1)
    if metadata:
        for key in ("version", "doc_version"):
            value = metadata.get(key)
            if value:
                return str(value).strip()
    return ""


def parse_main_document(
    hlr_path: Path,
    profile: ControllerProfile,
    options: ReferenceOptions,
    check_cancel: Callable[[], None],
    *,
    extract_blocks: bool = True,
) -> MainParseResult:
    """Open the main HLR file exactly once, parse and extract content blocks.

    Main-document parse errors propagate (existing failure semantics).
    """
    check_cancel()
    path = Path(hlr_path)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        result = _parse_word_main(path, profile, options, check_cancel, extract_blocks)
    elif suffix == ".xlsx":
        result = _parse_excel_main(path, profile, options, check_cancel, extract_blocks)
    else:
        raise ValueError(f"Unsupported HLR file format: {suffix} (file: {path.name})")
    check_cancel()
    return result


def _parse_word_main(
    path: Path,
    profile: ControllerProfile,
    options: ReferenceOptions,
    check_cancel: Callable[[], None],
    extract_blocks: bool,
) -> MainParseResult:
    doc = docx.Document(str(path))
    parser = create_hlr_parser(path, profile=profile)
    hlr_out = parser.parse_document(doc)
    locations = list(getattr(parser, "requirement_locations", []))
    pre_hook = [r.content for r in hlr_out.requirements]
    saved_source = hlr_out.source_file
    hlr_out.source_file = str(path)
    apply_hlr_preprocess_hook(profile, hlr_out, document=doc)
    hlr_out.source_file = saved_source
    check_cancel()

    blocks: list[dict] = []
    metadata: dict[str, Any] = {}
    if extract_blocks:
        extracted = WordExtractor(doc, "main").extract()
        blocks = extracted.blocks
        metadata = extracted.metadata
    info = DocumentInfo(
        doc_id="main",
        role="main",
        name=path.name,
        format="docx",
        version=infer_version(path.name, metadata),
        summary=str(metadata.get("summary", "")),
        status="ok",
        model_allowed=True,
        report_allowed=True,
    )
    return MainParseResult(
        hlr_out=hlr_out,
        document_info=info,
        blocks=blocks,
        warnings=[],
        pre_hook_contents=pre_hook,
        locations=locations,
    )


def _parse_excel_main(
    path: Path,
    profile: ControllerProfile,
    options: ReferenceOptions,
    check_cancel: Callable[[], None],
    extract_blocks: bool,
) -> MainParseResult:
    wb = openpyxl.load_workbook(str(path), data_only=True)
    try:
        parser = create_hlr_parser(path, profile=profile)
        hlr_out = parser.parse_workbook(wb)
        locations = list(getattr(parser, "requirement_locations", []))
        pre_hook = [r.content for r in hlr_out.requirements]
        saved_source = hlr_out.source_file
        hlr_out.source_file = str(path)
        apply_hlr_preprocess_hook(profile, hlr_out)
        hlr_out.source_file = saved_source
        check_cancel()

        blocks: list[dict] = []
        metadata: dict[str, Any] = {}
        if extract_blocks:
            unknown = probe_uncached_formulas(path)
            extracted = ExcelExtractor(wb, "main", unknown).extract()
            blocks = extracted.blocks
            metadata = extracted.metadata
    finally:
        wb.close()

    info = DocumentInfo(
        doc_id="main",
        role="main",
        name=path.name,
        format="xlsx",
        version=infer_version(path.name, metadata),
        summary=str(metadata.get("summary", "")),
        status="ok",
        model_allowed=True,
        report_allowed=True,
        sheets=list(metadata.get("sheets", [])),
    )
    return MainParseResult(
        hlr_out=hlr_out,
        document_info=info,
        blocks=blocks,
        warnings=[],
        pre_hook_contents=pre_hook,
        locations=locations,
    )

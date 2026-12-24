# -*- coding: utf-8 -*-
"""Attachment parsing with per-file isolation and permission metadata."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import docx
import openpyxl

from .extractors.excel import ExcelExtractor
from .extractors.formula_probe import probe_uncached_formulas
from .extractors.word import WordExtractor
from .main_parse import infer_version
from .models import DocumentInfo
from .options import ReferenceOptions


@dataclass
class AttachmentParseResult:
    documents: list[DocumentInfo] = field(default_factory=list)
    blocks: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)


def parse_attachments(
    attachments: list[dict],
    options: ReferenceOptions,
    check_cancel: Callable[[], None],
) -> AttachmentParseResult:
    result = AttachmentParseResult()
    seen_ids: set[str] = set()
    for item in attachments or []:
        check_cancel()
        if not isinstance(item, dict):
            result.warnings.append({"code": "invalid_attachment_entry"})
            continue
        doc_id = str(item.get("doc_id") or "")
        if not doc_id:
            result.warnings.append({"code": "missing_doc_id"})
            continue
        if doc_id == "main" or doc_id in seen_ids:
            result.warnings.append(
                {"code": "duplicate_doc_id", "doc_id": doc_id}
            )
            continue
        seen_ids.add(doc_id)
        name = str(item.get("name") or Path(str(item.get("path", ""))).name)
        raw_path = item.get("path")
        path = Path(raw_path) if raw_path else None
        model_allowed = bool(item.get("model_allowed", False))
        report_allowed = bool(item.get("report_allowed", False))
        sha256 = str(item.get("sha256") or "")
        suffix = (path.suffix if path is not None else Path(name).suffix).lower()

        if suffix not in (".docx", ".xlsx"):
            info = DocumentInfo(
                doc_id=doc_id,
                role="attachment",
                name=name,
                format=suffix.lstrip("."),
                status="unsupported",
                model_allowed=model_allowed,
                report_allowed=report_allowed,
                sha256=sha256,
                reason_code="unsupported_format",
            )
            result.documents.append(info)
            result.warnings.append(
                {"code": "unsupported_format", "doc_id": doc_id}
            )
            continue

        if path is None or not path.exists():
            info = DocumentInfo(
                doc_id=doc_id,
                role="attachment",
                name=name,
                format=suffix.lstrip("."),
                status="unreadable",
                model_allowed=model_allowed,
                report_allowed=report_allowed,
                sha256=sha256,
                reason_code="file_missing",
            )
            result.documents.append(info)
            result.warnings.append({"code": "file_missing", "doc_id": doc_id})
            continue

        blocks: list[dict] = []
        metadata: dict[str, Any] = {}
        try:
            if suffix == ".docx":
                doc = docx.Document(str(path))
                extracted = WordExtractor(doc, doc_id).extract()
                blocks = extracted.blocks
                metadata = extracted.metadata
            else:
                wb = openpyxl.load_workbook(str(path), data_only=True)
                try:
                    unknown = probe_uncached_formulas(path)
                    extracted = ExcelExtractor(wb, doc_id, unknown).extract()
                    blocks = extracted.blocks
                    metadata = extracted.metadata
                finally:
                    wb.close()
        except Exception:  # noqa: BLE001 — attachment failures are isolated
            info = DocumentInfo(
                doc_id=doc_id,
                role="attachment",
                name=name,
                format=suffix.lstrip("."),
                status="unreadable",
                model_allowed=model_allowed,
                report_allowed=report_allowed,
                sha256=sha256,
                reason_code="parse_failed",
            )
            result.documents.append(info)
            result.warnings.append({"code": "parse_failed", "doc_id": doc_id})
            check_cancel()
            continue

        info = DocumentInfo(
            doc_id=doc_id,
            role="attachment",
            name=name,
            format=suffix.lstrip("."),
            version=infer_version(name, metadata),
            summary=str(metadata.get("summary", "")),
            status="ok",
            model_allowed=model_allowed,
            report_allowed=report_allowed,
            sha256=sha256,
            sheets=list(metadata.get("sheets", [])),
        )
        result.documents.append(info)
        result.blocks.extend(blocks)
        check_cancel()
    return result

# -*- coding: utf-8 -*-
"""Detect formula cells without cached values directly from xlsx XML.

``openpyxl.load_workbook(data_only=True)`` returns ``None`` for a formula cell
with no cached ``<v>``, indistinguishable from a blank cell.  We must not load
the workbook a second time, so this module reads the already-normalized xlsx
zip XML once and returns ``{sheet_name: {A1, ...}}`` for cells that contain a
``<f>`` but no non-empty ``<v>``.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _sheet_map(zf: zipfile.ZipFile) -> dict[str, str]:
    try:
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ET.ParseError):
        return {}

    rel_targets: dict[str, str] = {}
    for rel in rels_xml.iter():
        if _local(rel.tag) != "Relationship":
            continue
        rid = rel.get("Id")
        target = rel.get("Target") or ""
        if not rid or not target:
            continue
        target = target.lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target.lstrip("./")
        rel_targets[rid] = target

    mapping: dict[str, str] = {}
    for sheet in wb_xml.iter():
        if _local(sheet.tag) != "sheet":
            continue
        name = sheet.get("name") or ""
        rid = sheet.get(f"{{{_REL_NS}}}id") or sheet.get("id")
        if name and rid and rid in rel_targets:
            mapping[name] = rel_targets[rid]
    return mapping


def probe_uncached_formulas(xlsx_path: Path) -> dict[str, set[str]]:
    """Return uncached formula cell coordinates per sheet name.

    Never calls ``openpyxl.load_workbook``.  Unreadable archives yield ``{}``
    (attachment access errors are handled by the caller).
    """
    result: dict[str, set[str]] = {}
    try:
        with zipfile.ZipFile(str(xlsx_path)) as zf:
            sheet_files = _sheet_map(zf)
            for sheet_name, member in sheet_files.items():
                try:
                    data = zf.read(member)
                except KeyError:
                    continue
                cells: set[str] = set()
                try:
                    root = ET.fromstring(data)
                except ET.ParseError:
                    continue
                for elem in root.iter():
                    if _local(elem.tag) != "c":
                        continue
                    coord = elem.get("r")
                    if not coord:
                        continue
                    has_formula = False
                    cached_value = None
                    for child in list(elem):
                        tag = _local(child.tag)
                        if tag == "f":
                            has_formula = True
                        elif tag == "v":
                            cached_value = child.text
                    if has_formula and (cached_value is None or cached_value == ""):
                        cells.add(coord)
                if cells:
                    result[sheet_name] = cells
    except (OSError, zipfile.BadZipFile):
        return {}
    return result

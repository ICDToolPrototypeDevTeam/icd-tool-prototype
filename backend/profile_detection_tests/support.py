# -*- coding: utf-8 -*-
"""Synthetic HLR fixtures for profile-detection tests."""
from __future__ import annotations

from pathlib import Path

from docx import Document
from openpyxl import Workbook


def write_docx(path: Path, *, title: str, tables: list[list[list[str]]]) -> Path:
    doc = Document()
    doc.add_paragraph(title)
    for rows in tables:
        cols = max((len(row) for row in rows), default=1)
        table = doc.add_table(rows=len(rows), cols=cols)
        for r_idx, row in enumerate(rows):
            for c_idx, value in enumerate(row):
                table.cell(r_idx, c_idx).text = str(value)
    doc.save(path)
    return path


def write_xlsx(path: Path, *, sheets: dict[str, list[list[object]]]) -> Path:
    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        if first:
            ws = wb.active
            ws.title = name
            first = False
        else:
            ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    wb.save(path)
    return path


def ams_table(sentinel: str = "需求正文示例") -> list[list[str]]:
    return [
        ["需求ID", "FSF21-001"],
        ["需求中文", sentinel],
        ["需求正文", sentinel],
        ["对象类型", "信号"],
        ["是否衍生", "否"],
        ["基本原理", "基本原理示例"],
        ["安全相关", "否"],
        ["验证方法", "测试"],
        ["实现方法", "软件"],
    ]


def fgmc_table(sentinel: str = "需求正文示例") -> list[list[str]]:
    return [
        ["ID", "1781"],
        ["需求编号", "FGMC_OFP_CSCI_HLR_005906"],
        ["需求描述", sentinel],
        ["对象类型", "信号"],
        ["是否衍生", "否"],
        ["基本原理", "基本原理示例"],
        ["安全相关", "否"],
        ["验证方法", "测试"],
        ["实现方法", "软件"],
        ["来源", "HLR"],
    ]


def hscu_table(sentinel: str = "需求正文示例") -> list[list[str]]:
    return [
        ["需求ID", "FSF29-001"],
        ["需求正文", sentinel],
        ["需求中文", sentinel],
        ["对象类型", "信号"],
        ["是否衍生", "否"],
        ["基本原理", "基本原理示例"],
        ["安全相关", "否"],
        ["验证方法", "测试"],
        ["实现方法", "软件"],
    ]


def ambiguous_table() -> list[list[str]]:
    return [
        ["需求ID", "REQ-001"],
        ["需求正文", "未带控制器前缀的需求正文"],
        ["需求中文", "未带控制器前缀的需求正文"],
        ["对象类型", "信号"],
        ["是否衍生", "否"],
        ["基本原理", "基本原理示例"],
        ["安全相关", "否"],
        ["验证方法", "测试"],
        ["实现方法", "软件"],
    ]


def rpdu_rows() -> list[list[object]]:
    return [
        ["RPDU 需求清单", "", "", "", "", "", ""],
        ["需求编号", "模块名称", "需求内容", "备注1", "备注2", "备注3", "备注4"],
        ["FSF24-001", "配电模块", "需求正文示例", "", "", "", ""],
        ["FSF24-002", "配电模块", "第二条需求", "", "", "", ""],
        ["FSF24-003", "配电模块", "第三条需求", "", "", "", ""],
        ["FSF24-004", "配电模块", "第四条需求", "", "", "", ""],
    ]

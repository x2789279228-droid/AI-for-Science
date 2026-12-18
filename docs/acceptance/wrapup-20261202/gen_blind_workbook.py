# -*- coding: utf-8 -*-
"""盲审 120 句工作表（xlsx 版，带五档下拉）：blind_intent120.csv → 盲审120表.xlsx。
用法：python gen_blind_workbook.py"""
import csv, os, sys
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
OUTDIR = os.path.join(BASE, "docs", "acceptance", "wrapup-20261202")
src = list(csv.DictReader(open(os.path.join(OUTDIR, "blind_intent120.csv"), encoding="utf-8-sig")))

wb = Workbook()
ws = wb.active
ws.title = "盲审120"
hdr = ["id", "paper_id", "section", "sentence（引用语句）", "human_intent", "notes"]
ws.append(hdr)
for c in ws[1]:
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = PatternFill("solid", fgColor="4472C4")
    c.alignment = Alignment(vertical="center", wrap_text=True)
dv = DataValidation(type="list",
                    formula1='"uses,compares,critiques,background,perfunctory"', allow_blank=True)
ws.add_data_validation(dv)
for i, r in enumerate(src, start=2):
    ws.append([r["id"], r["paper_id"], r["section"], r["sentence"], "", ""])
    dv.add(ws.cell(row=i, column=5))
    ws.cell(row=i, column=5).fill = PatternFill("solid", fgColor="FFF2CC")
    ws.cell(row=i, column=4).alignment = Alignment(wrap_text=True, vertical="top")
    ws.cell(row=i, column=3).alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[i].height = 60
for col, w in (("A", 8), ("B", 16), ("C", 22), ("D", 72), ("E", 16), ("F", 22)):
    ws.column_dimensions[col].width = w
ws.freeze_panes = "A2"

doc = wb.create_sheet("填写说明")
for ln in ["盲审 120 句 —— 每句判一档（E 列下拉），只看 D 列语句与 C 列章节上下文：",
           "  uses（沿用）：采用了该工作的方法/模型/数据/代码",
           "  compares（对比）：与该工作做实验对比或方法对照",
           "  critiques（质疑）：指出该工作的局限/不足并在此基础上改进",
           "  background（背景）：仅作领域背景/相关工作铺垫提及",
           "  perfunctory（凑数）：仅罗列式提及，与句子论点无实质关联",
           "盲审纪律：判完 120 句之前不要打开 citation_intent_gold.json（里面有模型预标会锚定）。",
           "拿不准的句子在 F 列 notes 记一句，可留空不判。",
           "填完保存交回 agent：并回 gold 文件、算 macro-F1/κ、同步 SUMMARY。"]:
    doc.append([ln])
doc.column_dimensions["A"].width = 110
doc["A1"].font = Font(bold=True, size=12)

out = os.path.join(OUTDIR, "盲审120表.xlsx")
wb.save(out)
c = load_workbook(out)
s = c.worksheets[0]
assert s.max_row == len(src) + 1
print("OK 盲审120表.xlsx rows:", s.max_row - 1, "dv:", sum(len(d.sqref.ranges) for d in s.data_validations.dataValidation))

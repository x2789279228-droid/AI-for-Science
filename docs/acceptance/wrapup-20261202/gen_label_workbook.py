# -*- coding: utf-8 -*-
"""评测校准标注工作表生成：items.csv（题面）+ labels.csv（空白判词）合成单张 xlsx，
带下拉校验与缺席声明高亮；供人工填写，填完由 agent 拆回 labels.csv（utf-8-sig）。
用法：python gen_label_workbook.py"""
import csv, os, sys
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CALIB = os.path.join(BASE, "docs", "acceptance", "eval-calibration")
OUT = os.path.join(BASE, "docs", "acceptance", "wrapup-20261202", "评测校准标注表.xlsx")

with open(os.path.join(CALIB, "items.csv"), encoding="utf-8-sig") as f:
    items = list(csv.DictReader(f))
with open(os.path.join(CALIB, "labels.csv"), encoding="utf-8-sig") as f:
    labels = {r["id"]: r for r in csv.DictReader(f)}

wb = Workbook()
ws = wb.active
ws.title = "标注"
headers = ["id", "type", "tag", "question", "text", "evidence", "human_label", "notes"]
ws.append(headers)
for c in ws[1]:
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = PatternFill("solid", fgColor="4472C4")
    c.alignment = Alignment(vertical="center")

absence_fill = PatternFill("solid", fgColor="FFF2CC")  # 缺席声明行浅黄
claim_dv = DataValidation(type="list", formula1='"supported,partial,unsupported"', allow_blank=True)
ans_dv = DataValidation(type="list", formula1='"correct,partial,incorrect"', allow_blank=True)
ws.add_data_validation(claim_dv)
ws.add_data_validation(ans_dv)

for i, it in enumerate(items, start=2):
    ws.append([it["id"], it["type"], it["tag"], it["question"], it["text"], it["evidence"],
               (labels.get(it["id"], {}).get("human_label") or ""),
               (labels.get(it["id"], {}).get("notes") or "")])
    if it["type"] == "claim":
        claim_dv.add(ws.cell(row=i, column=7))
        if not (it["evidence"] or "").strip():   # 17 条缺席声明：判"文档没写X"是否属实
            ws.cell(row=i, column=6).fill = absence_fill
    else:
        ans_dv.add(ws.cell(row=i, column=7))
    for col in (4, 5, 6, 8):
        ws.cell(row=i, column=col).alignment = Alignment(wrap_text=True, vertical="top")

for col, w in (("A", 8), ("B", 8), ("C", 11), ("D", 32), ("E", 60), ("F", 60), ("G", 15), ("H", 26)):
    ws.column_dimensions[col].width = w
ws.freeze_panes = "A2"

# ---- 填写说明 ----
doc = wb.create_sheet("填写说明")
lines = [
    "评测校准标注表 —— 填写说明（对应 docs/acceptance/eval-calibration/ 的 labels.csv）",
    "",
    "1. 只填两列：human_label（必填）与 notes（可选，记理由/拿不准的点）。id 与行序勿改。",
    "2. 论断行（type=claim，c 开头）三选一（用 G 列下拉）：",
    "     supported  = text 所述被 evidence 完整支撑",
    "     partial    = 部分支撑 / 证据只够一半",
    "     unsupported= 证据支撑不了（含证据对不上号）",
    "3. 回答行（type=answer，a 开头）三选一：",
    "     correct = 答对且有据；partial = 部分对/有小瑕疵；incorrect = 答错或编造",
    "     分类口径：拒答/abstain 行看「如实拒答、零编造」；compare 行看缺失格如实；",
    "     temporal 行看时间窗；其余看事实与引文。",
    "4. evidence 为浅黄底的论断行（17 条）＝「缺席声明」（文本说「文档未明确说明…」）：",
    "     判的是这个「没写」的断言本身是否属实——文档确实没写＝supported；拿不准可跳过留空。",
    "5. 最低 20 条论断即可激活判卷门禁；建议论断 60 条全填（约 30-45 分钟），回答可后补。",
    "6. 填完保存本文件交回 agent：拆回 labels.csv → 跑 eval_kappa.py → 出 κ 报告 → 写 activation.json。",
    "",
    "背景：本表＝给独立判卷器做人工校准。items.csv 部分原本单独放在",
    "docs/acceptance/eval-calibration/items.csv（盲板，不含管线/判卷结论），这里只是合并方便填写，",
    "不引入任何管线结论，盲标性质不变。",
]
for ln in lines:
    doc.append([ln])
doc.column_dimensions["A"].width = 110
doc["A1"].font = Font(bold=True, size=13)

os.makedirs(os.path.dirname(OUT), exist_ok=True)
wb.save(OUT)

# ---- 校验回读 ----
from openpyxl import load_workbook
chk = load_workbook(OUT)
s = chk["标注"]
assert s.max_row == len(items) + 1 == 101, s.max_row
assert [c.value for c in s[1]] == headers
vals = [s.cell(row=i, column=1).value for i in range(2, 102)]
assert vals == [it["id"] for it in items]
dv_count = sum(len(dv.sqref.ranges) for dv in s.data_validations.dataValidation)
print("OK:", OUT)
print("rows:", s.max_row - 1, "| data-validation ranges:", dv_count,
      "| sheets:", chk.sheetnames)

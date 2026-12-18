# -*- coding: utf-8 -*-
"""带图复核表生成：图金标 20 题 + 图描述抽检 20 张，裁图直接嵌入单元格。
用法：python gen_review_workbooks.py"""
import csv, json, os, sys, glob
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.drawing.image import Image as XLImage
from PIL import Image as PILImage

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
OUTDIR = os.path.join(BASE, "docs", "acceptance", "wrapup-20261202")

# ---- docir 索引：(paper_id, figure_id) -> (caption, image_path) ----
idx = {}
titles = {}
for dd in (os.path.join(BASE, "data-real", "docir"), os.path.join(BASE, "data", "docir")):
    for p in glob.glob(os.path.join(dd, "*.json")):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        pid = os.path.basename(p)[:-5]
        titles[pid] = d.get("meta", {}).get("title", pid)
        for f in d.get("figures", []):
            idx.setdefault((pid, f.get("id")), (f.get("caption") or "", f.get("image_path") or ""))

HDR_FILL = PatternFill("solid", fgColor="4472C4")
FILL_FILL = PatternFill("solid", fgColor="FFF2CC")

def style_header(ws, n):
    for c in ws[1][:n]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HDR_FILL
        c.alignment = Alignment(vertical="center", wrap_text=True)

def add_pic(ws, cell, path, max_w=250, max_h=150):
    try:
        im = PILImage.open(path)
        w, h = im.size
        scale = min(max_w / w, max_h / h, 1.0)
        img = XLImage(path)
        img.width, img.height = int(w * scale), int(h * scale)
        ws.add_image(img, cell)
        return True
    except Exception:
        ws[cell] = "（图打不开）"
        return False

# ================= 表 1：图金标复核 =================
gs = json.load(open(os.path.join(BASE, "api", "scripts", "goldset_core.json"), encoding="utf-8"))
qs = [q for q in gs["questions"] if q["category"] in ("figure", "figure_trap")]
wb = Workbook()
ws = wb.active
ws.title = "图金标复核"
hdr = ["id", "问题", "图（嵌入）", "图注原文（docir）", "金标quote（题库）",
       "核对结果", "reviewed_by", "reviewed_at", "备注"]
ws.append(hdr)
style_header(ws, len(hdr))
dv = DataValidation(type="list", formula1='"一致,不一致,存疑"', allow_blank=True)
ws.add_data_validation(dv)
missing = []
for i, q in enumerate(qs, start=2):
    ev = (q.get("evidence") or [{}])[0] if isinstance(q.get("evidence"), list) else {}
    if not isinstance(ev, dict):
        ev = {}
    pid = ev.get("paper") or (q.get("papers") or [""])[0]
    fid = ev.get("figure_id") or ""
    quote = (ev.get("quote") or "").replace("\n", " ")
    cap, img_path = idx.get((pid, fid), ("", ""))
    ws.append([q["id"], q["question"], "", cap.replace("\n", " "), quote, "", "", "", ""])
    ok = img_path and os.path.exists(img_path)
    if ok:
        add_pic(ws, f"C{i}", img_path)
    else:
        missing.append((q["id"], pid, fid))
    ws.row_dimensions[i].height = 118
    dv.add(ws.cell(row=i, column=6))
    ws.cell(row=i, column=6).fill = FILL_FILL
    ws.cell(row=i, column=7).fill = FILL_FILL
    ws.cell(row=i, column=8).fill = FILL_FILL
    for col in (2, 4, 5):
        ws.cell(row=i, column=col).alignment = Alignment(wrap_text=True, vertical="top")
for col, w in (("A", 16), ("B", 26), ("C", 36), ("D", 42), ("E", 38), ("F", 11), ("G", 13), ("H", 12), ("I", 18)):
    ws.column_dimensions[col].width = w
ws.freeze_panes = "A2"
doc = wb.create_sheet("填写说明")
for ln in ["图金标复核 —— 每行做一件事：",
           "1. 对照 C 列的图与 D 列图注原文，看 E 列「金标quote」是否逐字出现在 D 里（可以只是片段）。",
           "2. 一致 → F 选「一致」，G 填姓名、H 填日期（=签字）。",
           "3. 不一致 / 说不准 → F 选「不一致/存疑」，I 列写哪里不对，G/H 留空不签。",
           "4. 图打不开时：用 id 里的 paper/figure 去论文 PDF 核（papers 列的标题可定位）。"]:
    doc.append([ln])
doc.column_dimensions["A"].width = 100
out1 = os.path.join(OUTDIR, "图金标复核表.xlsx")
wb.save(out1)

# ================= 表 2：图描述抽检 =================
rows = list(csv.DictReader(open(os.path.join(OUTDIR, "probe20_checklist.csv"), encoding="utf-8-sig")))
wb2 = Workbook()
ws2 = wb2.active
ws2.title = "图描述抽检"
hdr2 = ["paper/figure", "图（嵌入）", "desc（模型描述）", "图注前120字",
        "类型对", "实体对", "无编造", "备注"]
ws2.append(hdr2)
style_header(ws2, len(hdr2))
dvs = []
for name in ("类型对", "实体对", "无编造"):
    d = DataValidation(type="list", formula1='"通过,不通过,存疑"', allow_blank=True)
    ws2.add_data_validation(d)
    dvs.append(d)
for i, r in enumerate(rows, start=2):
    ws2.append([f"{r['paper_id']}/{r['figure_id']} (p{r['page']})", "", r["desc"], r["图注前120字"], "", "", "", ""])
    ok = r.get("裁图文件") and os.path.exists(r["裁图文件"])
    if ok:
        add_pic(ws2, f"B{i}", r["裁图文件"])
    ws2.row_dimensions[i].height = 118
    for j, d in enumerate(dvs):
        d.add(ws2.cell(row=i, column=5 + j))
        ws2.cell(row=i, column=5 + j).fill = FILL_FILL
    for col in (3, 4):
        ws2.cell(row=i, column=col).alignment = Alignment(wrap_text=True, vertical="top")
for col, w in (("A", 26), ("B", 36), ("C", 48), ("D", 38), ("E", 10), ("F", 10), ("G", 10), ("H", 18)):
    ws2.column_dimensions[col].width = w
ws2.freeze_panes = "A2"
doc2 = wb2.create_sheet("填写说明")
for ln in ["图描述抽检 —— 每行对照 C 列描述与 B 列的图，填三列 通过/不通过/存疑：",
           "类型对：描述说的图型 == 图面图型；实体对：坐标轴/图例/曲线/实体 == 描述；",
           "无编造：描述里每个数字必须在图注或图面可见（图面有、图注没有的读数算通过）。",
           "不通过的行在「备注」写一句为什么。"]:
    doc2.append([ln])
doc2.column_dimensions["A"].width = 100
out2 = os.path.join(OUTDIR, "图描述抽检表.xlsx")
wb2.save(out2)

# ---- 回读校验 ----
for out, exp in ((out1, len(qs)), (out2, len(rows))):
    c = load_workbook(out)
    s = c.worksheets[0]
    print("OK", os.path.basename(out), "rows:", s.max_row - 1, "images:", len(s._images))
print("图金标缺裁图:", missing if missing else "无")

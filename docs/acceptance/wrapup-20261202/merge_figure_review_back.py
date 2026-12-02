# -*- coding: utf-8 -*-
"""回填图金标复核结果：图金标复核表.xlsx → goldset_core.json 的 reviewed_by/reviewed_at。
用法：python merge_figure_review_back.py"""
import json, os, sys, datetime
from openpyxl import load_workbook

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
XLSX = os.path.join(BASE, "docs", "acceptance", "wrapup-20261202", "图金标复核表.xlsx")
GS = os.path.join(BASE, "api", "scripts", "goldset_core.json")

ws = load_workbook(XLSX)["图金标复核"]
rows = {}
for r in ws.iter_rows(min_row=2, values_only=True):
    if not r[0]:
        continue
    def s(v):
        if isinstance(v, (datetime.datetime, datetime.date)):
            return v.strftime("%Y-%m-%d")
        return (str(v).strip() if v else "")
    rows[r[0]] = {"verdict": s(r[5]), "by": s(r[6]), "at": s(r[7]), "note": s(r[8])}

gs = json.load(open(GS, encoding="utf-8"))
signed, unsign = [], []
for q in gs["questions"]:
    rid = q.get("id")
    if rid not in rows:
        continue
    r = rows[rid]
    if r["verdict"] == "一致" and r["by"]:
        q["reviewed_by"] = r["by"]
        q["reviewed_at"] = r["at"] or None
        signed.append(rid)
    else:
        unsign.append((rid, r["verdict"] or "（空）", r["note"][:60]))

with open(GS, "w", encoding="utf-8", newline="\n") as f:
    json.dump(gs, f, ensure_ascii=False, indent=2)
    f.write("\n")
print("已签:", len(signed), signed)
print("未签:", len(unsign))
for u in unsign:
    print("  ", u)

# -*- coding: utf-8 -*-
"""盲审结果回填与评分：盲审120表.xlsx → citation_intent_gold.json（human_intent/reviewed_*），
并计算 人工 vs 模型预标 的 macro-F1 与 Cohen's κ。用法：python merge_blind_back.py"""
import json, os, sys
from openpyxl import load_workbook

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
XLSX = os.path.join(BASE, "docs", "acceptance", "wrapup-20261202", "盲审120表.xlsx")
GOLD = os.path.join(BASE, "api", "scripts", "citation_intent_gold.json")

ws = load_workbook(XLSX)["盲审120"]
human, notes_only = {}, []
for r in ws.iter_rows(min_row=2, values_only=True):
    if not r[0]:
        continue
    lab = (r[4] or "").strip()
    note = (r[5] or "").strip()
    if lab:
        human[r[0]] = lab
    elif note:
        notes_only.append(r[0])

gold = json.load(open(GOLD, encoding="utf-8"))
allowed = {"uses", "compares", "critiques", "background", "perfunctory"}
bad = [k for k in human if human[k] not in allowed]
for it in gold["items"]:
    if it["id"] in human:
        it["human_intent"] = human[it["id"]]
        it["reviewed_by"] = "用户"
        it["reviewed_at"] = "2026-12-02"
with open(GOLD, "w", encoding="utf-8", newline="\n") as f:
    json.dump(gold, f, ensure_ascii=False, indent=2)
    f.write("\n")

# ---- 评分：人工 vs 模型预标 ----
pre = {it["id"]: it["intent"] for it in gold["items"]}
pairs = [(human[k], pre[k]) for k in human if k in pre]
n = len(pairs)
agree = sum(1 for t, p in pairs if t == p)
classes = sorted(allowed)
f1s = []
for c in classes:
    tp = sum(1 for t, p in pairs if t == c and p == c)
    fp = sum(1 for t, p in pairs if t != c and p == c)
    fn = sum(1 for t, p in pairs if t == c and p != c)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    f1s.append(f1)
    print(f"  {c:13s} P={prec:.2f} R={rec:.2f} F1={f1:.2f}  (人工 {sum(1 for t,_ in pairs if t==c)} 条)")
macro = sum(f1s) / len(f1s)
po = agree / n
pe = sum((sum(1 for t, _ in pairs if t == c) / n) * (sum(1 for _, p in pairs if p == c) / n) for c in classes)
kappa = (po - pe) / (1 - pe) if pe < 1 else 1.0
print(f"\n已并回 gold：{len(human)} 条（留空 {len(notes_only)} 条，仅备注 {notes_only if notes_only else '无'}）")
print(f"非法值：{bad if bad else '无'}")
print(f"人工 vs 模型预标：一致 {agree}/{n}（{agree/n:.0%}）· macro-F1={macro:.3f} · κ={kappa:.3f}")
print(f"验收线 macro-F1≥0.70：{'✅ 达线' if macro >= 0.70 else '❌ 未达线'}")

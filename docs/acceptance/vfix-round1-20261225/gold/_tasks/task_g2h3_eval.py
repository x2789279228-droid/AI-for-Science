"""G2 第三批留出集（最后一批）：定稿实现（31284077）vs 修复一轮的旧实现，同一批条目。

集子在 31284077 提交之后才构造，标签盲审（未看预测）在跑预测之前写定，跑完后代码不再改——
这是 V7 格子定位的终值。"""
import json, subprocess, sys, types
sys.path.insert(0, "D:/传智杯/scholar-agent-perf-closeout/api")
from app.parsing.tables import find_cell as new_find_cell
from app.agents.tools.impls import _aspect_terms, _cell_terms, _row_terms

REPO = "D:/传智杯/scholar-agent-perf-closeout"
src = subprocess.run(["git", "-C", REPO, "show", "aff54a9c^:api/app/parsing/tables.py"],
                     capture_output=True, text=True, encoding="utf-8", check=True).stdout
mod = types.ModuleType("old_tables")
exec(compile(src, "old_tables.py", "exec"), mod.__dict__)
old_find_cell = mod.find_cell
OLD_SYNONYMS = [                           # aff54a9c^（修复一轮）的同义词表，逐字照抄
    (("层数", "层数/深度", "深度"), ["layers", "#l", "layer"]),
    (("参数量", "参数", "参数量/规模"), ["params", "parameters", "param"]),
    (("时长", "时间", "训练时长", "训练时间"), ["hours", "days", "steps", "time"]),
    (("数据集", "语料", "语料库"), ["dataset", "corpus", "data"]),
    (("准确率", "精度", "准确度"), ["accuracy", "acc"]),
    (("显卡", "硬件", "设备", "GPU"), ["gpu", "tpu", "device"]),
    (("模型尺寸", "维度", "模型维度", "尺寸"), ["size", "d_model", "dimension"]),
    (("dropout", "丢弃率", "辍学率"), ["pdrop", "dropout"]),
    (("bleu", "BLEU"), ["bleu"]),
]


def old_terms(a: str) -> list[str]:
    terms = list(_aspect_terms(a))
    low = a.lower()
    for zh, en in OLD_SYNONYMS:
        if any(k.lower() in low for k in zh):
            terms += [t for t in en if t not in terms]
    return terms


# 盲审（看预测之前）：标签是否成立
REVIEW = {
    "hu17": "标签成立；表里同样的 12 行出现两组（两种配置），期望格取第一组",
    "hu19": "标签成立；Max Seq. Len. 的行标签并进了上一列（LoRA α Max Seq. Len.）",
}
d = json.load(open("D:/传智杯/_vfix_tmp/holdout/goldset_cell_anchor_holdout3.json", encoding="utf-8"))
rows = []
for it in d["items"]:
    h, r = it["headers"], it["c_rows"]
    a = it["dimension"]
    n = new_find_cell(h, r, _cell_terms(a), aspect=a, row_terms=_row_terms(a))
    o = old_find_cell(h, r, old_terms(a))
    exp = (it["row"], it["col"])
    rows.append({"id": it["id"], "dimension": a, "paper_id": it["paper_id"], "expected": list(exp),
                 "cell_text": it["cell_text"][:40], "new": list(n[:2]) if n else None, "old": list(o[:2]) if o else None,
                 "new_ok": bool(n) and tuple(n[:2]) == exp, "old_ok": bool(o) and tuple(o[:2]) == exp,
                 "new_text_ok": bool(n) and n[2].strip() == it["cell_text"].strip(),
                 "label_review": REVIEW.get(it["id"], "标签成立")})
flag = {k for k, v in REVIEW.items() if not v.startswith("标签成立")}
sub = [x for x in rows if x["id"] not in flag]
out = {
    "code": {"new": "31284077（V7 定稿；跑完本集后未再改）", "old": "修复一轮的 find_cell 与同义词表（819429dc / aff54a9c^）"},
    "n": len(rows), "n_papers": len({x["paper_id"] for x in rows}),
    "new_exact": sum(x["new_ok"] for x in rows), "old_exact": sum(x["old_ok"] for x in rows),
    "new_exact_excl_flagged": sum(x["new_ok"] for x in sub), "old_exact_excl_flagged": sum(x["old_ok"] for x in sub),
    "n_excl_flagged": len(sub), "new_located": sum(1 for x in rows if x["new"]), "old_located": sum(1 for x in rows if x["old"]),
    "new_text_ok": sum(x["new_text_ok"] for x in rows),
    "label_review": "ZCode 会话在跑预测之前逐条盲审（未看预测）；模型，非人工",
    "flagged_labels": REVIEW, "rows": rows,
}
json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else "D:/传智杯/_vfix_tmp/holdout/eval_holdout.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"留出集 {out['n']} 条 · {out['n_papers']} 篇")
print(f"行列全对: 旧 {out['old_exact']}/{out['n']} → 新 {out['new_exact']}/{out['n']}"
      f"（{out['new_exact'] / out['n']:.3f}）· 定位到格 旧 {out['old_located']} 新 {out['new_located']}")
print(f"剔除 {len(flag)} 条存疑标签: 旧 {out['old_exact_excl_flagged']}/{out['n_excl_flagged']} → 新 "
      f"{out['new_exact_excl_flagged']}/{out['n_excl_flagged']}（{out['new_exact_excl_flagged'] / out['n_excl_flagged']:.3f}）")
for x in rows:
    if not x["new_ok"]:
        print(f"  [x] {x['id']} {x['dimension']} 期望 {tuple(x['expected'])} {x['cell_text'][:24]!r} 预测 "
              f"{tuple(x['new']) if x['new'] else None} | 旧{'对' if x['old_ok'] else '错'} | {x['label_review'][:22]}")

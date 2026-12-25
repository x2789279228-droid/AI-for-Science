"""G2 第三批留出集（修复二轮，最后一批）：金标与前两批留出集都没用到的表里按确定性顺序抽 32 张。
抽样顺序在看到任何预测之前定死；标注未通过逐字校验的条目按顺序顺延补齐，被拒答案留档。"""
import hashlib, json, os, re, sqlite3, sys
sys.path.insert(0, "D:/传智杯/scholar-agent-perf-closeout/api")
sys.path.insert(0, "D:/传智杯/scholar-agent-perf-closeout/docs/acceptance/vfix-round1-20261225/gold/_tasks")
from app.parsing.tables import parse_md_table, strip_table_prefix
import ds_client

REAL = "D:/传智杯/scholar-agent/data-real"
OUT = "D:/传智杯/_vfix_tmp/holdout"
OUT_NAME = "goldset_cell_anchor_holdout3"
WANT = 32
SYS = """你在为「论文对比表取格」标注金标。给你一张论文表格（Markdown），里面是实验结果或配置。
请写一个**性能指标或配置参数**类的「维度」短语 dimension（中文为主，可夹英文缩写，不超过 16 个字）——
像用户在对比几篇论文时会问的，例如「EN-DE 开发集 BLEU」「单步训练耗时」「参数量」「ImageNet top-1」。
维度必须具体到能在这张表里唯一定位一个单元格：各行是不同模型/配置时，维度里带上那一行的名字；各列是不同指标时，说明是哪个指标。
尽量用用户的自然问法，不要照抄表头。然后给出它对应的单元格：row（数据行序号，0 基，不含表头行）、col（列序号，0 基）、cell_text（逐字复制，不要改写）。
只输出 JSON：{"dimension": "…", "row": 0, "col": 0, "cell_text": "…", "reason": "一句话"}"""
_NUM = re.compile(r"\d")

gold = json.load(open("D:/传智杯/scholar-agent-perf-closeout/api/scripts/goldset_cell_anchor.json", encoding="utf-8"))["items"]
used = {(g["paper_id"], g["table_id"]) for g in gold}
# 第一批留出集碰过的表（含标注被拒的）也不再用
h1 = json.load(open(f"{OUT}/goldset_cell_anchor_holdout.json", encoding="utf-8"))
used |= {(x["paper_id"], x["table_id"]) for x in h1["items"] + h1["rejected"]}
h2 = json.load(open(f"{OUT}/goldset_cell_anchor_holdout2.json", encoding="utf-8"))
used |= {(x["paper_id"], x["table_id"]) for x in h2["items"] + h2["rejected"]}
con = sqlite3.connect(f"file:{REAL}/scholar.db?mode=ro", uri=True)
cands = []
for f in sorted(os.listdir(REAL + "/docir")):
    if not f.endswith(".json"):
        continue
    pid = f[:-5]
    d = json.load(open(f"{REAL}/docir/{f}", encoding="utf-8"))
    for t in d.get("tables") or []:
        md, tid = str(t.get("markdown") or ""), str(t.get("id") or "")
        if not md or not tid or len(md) > 3200 or (pid, tid) in used:
            continue
        head, rows = parse_md_table(md)
        if not (3 <= len(rows) <= 40 and 3 <= len(head) <= 14):
            continue
        cells = [c for r in rows for c in r]
        if sum(1 for c in cells if _NUM.search(c)) / max(1, len(cells)) < 0.4:
            continue
        r = con.execute("SELECT id, text, page FROM chunks WHERE paper_id = ? AND text LIKE '[表格%' "
                        "AND block_ids LIKE ? ORDER BY seq LIMIT 1", (pid, f'%"{tid}"%')).fetchone()
        if not r:
            continue
        c_head, c_rows = parse_md_table(strip_table_prefix(r[1] or ""))
        if c_rows:
            cands.append({"paper_id": pid, "table_id": tid, "table_title": str(t.get("title") or "")[:120],
                          "table_number": t.get("number"), "markdown": md, "chunk_id": r[0], "page": r[2] or 0,
                          "c_head": c_head, "c_rows": c_rows,
                          "_k": hashlib.sha1(f"{pid}:{tid}".encode()).hexdigest()})
con.close()
cands.sort(key=lambda c: c["_k"])
by_paper = {}
for c in cands:
    by_paper.setdefault(c["paper_id"], []).append(c)
order, i, papers = [], 0, sorted(by_paper)
while any(by_paper.values()):
    p = papers[i % len(papers)]
    i += 1
    if by_paper.get(p):
        order.append(by_paper[p].pop(0))
print(f"候选 {len(cands)} 张 · {len(papers)} 篇 · 确定性顺序已定", flush=True)

items, rejected, nxt = [], [], 0
for wave in range(4):
    need = WANT - len(items)
    if need <= 0 or nxt >= len(order):
        break
    batch = order[nxt:nxt + need]
    nxt += len(batch)
    res = ds_client.ask_json_many([(SYS, f"表标题：{c['table_title']}\n\n{c['markdown']}") for c in batch], workers=4)
    for c, r in zip(batch, res):
        try:
            ri, ci = int(r["row"]), int(r["col"])
            cell = str(r.get("cell_text") or "").strip()
            rows = c["c_rows"]
            assert 0 <= ri < len(rows) and 0 <= ci < len(rows[ri])
            assert rows[ri][ci].strip() == cell and len(cell) >= 2
        except (AssertionError, KeyError, TypeError, ValueError, IndexError):
            rejected.append({"paper_id": c["paper_id"], "table_id": c["table_id"], "answer": str(r)[:200]})
            continue
        items.append({k: c[k] for k in ("paper_id", "table_id", "table_title", "table_number", "chunk_id",
                                        "page", "c_head", "c_rows")} | {
            "id": f"hu{len(items) + 1:02d}", "dimension": str(r.get("dimension") or "").strip(),
            "row": ri, "col": ci, "cell_text": cell, "headers": c["c_head"], "n_rows": len(rows),
            "n_cols": len(c["c_head"]), "reason": str(r.get("reason") or "")[:120]})
    print(f"第 {wave + 1} 波：标 {len(batch)} 张 → 累计 {len(items)} 条，被拒 {len(rejected)}", flush=True)

out = {
    "name": OUT_NAME, "version": "v1", "created": "2026-12-25",
    "label_source": "模型标注（非人工）：维度与期望格由 deepseek-v4.1-flash 给出，期望格经 parse_md_table 在表格块正文上逐字校验",
    "selection": ("第三批（最后一批）：V7 定稿提交（31284077）之后才构造，之后不再改代码。候选 = 数值密集且金标与前两批"
                  "留出集（含标注被拒的共 84 张）都没用到的表，按 sha1(paper_id:table_id) 排序后逐篇轮转取 32 张；"
                  "标注未过校验的按序顺延。与金标同批论文（语料共 20 篇），独立性有限。"),
    "n_candidates": len(cands), "n_papers": len(papers), "rejected": rejected, "items": items,
}
json.dump(out, open(f"{OUT}/{OUT_NAME}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"留出集 {len(items)} 条 · {len({it['paper_id'] for it in items})} 篇 · 被拒 {len(rejected)}")

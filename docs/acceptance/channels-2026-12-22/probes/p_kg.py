"""探针 (a)(b)(f)：规则抽取冒烟 + 13 道未命中题的可链接性 + 文献关系密度。只读快照。"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

SNAP = sys.argv[1] if len(sys.argv) > 1 else r"D:\传智杯\_kgraph_probe\real"
os.environ["SCHOLAR_DATA_DIR"] = SNAP
for k in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY"):
    os.environ[k] = ""
API = r"D:\传智杯\scholar-agent\api"
sys.path.insert(0, API)
sys.path.insert(0, API + r"\scripts")
sys.path.insert(0, str(Path(__file__).parent))

from app import db  # noqa: E402
import eval_gold  # noqa: E402
import kgmini  # noqa: E402

OUT = Path(r"D:\传智杯\_kgraph_probe\out")
OUT.mkdir(exist_ok=True)
db.init_db()

MISSES = ["sh_en_dmodel", "sh_en_dropout", "sh_zh_attn", "sh_new_vit_input", "mh_roberta_changes",
          "cmp_nsp", "par_dmodel", "fig_gpt3_icl", "sh_t5_adafactor", "sh_t5_c4", "par_t5_c4",
          "par_xlnet_backbone", "sh_preln_warmup"]

papers = {r["id"]: dict(r) for r in db.query(
    "SELECT id,title,abstract FROM papers WHERE status='active'")}
chunks = [dict(r) for r in db.query(
    "SELECT id,paper_id,seq,text,kind,section_path,page,block_ids FROM chunks ORDER BY paper_id,seq")]
for c in chunks:
    c["blocks"] = set(json.loads(c["block_ids"] or "[]"))
print(f"papers={len(papers)} chunks={len(chunks)}")

# 参考文献段 / 索引 / 前置页：出处信息密集，不参与实体词表发现，也不作为实体提及的证据块
IS_REF = re.compile(r"Bibliography|References|^Index|Acknowledg|_front", re.I)
for c in chunks:
    c["is_ref"] = bool(IS_REF.search(c["section_path"] or ""))
print("ref-like chunks excluded:", sum(c["is_ref"] for c in chunks))
BODY = [c for c in chunks if not c["is_ref"]]

lx = kgmini.seed_lexicon()
t0 = time.time()
for c in BODY:
    c["ents"] = lx.find(c["text"])
print(f"[seed pass] {time.time() - t0:.1f}s  entity types={Counter(e.type for e in lx.ents.values())}")

# ---- 规则候选发现（标题/摘要/正文块文本）----
texts = [p["title"] or "" for p in papers.values()] + [p["abstract"] or "" for p in papers.values()] \
    + [c["text"] for c in BODY]
t0 = time.time()
cands = kgmini.rule_candidates(texts, lx)
print(f"[rule candidates] {len(cands)} in {time.time() - t0:.1f}s")
kept = {w: v for w, v in cands.items() if v[2] >= 3 and ("hyphen" not in v[1] or v[2] >= 6)}
for w, (etype, _forms, _n) in kept.items():
    lx.add(w, etype, [], source="rule")
lx.build()
t0 = time.time()
for c in BODY:
    c["ents"] = lx.find(c["text"])
print(f"[full pass] {time.time() - t0:.1f}s  kept rule entities={len(kept)}")

# ---- (b) 统计 ----
ment = Counter()
papers_of = defaultdict(set)
chunk_ents = {}
for c in BODY:
    ids = sorted({e[0] for e in c["ents"]})
    chunk_ents[c["id"]] = ids
    for eid in ids:
        ment[eid] += len([e for e in c["ents"] if e[0] == eid])
        papers_of[eid].add(c["paper_id"])
by_src_type = Counter((e.source, e.type) for e in lx.ents.values())
print("\n== (b) 实体统计 ==")
print("by source/type:", dict(by_src_type))
active = {eid for eid in lx.ents if ment.get(eid, 0) > 0}
print(f"entities total={len(lx.ents)} with_mentions={len(active)} mentions={sum(ment.values())}")
per_paper = Counter()
for c in BODY:
    per_paper[c["paper_id"]] += len({e[0] for e in c["ents"]})
print("avg entities per chunk:", round(sum(len({e[0] for e in c['ents']}) for c in BODY) / len(chunks), 2))
print("\n-- top 40 by mentions --")
for eid, n in ment.most_common(40):
    e = lx.ents[eid]
    print(f"  {n:>5} | {e.type:7} | {e.source:4} | {e.name} | papers={len(papers_of[eid])}")
random.seed(7)
rule_ents = [lx.ents[eid] for eid in active if lx.ents[eid].source == "rule"]
print(f"\n-- random 40 rule-discovered (of {len(rule_ents)}) --")
sample_ctx = {}
for c in BODY:
    for eid, a, b, surf in c["ents"]:
        sample_ctx.setdefault(eid, c["text"][max(0, a - 50):b + 50].replace("\n", " "))
for e in random.sample(rule_ents, min(40, len(rule_ents))):
    print(f"  {e.type:7} | {e.name:28} | n={ment[e.eid]:>4} papers={len(papers_of[e.eid])} | "
          f"{sample_ctx.get(e.eid, '')[:110]}")
print("\n-- rule-discovered with n>=15 (likely real) --")
for e in sorted(rule_ents, key=lambda e: -ment[e.eid]):
    if ment[e.eid] >= 15:
        print(f"  {e.type:7} | {e.name:28} | n={ment[e.eid]:>4} papers={len(papers_of[e.eid])}")

# ---- 共现（实体-实体，块内）----
pair = Counter()
for c in BODY:
    ids = sorted({e[0] for e in c["ents"]})
    for a, b in combinations(ids, 2):
        pair[(a, b)] += 1
print(f"\n== (f) 实体共现对 == {len(pair)} (>=2: {sum(1 for v in pair.values() if v >= 2)})")
for (a, b), n in pair.most_common(12):
    print(f"  {n:>4} | {lx.ents[a].name} — {lx.ents[b].name}")
nb = defaultdict(dict)
for (a, b), n in pair.items():
    if n >= 2:
        nb[a][b] = n
        nb[b][a] = n

# ---- (f) 文献关系：引用边 / 共引对 / 实体共享对 ----
from app.citation_graph import citation_graph  # noqa: E402

ids = list(papers)
cg = citation_graph(ids)
print(f"\n== (f) 文献关系 == citation edges={len(cg['edges'])} nodes={len(cg['nodes'])} external={cg['external_count']}")
groups = defaultdict(set)
for r in db.query("SELECT paper_id, arxiv_id, title_norm FROM \"references\" WHERE paper_id IN (%s)"
                  % ",".join("?" * len(ids)), tuple(ids)):
    key = ("b:" + (r["arxiv_id"] or "").split("v")[0]) if r["arxiv_id"] else "t:" + (r["title_norm"] or "")
    if key in ("b:", "t:"):
        continue
    groups[key].add(r["paper_id"])
coc = Counter()
for key, ps in groups.items():
    if len(ps) >= 2:
        for a, b in combinations(sorted(ps), 2):
            coc[(a, b)] += 1
print(f"co-citation pairs={len(coc)} (>=2 shared refs: {sum(1 for v in coc.values() if v >= 2)}; "
      f">=5: {sum(1 for v in coc.values() if v >= 5)})")
ent_sets = defaultdict(set)
for c in BODY:
    ent_sets[c["paper_id"]].update(e[0] for e in c["ents"])
shared = Counter()
for a, b in combinations(sorted(ids), 2):
    shared[(a, b)] = len(ent_sets[a] & ent_sets[b])
print(f"entity-shared pairs={sum(1 for v in shared.values() if v > 0)} (>=3: {sum(1 for v in shared.values() if v >= 3)})")
deg_cite = Counter()
for e in cg["edges"]:
    deg_cite[e["source"]] += 1
    deg_cite[e["target"]] += 1
print("papers with citation degree 0:", sum(1 for p in ids if deg_cite.get(p, 0) == 0), "/", len(ids))

# ---- (a) 13 道未命中题 ----
gold = {e["id"]: e for e in eval_gold.load_goldset(Path(API) / "scripts" / "goldset_core.json")}
print("\n== (a) 未命中题可链接性 ==")
res_a = []
for qid in MISSES:
    e = gold[qid]
    pids = eval_gold.resolve_goldset_papers(e.get("papers") or [])
    ev_blocks = {b for ev in e.get("evidence") or [] for b in (ev.get("block_ids") or [])}
    quotes = [(ev.get("quote") or "").strip() for ev in e.get("evidence") or []]
    ev_chunks = [c for c in chunks if c["paper_id"] in pids and (c["blocks"] & ev_blocks
                 or any(q and q.lower() in c["text"].lower() for q in quotes))]
    linked = lx.link(e["question"])
    direct = onehop = False
    via = []
    ev_ids = set()
    for c in ev_chunks:
        ev_ids.update(chunk_ents.get(c["id"], []))
    for eid, surf in linked:
        if eid in ev_ids:
            direct = True
        for nbid, n in nb.get(eid, {}).items():
            if nbid in ev_ids:
                onehop = True
                via.append(f"{surf}→{lx.ents[nbid].name}")
    # 仅图通道的块级排序（直接 1.0 / 一跳 0.5）
    w = {eid: 1.0 for eid, _ in linked}
    for eid, _ in linked:
        for nbid, n in nb.get(eid, {}).items():
            w[nbid] = max(w.get(nbid, 0.0), 0.5)
    scored = []
    for c in BODY:
        if c["paper_id"] in pids:
            s = sum(w.get(eid, 0.0) for eid in chunk_ents[c["id"]])
            if s > 0:
                scored.append((s, c["id"], c["paper_id"], c["seq"]))
    scored.sort(key=lambda x: (-x[0], x[3]))
    ev_cids = {c["id"] for c in ev_chunks}
    rank = next((i + 1 for i, x in enumerate(scored) if x[1] in ev_cids), None)
    row = {"id": qid, "q": e["question"], "linked": [lx.ents[x[0]].name for x in linked],
           "direct": direct, "onehop": onehop, "via": via, "graph_rank": rank, "n_scored": len(scored),
           "ev_section": ev_chunks[0]["section_path"] if ev_chunks else None}
    res_a.append(row)
    print(f"  {qid:20} direct={'Y' if direct else 'n'} onehop={'Y' if onehop else 'n'} "
          f"graph_rank={rank}/{len(scored)} | Q: {e['question'][:46]} | linked={row['linked']} | via={via[:3]}")
print("direct:", sum(r["direct"] for r in res_a), "onehop(incl direct):",
      sum(r["direct"] or r["onehop"] for r in res_a), "/", len(res_a))

json.dump({"entities": {"total": len(lx.ents), "active": len(active),
                        "by_source_type": {f"{k[0]}/{k[1]}": v for k, v in by_src_type.items()}},
           "top": [{"name": lx.ents[eid].name, "type": lx.ents[eid].type, "source": lx.ents[eid].source,
                    "mentions": n, "papers": len(papers_of[eid])} for eid, n in ment.most_common(60)],
           "rule_sample": [{"name": e.name, "type": e.type, "n": ment[e.eid],
                            "ctx": sample_ctx.get(e.eid, "")[:160]} for e in rule_ents],
           "misses": res_a,
           "lit": {"citation_edges": len(cg["edges"]), "cocitation_pairs": len(coc),
                   "cocitation_ge2": sum(1 for v in coc.values() if v >= 2),
                   "entity_shared_pairs": sum(1 for v in shared.values() if v > 0),
                   "papers_cite_deg0": sum(1 for p in ids if deg_cite.get(p, 0) == 0)}},
          (OUT / "kg_probe.json").open("w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("\nwritten:", OUT / "kg_probe.json")

"""段 2 / 段 3 小规模真调用冒烟（隔离快照 real，3 篇）：二档 LLM 抽取 → 接地 → 类型化关系；
实体社区摘要 → [E#] → validate_citations → ClaimTrace → verify_claims → 落库。
不打印任何密钥；LLM 配置取 api/.env（不清 key）。"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter

SNAP = r"D:\传智杯\_kgraph_probe\real"
os.environ["SCHOLAR_DATA_DIR"] = SNAP
sys.path.insert(0, r"D:\传智杯\scholar-agent\api")
os.environ.setdefault("MINERU_ENABLED", "off")
os.environ.setdefault("EMBEDDING_BACKEND", "off")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.llm import client as llm  # noqa: E402
from app.rag import kg  # noqa: E402

PICK = ("1706.03762", "2005.14165", "2010.11929")   # BERT / GPT-3 / ViT

db.init_db()
rows = db.query("SELECT id, arxiv_id, title FROM papers WHERE status='active'")
by_arxiv = {r["arxiv_id"]: r["id"] for r in rows}
pids = [by_arxiv[a] for a in PICK if a in by_arxiv]
print("papers:", {a: by_arxiv.get(a) for a in PICK})
print("llm available:", llm.available(), "| provider model:", (settings.llm_endpoint or ("", "", "?"))[2])

real_load = kg.build._load_corpus


def _only(corpus):
    papers, body = corpus
    return ({p: v for p, v in papers.items() if p in pids}, [c for c in body if c["paper_id"] in pids])


kg.build._load_corpus = lambda: _only(real_load())


t0 = time.time()
st = kg.build_all(use_llm=True)
print("\n== build (llm on) ==", json.dumps(st, ensure_ascii=False))
print("elapsed", round(time.time() - t0, 1), "s")

print("\n== kg_papers ledger ==")
for r in db.query("SELECT paper_id, llm_status, n_entities, n_mentions, model, prompt_version FROM kg_papers"):
    print("  ", dict(r))

print("\n== LLM-sourced entities (grounded) ==")
ents = {e["id"]: e for e in kg.store.all_entities()}
for r in db.query("SELECT paper_id, llm_json FROM kg_papers WHERE llm_status='done'"):
    res = json.loads(r["llm_json"] or "{}")
    print(f"-- {r['paper_id']}")
    for e in res.get("entities") or []:
        eid = kg.lexicon.entity_id(e["name"])
        got = ents.get(eid)
        g = f"grounded source={got['source']} type={got['type']} mentions={got['mention_count']}" if got \
            else "UNGROUNDDED (dropped)"
        print(f"   {e['type']:7} | {e['name'][:40]:40} | {g} | {e.get('description', '')[:36]} | {e.get('aliases', [])[:3]}")
    for rel in res.get("relations") or []:
        s, t = kg.extract.seed_lexicon().resolve(rel["source"]), kg.extract.seed_lexicon().resolve(rel["target"])
        ok = s in ents and t in ents
        print(f"   rel {rel['source'][:28]} -{rel['relation']}-> {rel['target'][:28]} | {'edge kept' if ok else 'dropped'}")
print("\n== typed edges ==")
for r in db.query("SELECT src, dst, relation, weight, source FROM kg_edges WHERE source='llm'"):
    print("  ", ents[r["src"]]["name"], "-", r["relation"], "->", ents[r["dst"]]["name"], r["weight"])

t0 = time.time()
import os
out = {} if os.environ.get("SKIP_SUMMARIES") else kg.summaries.summarize_pending()
print("\n== summaries ==", out, "elapsed", round(time.time() - t0, 1), "s")
for c in kg.communities.list_communities():
    print(f"\n-- [{c['community_id']}] {c['label']} | members={c['member_count']} papers={len(c['paper_ids'])} "
          f"status={c['summary_status']}")
    print("   ", (c.get("summary") or "")[:600].replace("\n", " "))
    print("    guardrails:", c.get("guardrails"))
    for cl in c.get("claims") or []:
        print("    claim:", {k: cl.get(k) for k in ("claim", "status", "support", "verdict") if k in cl})
    print("    anchors:", len(c.get("anchors") or {}))

print("\n== stats ==", json.dumps(kg.store.stats(), ensure_ascii=False))

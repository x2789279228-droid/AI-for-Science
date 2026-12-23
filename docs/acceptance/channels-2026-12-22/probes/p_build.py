"""在隔离快照上跑一次完整的实体图构建（纯规则，LLM 关），看统计与样本。"""
from __future__ import annotations

import json
import os
import random
import sys
from collections import Counter
from pathlib import Path

SNAP = sys.argv[1] if len(sys.argv) > 1 else r"D:\传智杯\_kgraph_probe\real"
os.environ["SCHOLAR_DATA_DIR"] = SNAP
for k in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY"):
    os.environ[k] = ""
sys.path.insert(0, r"D:\传智杯\scholar-agent\api")

from app import db  # noqa: E402
from app.rag.kg import build, store  # noqa: E402

db.init_db()
st = build.build_all(use_llm=False)
print(json.dumps(st, ensure_ascii=False, indent=1))

ents = store.all_entities()
by_src = Counter(e["source"] for e in ents)
print("entities by source:", dict(by_src))
deg = sorted(ents, key=lambda e: -e["degree"])
print("\n-- top 30 by degree --")
for e in deg[:30]:
    print(f"  {e['degree']:>6.1f} | {e['type']:7} | {e['source']:4} | {e['name']} | papers={e['paper_count']} mentions={e['mention_count']}")
random.seed(11)
rule = [e for e in ents if e["source"] == "rule"]
print(f"\n-- random 40 rule-discovered (of {len(rule)}) --")
ctx = {}
for r in db.query("SELECT m.entity_id, c.text FROM kg_mentions m JOIN chunks c ON c.id=m.chunk_id LIMIT 4000"):
    ctx.setdefault(r["entity_id"], r["text"][:120].replace("\n", " "))
for e in random.sample(rule, min(40, len(rule))):
    print(f"  {e['type']:7} | {e['name']:26} | n={e['mention_count']:>4} papers={e['paper_count']} | {ctx.get(e['id'], '')[:90]}")
print("\n-- communities --")
for c in store.db.query("SELECT community_id, label, member_count, summary_status FROM kg_communities ORDER BY member_count DESC"):
    print("  ", dict(c))

"""实体图精度审计：分层抽样实体 / 类型化关系 → 带上下文的人工标注清单；有标注文件时算精度。

为什么需要：规则档候选的噪声在探针里实测约四成（步骤 0 (b)），靠提示语支持率、引用键 / 出处 /
记号过滤压下去，但剩下的仍需人工抽检留证；LLM 二档有接地兜底，类型和描述仍可能错。

用法：
  cd api && uv run python scripts/audit_kg_precision.py [--n 40] [--rels 20] [--seed 42]   # 抽样 → 清单
  cd api && uv run python scripts/audit_kg_precision.py --score scripts/kg_audit_labels.json  # 计分
标注文件：{"entities": {"<entity_id>": true/false}, "relations": {"<src>|<dst>|<relation>": true/false}}
（true = 是文献实体且类型正确 / 关系成立）。清单落 scripts/kg_audit_sample.json，不自动覆盖已有标注。
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db

CONTEXT = 110


def _context(text: str, names: list[str]) -> str:
    flat = re.sub(r"\s+", " ", text or "")
    for n in sorted(names, key=len, reverse=True):
        m = re.search(re.escape(n), flat, re.IGNORECASE)
        if m:
            s = max(0, m.start() - CONTEXT // 2)
            return flat[s:s + CONTEXT]
    return flat[:CONTEXT]


def sample(n: int, n_rels: int, seed: int) -> dict:
    rnd = random.Random(seed)
    by_src: dict[str, list[dict]] = {}
    for r in db.query("SELECT e.id, e.name, e.type, e.source, e.paper_count, e.mention_count, e.aliases_json, "
                      "e.description FROM kg_entities e ORDER BY e.id"):
        by_src.setdefault(r["source"], []).append(dict(r))
    picked: list[dict] = []
    for src in sorted(by_src):
        pool = by_src[src]
        picked += rnd.sample(pool, min(n, len(pool)))
    picked.sort(key=lambda e: (e["source"], e["name"]))
    ents = []
    for e in picked:
        names = [e["name"], *json.loads(e["aliases_json"] or "[]")]
        row = db.query(
            "SELECT c.text, c.paper_id, c.page FROM kg_mentions m JOIN chunks c ON c.id=m.chunk_id "
            "WHERE m.entity_id=? ORDER BY m.n DESC, c.page LIMIT 1", (e["id"],))
        ents.append({**{k: e[k] for k in ("id", "name", "type", "source", "paper_count", "mention_count",
                                          "description")},
                     "aliases": names[1:4],
                     "context": _context(row[0]["text"], names) if row else "",
                     "where": f"{row[0]['paper_id']} p{(row[0]['page'] or 0) + 1}" if row else ""})
    rels = []
    rows = [dict(r) for r in db.query(
        "SELECT e.src, e.dst, e.relation, e.weight, e.source, s.name AS src_name, d.name AS dst_name "
        "FROM kg_edges e JOIN kg_entities s ON s.id=e.src JOIN kg_entities d ON d.id=e.dst "
        "WHERE e.relation != 'cooccur' ORDER BY e.weight DESC")]
    for r in rnd.sample(rows, min(n_rels, len(rows))):
        ev = json.loads(db.query("SELECT evidence_json FROM kg_edges WHERE src=? AND dst=? AND relation=?",
                                 (r["src"], r["dst"], r["relation"]))[0]["evidence_json"] or "[]")
        rels.append({**r, "key": f"{r['src']}|{r['dst']}|{r['relation']}", "evidence": ev[:1]})
    return {"seed": seed, "n_per_source": n, "entities": ents, "relations": rels,
            "population": {s: len(v) for s, v in sorted(by_src.items())},
            "time": time.strftime("%Y-%m-%d %H:%M:%S")}


def score(labels: dict, sample_data: dict | None) -> dict:
    """标注 → 精度：按来源（source:*）、来源 × 类型（type:*/*）与总体分别计。"""
    by_key = {e["id"]: e for e in (sample_data or {}).get("entities") or []}
    tally: dict[str, list[int]] = {}

    def bump(key: str, ok: bool) -> None:
        t = tally.setdefault(key, [0, 0])
        t[1] += 1
        t[0] += 1 if ok else 0

    for eid, ok in (labels.get("entities") or {}).items():
        e = by_key.get(eid)
        if not e:
            continue
        bump(f"source:{e['source']}", bool(ok))
        bump(f"type:{e['source']}/{e['type']}", bool(ok))
        bump("all", bool(ok))
    out: dict = {"entities": {k: {"ok": v[0], "n": v[1], "precision": round(v[0] / v[1], 3)}
                              for k, v in sorted(tally.items())}}
    rel = labels.get("relations") or {}
    if rel:
        ok = sum(1 for v in rel.values() if v)
        out["relations"] = {"ok": ok, "n": len(rel), "precision": round(ok / len(rel), 3)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="实体图精度审计")
    ap.add_argument("--n", type=int, default=40, help="每个来源抽多少实体")
    ap.add_argument("--rels", type=int, default=20, help="抽多少条类型化关系")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--score", default="", help="标注文件路径：给了就只计分")
    ap.add_argument("--sample", default="", help="计分时对应的清单文件（缺省 scripts/kg_audit_sample.json）")
    args = ap.parse_args()
    db.init_db()
    here = Path(__file__).resolve().parent
    if args.score:
        labels = json.loads(Path(args.score).read_text(encoding="utf-8"))
        sp = Path(args.sample) if args.sample else here / "kg_audit_sample.json"
        res = score(labels, json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else None)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    data = sample(args.n, args.rels, args.seed)
    out = here / "kg_audit_sample.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"总体：{data['population']} · 抽样实体 {len(data['entities'])} / 关系 {len(data['relations'])} → {out}\n")
    for e in data["entities"]:
        print(f"[{e['source']:4}] {e['type']:7} {e['name'][:28]:28} papers={e['paper_count']:<3} | {e['context'][:96]}")
    print()
    for r in data["relations"]:
        print(f"[rel {r['source']}] {r['src_name'][:24]} -{r['relation']}-> {r['dst_name'][:24]}  ({r['key']})")
    print("\n标注：复制清单里的 id 到 labels 文件（true/false），再 --score 计分。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

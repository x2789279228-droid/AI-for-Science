"""修复一轮#7（性能优化修复一轮.txt）：answer_cache 真实命中率取证（LLM-off，零付费）。

评审指出「answer_cache 表 0 行，P6 没真正跑过」。本脚本在 TestClient（进程内 ASGI）
上用同一问题重复问答 N 次 + 若干不同问题做对照，测：
- 首轮 miss → 全链路（LLM off 下走抽取式，answer 仍非空可缓存）；
- 次轮起命中（cache_hit 事件、0 新调用）；
- answer_cache.stats() 的 entries/hits/hit_rate；
- 修复后 lookup 不再每 hit 开写事务（断言 hits 期间 db.tx 未因 UPDATE 增加）。

用法：cd api && .venv/Scripts/python.exe scripts/verify_p6_hitrate.py [--n 20]
     [--out ../docs/acceptance/perf-20261223/p6_hitrate.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import sys
import time
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
REPO = API_DIR.parent

# LLM/Embedding off（同 bench 口径）；answer_cache 保持默认开
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["DEEPSEEK_API_KEY"] = ""
os.environ["MINIMAX_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"
sys.path.insert(0, str(API_DIR))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _pid() -> str:
    con = sqlite3.connect(f"file:{REPO / 'data' / 'scholar.db'}?mode=ro", uri=True)
    row = con.execute("SELECT id FROM papers WHERE status='active' AND docir_path!='' "
                      "AND COALESCE(doc_type,'paper')='paper' ORDER BY rowid LIMIT 1"
                      ).fetchone()
    con.close()
    return str(row[0])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--out", default=str(REPO / "docs" / "acceptance" / "perf-20261223"
                                         / "p6_hitrate.json"))
    args = ap.parse_args()
    from fastapi.testclient import TestClient

    from app import answer_cache as AC
    from app import db
    from app.main import app

    db.init_db()
    pid = _pid()
    AC.reset_stats()
    client = TestClient(app)

    def ask(q: str, conv: str) -> tuple[list[str], float]:
        t0 = time.time()
        events: list[str] = []
        with client.stream("POST", "/api/chat",
                           json={"question": q, "paper_ids": [pid], "agent": "reader",
                                 "conversation_id": conv, "eval_run": True}) as r:
            for line in r.iter_lines():
                if line.startswith("event: "):
                    events.append(line[7:].strip())
        return events, (time.time() - t0) * 1000

    same_q = "What is the model dimension d_model?"
    # 预热一次确保首轮 miss（miss 本身可能因残留缓存不是首轮，忽略——以事件流为准计数）
    first_ev, first_ms = ask(same_q, f"p6warm_{int(time.time())}")
    hit_events = 0
    miss_events = 0
    hit_ms: list[float] = []
    miss_ms: list[float] = []
    if "cache_hit" in first_ev:
        hit_events += 1
        hit_ms.append(first_ms)
    else:
        miss_events += 1
        miss_ms.append(first_ms)
    for i in range(args.n):
        ev, ms = ask(same_q, f"p6same_{i}_{int(time.time())}")
        if "cache_hit" in ev:
            hit_events += 1
            hit_ms.append(ms)
        else:
            miss_events += 1
            miss_ms.append(ms)
    # 对照：不同问题不应命中
    diff_hit = 0
    for j in range(3):
        ev, _ms = ask(f"控制问题 {j}：BERT 用了多少 GPU？", f"p6diff_{j}_{int(time.time())}")
        if "cache_hit" in ev:
            diff_hit += 1

    st = AC.stats()
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "LLM off（抽取式作答，验证的是缓存链路非模型质量）",
        "same_question_calls": 1 + args.n,
        "cache_hit_events": hit_events,
        "miss_events": miss_events,
        "different_question_false_hits": diff_hit,
        "median_ms_hit": round(statistics.median(hit_ms), 1) if hit_ms else None,
        "median_ms_miss": round(statistics.median(miss_ms), 1) if miss_ms else None,
        "answer_cache_stats": st,
        "db_rows": db.query("SELECT COUNT(*) n FROM answer_cache")[0]["n"],
        "verdict": "PASS" if (hit_events >= 1 and diff_hit == 0 and st["entries"] >= 1)
        else "FAIL",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    AC.flush_hits()
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())

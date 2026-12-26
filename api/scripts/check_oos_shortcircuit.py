#!/usr/bin/env python
"""P4#3 范围外短路的开默认前检查：金标题零误判 + 范围外题真跑时延。

方针要求「金标抽检误判率过线再改默认」（误杀短问题比省几秒贵得多）。本脚本两段：
1. 误判检查（零 LLM）：把 scripts/goldset_*.json 与 ab_probe_questions.json 里的全部库内问题
   过一遍 router._is_out_of_scope——命中任何一道即误判（会把真问题当寒暄拒答），退出码 1。
2. 真跑时延（--live，需 LLM 环境）：几道范围外输入走 /api/chat，断言不检索不思考
   （0 次 LLM 调用、mode=refusal）并记录时延（验收：≤2s）。

用法：cd api && python scripts/check_oos_shortcircuit.py --out ../docs/acceptance/<dir> [--live]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parents[1]
_Q_KEYS = ("question", "q", "query", "input")


def _collect(node: object, out: list[tuple[str, str]], src: str) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in _Q_KEYS and isinstance(v, str) and v.strip():
                out.append((src, v.strip()))
            else:
                _collect(v, out, src)
    elif isinstance(node, list):
        for v in node:
            _collect(v, out, src)


def main() -> int:
    ap = argparse.ArgumentParser(description="范围外短路：金标误判检查 + 真跑时延")
    ap.add_argument("--out", required=True)
    ap.add_argument("--live", action="store_true", help="追加真跑几道范围外输入测时延")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if args.live:      # 隔离库必须在导入任何 app 模块之前就位（config 首次导入时读 SCHOLAR_DATA_DIR）
        import eval_gold

        eval_gold._setup_isolation(out)
    else:
        os.environ.setdefault("SCHOLAR_DATA_DIR", str(ROOT / "data-scratch" / "oos_check_data"))
    sys.path.insert(0, str(ROOT))
    from app.agents.nodes.router import _is_out_of_scope

    questions: list[tuple[str, str]] = []
    for path in sorted(SCRIPTS.glob("goldset_*.json")) + [SCRIPTS / "ab_probe_questions.json"]:
        if path.exists():
            try:
                _collect(json.loads(path.read_text(encoding="utf-8")), questions, path.name)
            except (OSError, ValueError):
                continue
    uniq = sorted({q for _src, q in questions})
    misjudged = [q for q in uniq if _is_out_of_scope(q)]
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
              "sources": sorted({s for s, _q in questions}),
              "n_questions": len(uniq), "n_misjudged": len(misjudged), "misjudged": misjudged,
              "line": "库内金标题误判数 = 0", "pass": not misjudged}
    print(f"金标题 {len(uniq)} 道（去重）· 被范围外规则误判 {len(misjudged)} 道"
          + (f"：{misjudged}" if misjudged else ""))

    if args.live:
        from fastapi.testclient import TestClient

        from app import db
        from app.config import settings
        from app.main import app

        settings.oos_shortcircuit_enabled = True
        db.init_db()
        client = TestClient(app)

        def _answer_calls(conv: str) -> list[str]:
            """本题回答链路的真实模型调用模块。qa_logs 里还有两类非模型行：runner 每轮落的
            审计行（module=qa、model 为空、0 token）与 llm.available() 的 health_ping 探活。"""
            rows = db.query("SELECT module, model FROM qa_logs WHERE run_tag=?", (conv,))
            return [r["module"] or "" for r in rows
                    if (r["module"] or "") not in ("health_ping", "qa") or r["model"]]

        rows = []
        for q in ("写一首诗", "1+1=?", "你好", "讲个笑话", "今天星期几"):
            t0 = time.time()
            final, conv, _trace = eval_gold.qa_round(client, "", q, tag="oos")
            modules = _answer_calls(conv)
            rows.append({"question": q, "mode": final.get("mode"), "llm_calls": len(modules),
                         "llm_modules": modules,
                         "elapsed_s": round(time.time() - t0, 2),
                         "guardrails": final.get("guardrails") or [],
                         "answer_head": (final.get("answer") or "")[:60]})
            print(f"  {q!r:12} mode={final.get('mode')} llm_calls={len(modules)} {modules} "
                  f"{rows[-1]['elapsed_s']}s")
        lat = sorted(r["elapsed_s"] for r in rows)
        live_ok = all(r["mode"] == "refusal" and not r["llm_calls"] for r in rows) and (
            not lat or lat[-1] <= 2.0)
        report["live"] = {"rows": rows, "max_elapsed_s": lat[-1] if lat else None,
                          "line": "全部 refusal、0 次 LLM、≤2s", "pass": bool(live_ok)}
        report["pass"] = report["pass"] and bool(live_ok)
    dest = out / "oos_shortcircuit_check.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{'通过' if report['pass'] else '未通过'} · 已写出 {dest}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())

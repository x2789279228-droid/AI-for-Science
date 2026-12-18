#!/usr/bin/env python
"""真实引擎连通冒烟（T3-5）：不经 tests/conftest（那里故意清空凭据），读真实 .env。

用途：验收/演示前一条命令确认四条外部通道活着——MinerU CLI、VLM 端点、
embedding API、rerank API。任何一条不可用都如实打印（降级路径是设计行为，
不是故障），只有「配置声称可用但调用失败」才算失败退出。

用法：cd api && uv run python scripts/engine_smoke.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAILS: list[str] = []


def check(name: str, ok: bool, note: str = "") -> None:
    print(f"[{'ok' if ok else 'FAIL':4s}] {name}" + (f" · {note}" if note else ""))
    if not ok:
        FAILS.append(name)


def main() -> int:
    # MinerU：本地 CLI（无凭据）
    from app.config import settings
    from app.parsing import mineru_engine
    settings.mineru_enabled = "auto"
    check("mineru CLI", mineru_engine.available(),
          settings.mineru_cmd if mineru_engine.available() else "MINERU_ENABLED=auto 未探测到 CLI（off 档降级）")

    # VLM：配置存在性 + 一次真实小调用（可用才算通）
    from app.llm import vision
    ep = vision._endpoint()
    if ep is None:
        check("vlm 端点", True, "未配置（扫描件走 MinerU OCR/诚实标注降级）")
    else:
        out = vision.vlm_chat("回复 OK 两个字母即可", [], module="engine_smoke",
                              max_tokens=8, thinking="disabled")
        check("vlm 调用", bool(out), (out or "调用失败（429/网络/鉴权）")[:80])

    # embedding API：真实编一条
    from app.rag.indexing import embeddings as emb
    mode = emb._backend_mode()
    if mode == "off":
        check("embedding", True, "backend=off（BM25 单路降级）")
    else:
        out = emb._embed_texts(["engine smoke probe"])
        vec0 = out[0] if out else None   # 逐批降级：失败位为 None（S1-1）
        check("embedding 调用", vec0 is not None and len(vec0) > 0,
              f"mode={mode} dim={len(vec0)}" if vec0
              else f"mode={mode} 失败：{emb.last_embed_error() or '?'}")

    # rerank：配置存在性 + 真实小调用
    from app.rag.indexing import rerank
    if not settings.rerank_api_key:
        check("rerank", True, "无 key（RRF 融合降级，guardrail 如实标注）")
    else:
        hits = [{"chunk_id": "c1", "score": 1.0, "text": "The Transformer uses attention."},
                {"chunk_id": "c2", "score": 0.9, "text": "Cooking recipes."}]
        out = rerank.rerank_hits("attention", hits)
        check("rerank 调用", bool(out), "返回空（端点/鉴权故障）" if not out else "")

    print()
    if FAILS:
        print(f"✗ {len(FAILS)} 条通道故障：{FAILS}")
        return 1
    print("✓ 引擎冒烟通过（含如实降级项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

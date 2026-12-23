"""视觉通道（通道 4）视觉向量回填：给图 / 表 / 公式块建图像向量（media_vecs）。

服务运行时只在 VISUAL_CHANNEL_ENABLED=1 时自动建（图描述作业完成后 + 启动后延迟补建）；本脚本
用于首次打开视觉通道时给存量论文回填，或改了 VISUAL_SCOPE / 换了视觉引擎后重建（--force）。
可中断续跑：裁图签名与引擎型号没变的块跳过。多模态端点单图约 0.7s（方舟实测 p95 1.03s），
全库几百个图 / 表块约几分钟，受嵌入端点配额制约。

用法：
  cd api && uv run python scripts/backfill_visual_vecs.py                 # 全部活跃论文
  cd api && uv run python scripts/backfill_visual_vecs.py --paper ID      # 只做一篇
  cd api && uv run python scripts/backfill_visual_vecs.py --force         # 忽略签名，全部重算
报告落 scripts/backfill_visual.json。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.rag import indexing

VISUAL_ENV_NOTE = "VISUAL_CHANNEL_ENABLED / VISUAL_SCOPE 只影响检索与自动建索引；本脚本不受开关限制"


def main() -> int:
    only = ""
    if "--paper" in sys.argv:
        i = sys.argv.index("--paper")
        only = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
    force = "--force" in sys.argv
    db.init_db()
    st = indexing.visual_status()
    print(f"视觉引擎 {st['model'] or '（未配置）'} available={st['available']} scope={st['scope']} · {VISUAL_ENV_NOTE}")
    if not st["available"]:
        print("视觉引擎不可用：配置 VISION_EMBEDDING_*（或回退的 EMBEDDING_*）后重试")
        return 2
    t0 = time.time()
    res = indexing.backfill_visual([only] if only else None, force=force,
                                   progress=lambda msg: print("  " + msg, flush=True))
    report = {**res, "force": force, "model": st["model"], "scope": st["scope"],
              "after": indexing.visual_status(),
              "elapsed_s": round(time.time() - t0, 1), "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    (Path(__file__).parent / "backfill_visual.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""实体图构建 CLI（GraphRAG 层 2 / 层 3）：全量重建实体 / 提及 / 实体边 / 文献关系邻接 / 实体社区。

服务运行时也会自动构建（入库完成 / 删除后 / 启动后延迟补建；社区摘要在构建成功后后台补生成）；
本脚本用于首次初始化、重建后看统计、或把二档 LLM 关掉做确定性规则版。构建是全量重算：LLM 二档
按论文卡片签名缓存在 kg_papers，重跑不重调；社区摘要按成员集合签名缓存，成员没变不重生成。

用法：
  cd api && uv run python scripts/build_kg.py                     # 规则一档 + LLM 二档（LLM 可用时）
  cd api && uv run python scripts/build_kg.py --no-llm            # 仅规则一档（零 LLM、确定性）
  cd api && uv run python scripts/build_kg.py --summaries         # 构建后同步补生成社区摘要
统计落 scripts/build_kg.json（构建统计 + 库内现状），stdout 打印同一份。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import settings
from app.rag import kg


def main() -> int:
    db.init_db()
    use_llm = "--no-llm" not in sys.argv
    print(f"实体图全量重建：kg_llm_extract={'on' if use_llm else 'off'}（环境配置 {settings.kg_llm_extract}）")
    stats = kg.build_all(use_llm=use_llm)
    report: dict = {"build": stats, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    if "--summaries" in sys.argv:
        # 同步补生成（服务里这一步由构建成功后的回调在后台做；CLI 的 build_all 不跑回调）
        report["summaries"] = kg.summaries.summarize_pending()
    report["store"] = kg.store.stats()
    (Path(__file__).parent / "build_kg.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

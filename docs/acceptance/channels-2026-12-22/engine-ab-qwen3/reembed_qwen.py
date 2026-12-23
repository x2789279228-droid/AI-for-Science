# Qwen3-Embedding-8B 重嵌入口：进程级 env 覆盖 → backfill_embeddings --reembed（隔离副本）
import io
import os
import re
import runpy
import sys

env = {}
for line in io.open(r"D:\传智杯\scholar-agent\.env", encoding="utf-8"):
    m = re.match(r"^# ?EMBEDDING_(BASE_URL|API_KEY)=(.*)$", line.strip())
    if m:
        env["EMBEDDING_" + m.group(1)] = m.group(2).strip()
assert "EMBEDDING_BASE_URL" in env and "EMBEDDING_API_KEY" in env
os.environ["EMBEDDING_BASE_URL"] = env["EMBEDDING_BASE_URL"]
os.environ["EMBEDDING_API_KEY"] = env["EMBEDDING_API_KEY"]
os.environ["EMBEDDING_MODEL"] = "Qwen/Qwen3-Embedding-8B"
os.environ["SCHOLAR_DATA_DIR"] = r"D:\传智杯\_qwen3_trial\qwen\_isolated"
sys.argv = ["backfill_embeddings.py", "--reembed"]
runpy.run_path(r"D:\传智杯\scholar-agent\api\scripts\backfill_embeddings.py", run_name="__main__")

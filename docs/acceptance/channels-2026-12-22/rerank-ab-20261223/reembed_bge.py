# bge 轴重嵌入口：进程级 env 覆盖 → backfill_embeddings --reembed（bge 隔离副本）
import io
import os
import re
import runpy
import sys

env = {}
for line in io.open(r"D:\传智杯\scholar-agent\.env", encoding="utf-8"):
    m = re.match(r"^# ?EMBEDDING_(BASE_URL|API_KEY|MODEL)=(.*)$", line.strip())
    if m:
        env["EMBEDDING_" + m.group(1)] = m.group(2).strip()
assert env.get("EMBEDDING_MODEL") == "Pro/BAAI/bge-m3", env.get("EMBEDDING_MODEL")
for k in ("BASE_URL", "API_KEY", "MODEL"):
    os.environ[f"EMBEDDING_{k}"] = env[f"EMBEDDING_{k}"]
os.environ["SCHOLAR_DATA_DIR"] = r"D:\传智杯\_rr_trial\bge\_isolated"
sys.argv = ["backfill_embeddings.py", "--reembed"]
runpy.run_path(r"D:\传智杯\scholar-agent\api\scripts\backfill_embeddings.py", run_name="__main__")

# 引擎 A/B 的 A 侧：文本引擎临时切回方舟（取 .env 里的视觉引擎三项），其余配置不变。
# 必须在导入任何 app 模块之前改进程环境——config 在首次导入时读 env。
import io
import os
import re
import sys

API = r"D:\传智杯\scholar-agent\api"
vals = {}
for line in io.open(r"D:\传智杯\scholar-agent\.env", encoding="utf-8"):
    m = re.match(r"^(VISION_EMBEDDING_(?:BASE_URL|API_KEY|MODEL))=(.*)$", line.strip())
    if m:
        vals[m.group(1)] = m.group(2).strip()
assert set(vals) == {"VISION_EMBEDDING_BASE_URL", "VISION_EMBEDDING_API_KEY", "VISION_EMBEDDING_MODEL"}
for k in ("BASE_URL", "API_KEY", "MODEL"):
    os.environ[f"EMBEDDING_{k}"] = vals[f"VISION_EMBEDDING_{k}"]
sys.path.insert(0, API)
sys.path.insert(0, API + r"\scripts")
import eval_channels_ab as ab  # noqa: E402

sys.argv = ["eval_channels_ab.py", "--data-dir", r"D:\传智杯\scholar-agent\data-real",
            "--tag", "ark", "--out", r"D:\传智杯\_bge_engine\ab_a"]
sys.exit(ab.main())

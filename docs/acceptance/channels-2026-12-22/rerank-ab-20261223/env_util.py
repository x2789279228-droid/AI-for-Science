# 共享：.env 解析 + 进程级 env 覆盖（轴 × 重排器）
import io
import os
import re


def load_env():
    env = {}
    for line in io.open(r"D:/传智杯/scholar-agent/.env", encoding="utf-8"):
        m = re.match(r"^# ?(EMBEDDING|RERANK)_(BASE_URL|API_KEY|MODEL)=(.*)$", line.strip())
        if m:
            env[f"{m.group(1)}_{m.group(2)}"] = m.group(3).strip()
        m = re.match(r"^(RERANK_(?:BASE_URL|API_KEY|MODEL))=(.*)$", line.strip())   # 生效行（zhipu 基线）
        if m:
            env[m.group(1)] = m.group(2).strip()
        m = re.match(r"^(VISION_EMBEDDING_(?:BASE_URL|API_KEY|MODEL))=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2).strip()
    return env


def set_axis(env, axis):
    """嵌入轴：ark = .env 生效行 + 视觉三项；bge = 注释块里的硅基流动三项。"""
    assert axis in ("ark", "bge")
    if axis == "ark":
        for k in ("BASE_URL", "API_KEY", "MODEL"):
            os.environ[f"EMBEDDING_{k}"] = env[f"VISION_EMBEDDING_{k}"]
    else:
        for k in ("BASE_URL", "API_KEY", "MODEL"):
            os.environ[f"EMBEDDING_{k}"] = env[f"EMBEDDING_{k}"]


RRS = {
    "zhipu": lambda env: (env["RERANK_BASE_URL"], env["RERANK_API_KEY"], env["RERANK_MODEL"]),
    "bge": lambda env: ("https://api.siliconflow.cn/v1", env["EMBEDDING_API_KEY"], "BAAI/bge-reranker-v2-m3"),
    "probge": lambda env: ("https://api.siliconflow.cn/v1", env["EMBEDDING_API_KEY"], "Pro/BAAI/bge-reranker-v2-m3"),
    "qwen8": lambda env: ("https://api.siliconflow.cn/v1", env["EMBEDDING_API_KEY"], "Qwen/Qwen3-Reranker-8B"),
}


def set_reranker(env, rr):
    base, key, model = RRS[rr](env)
    os.environ["RERANK_BASE_URL"] = base
    os.environ["RERANK_API_KEY"] = key
    os.environ["RERANK_MODEL"] = model

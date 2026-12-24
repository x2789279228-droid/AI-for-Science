"""V1 校验总线：统一「产物 → 论断 → 证据 → 清单 → 落库」的入口。

总线**只包装** rag/verify.py 的四层流水（verify_claims 原签名不动——它是 4 个
调用点与大量测试的契约）；不新增校验语义、不新增 LLM 调用（复用 llm_claims +
verify_claims 各一次，与直调完全一致）。

迁移顺序（方针 V1 步骤 5）：responder → survey/future/kg → copilot → translate
→ briefing；每迁一个调用点，旧行为必须逐字节可复现（legacy/off 档）。
"""
from __future__ import annotations

import time
import uuid

from ..rag.answering import llm_claims
from ..rag.verify import verify_claims
from .manifest import build_manifest, manifest_fingerprint
from .models import ARTIFACT_TYPES, VerificationResult


def verify_artifact(artifact_type: str, text: str, hits: list[dict], *,
                    paper_ids: list[str] | None = None, model: str = "",
                    prompt_version: str = "",
                    timings: dict | None = None) -> VerificationResult:
    """产物校验：llm_claims + verify_claims（与调用点直调完全一致的组合）。

    timings 传 verify_claims 的分阶段计时字典；总线额外填 timings["claims"]
    = llm_claims 段毫秒（responder 校验链计时卡沿用旧口径）。verify_claims
    原签名不动——它是 4 个调用点与大量测试的契约，总线只包装（V1 注意事项）。
    artifact_type ∈ ARTIFACT_TYPES（未知类型拒绝——取值域是契约的一部分）；
    manifest 在 seal_artifact 时构建（调用点要在 seal 前补块级锚点精化时，
    E# → 稳定块映射才完整）。"""
    if artifact_type not in ARTIFACT_TYPES:
        raise ValueError(f"未知产物类型：{artifact_type}（取值域 {ARTIFACT_TYPES}）")
    _t = time.monotonic()
    claims, eid_map = llm_claims(text, hits)
    if timings is not None:
        timings["claims"] = int((time.monotonic() - _t) * 1000)
    claims, guardrails = verify_claims(claims, eid_map, timings=timings)
    return VerificationResult(artifact_type=artifact_type, claims=claims,
                              guardrails=guardrails, eid_map=eid_map)


def seal_artifact(res: VerificationResult, *, text: str,
                  eid_map: dict[int, dict] | None = None, thread_id: str = "",
                  paper_ids: list[str] | None = None, model: str = "",
                  prompt_version: str = "", extra: dict | None = None,
                  record: bool = True, eval_run: bool = False) -> str:
    """构建 manifest 并落库（record=False 只构建不写——评测/重放路径用）。

    返回 artifact_id（art_ 前缀）；manifest 确定性构建（无时间戳），
    artifacts.created_at 是落库事实，不进 manifest。"""
    m = build_manifest(res.artifact_type, text, res.claims, res.guardrails,
                       eid_map if eid_map is not None else res.eid_map,
                       paper_ids=paper_ids, model=model,
                       prompt_version=prompt_version, extra=extra)
    res.manifest = m
    artifact_id = f"art_{uuid.uuid4().hex[:12]}"
    res.artifact_id = artifact_id
    if record:
        with_record(artifact_id, res, thread_id=thread_id)
        persist_claims(res, thread_id=thread_id, paper_ids=paper_ids or [],
                       artifact_id=artifact_id, eval_run=eval_run)
    return artifact_id


def persist_claims(res: VerificationResult, *, thread_id: str,
                   paper_ids: list[str], artifact_id: str,
                   eval_run: bool = False) -> None:
    """V2 hook：answer 产物校验完成后把 claims 沉淀进图谱（开关关/失败静默——
    图谱挂了不能把回答带崩）。只接 answer 且有 thread_id 的真实回答（F5：评测跑批
    以显式 eval_run=True 标出，不入图——不靠 thread_id 前缀判断）；EDGAR 式只读，
    不影响检索通道。"""
    try:
        from ..config import settings
        if eval_run:
            return
        if not (settings.claims_graph and res.artifact_type == "answer"
                and thread_id):
            return
        from ..rag.claims.store import upsert_claims
        upsert_claims(res.claims, thread_id=thread_id, paper_ids=paper_ids,
                      artifact_id=artifact_id)
    except Exception as e:  # noqa: BLE001 —— 沉淀失败只少一行图数据，不阻断交付
        from ..log import logger
        logger.debug(f"claims 图谱沉淀跳过: {type(e).__name__}: {e}", module="claims")


def with_record(artifact_id: str, res: VerificationResult,
                thread_id: str = "") -> None:
    """artifacts 表写一行（db.tx()；manifest 存 JSON 文本 + 指纹列）。

    写入失败不抛——总线挂了不能把回答一起带崩（guardrail 如实记录），
    由调用方决定是否补记；这里选择「失败静默 + 返回值None」的替代方案：
    异常上抛但 verify/answer 主路径以 try 包住迁移点。"""
    import json

    from .. import db
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO artifacts(id, type, thread_id, text_hash, claims_json, "
            "guardrails_json, manifest_json, manifest_sha256, model, prompt_version, "
            "paper_ids_json, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (artifact_id, res.artifact_type, thread_id or "",
             res.manifest.get("text_sha256", ""),
             json.dumps(res.claims, ensure_ascii=False),
             json.dumps(res.guardrails, ensure_ascii=False),
             json.dumps(res.manifest, ensure_ascii=False),
             manifest_fingerprint(res.manifest),
             res.manifest.get("model", ""),
             res.manifest.get("prompt_version", ""),
             json.dumps(res.manifest.get("paper_ids", []), ensure_ascii=False),
             time.time()))


def artifact_manifest(artifact_id: str) -> dict | None:
    """读回 manifest（GET /api/artifacts/{id}/manifest 的数据源）。

    存储值与指纹一并返回校验所需字段；行不存在 → None（404 语义）。"""
    import json

    from .. import db
    rows = db.query("SELECT * FROM artifacts WHERE id = ?", (artifact_id,))
    if not rows:
        return None
    row = rows[0]
    manifest = json.loads(row["manifest_json"])
    return {
        "artifact_id": row["id"],
        "artifact_type": row["type"],
        "thread_id": row["thread_id"],
        "created_at": row["created_at"],
        "model": row["model"],
        "prompt_version": row["prompt_version"],
        "manifest_sha256": row["manifest_sha256"],
        "manifest_fingerprint_now": manifest_fingerprint(manifest),
        **manifest,
    }

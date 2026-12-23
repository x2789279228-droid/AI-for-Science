"""V1 校验总线数据契约：ClaimContract 与 VerificationResult。

总线不发明新的校验语义——claims 的判定仍由 rag/verify.py 四层流水产出；
这里只把「产物 → 论断 → 证据」的形状固定下来（纵向拓展方针 V1 步骤 1）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

# 论断终态（verify.py 三态 + absent 诚实缺失态；超集兼容历史三态口径）
CLAIM_STATUSES = ("supported", "needs_check", "unsupported", "absent")

# 产物类型（manifest 与 artifacts.type 的取值域；轻量契约类产物走各自的
# 引用形态——翻译/记忆简报不硬套 claim 结构，方针 V1 注意事项）
ARTIFACT_TYPES = ("answer", "survey", "writing_section", "translation",
                  "memory_brief", "community_summary", "future_check")


@dataclass
class ClaimContract:
    """一条论断的总线侧视图：verify.py 字典 + 产物归属。

    support 元素保持 verify.py 的键（eid/quote/page/section_path/chunk_id，
    可选 block_id/block_ids/bbox）——不复制、不改名，前端与评测两侧零迁移。"""
    claim_id: str
    text: str
    support: list[dict]
    status: str
    quote_status: str = ""
    semantic_status: str = ""
    claim_kind: str = ""
    artifact_id: str = ""

    @classmethod
    def from_claim(cls, raw: dict, index: int, artifact_id: str) -> ClaimContract:
        return cls(
            claim_id=f"{artifact_id}#{index + 1}",
            text=str(raw.get("text") or ""),
            support=list(raw.get("support") or []),
            status=str(raw.get("status") or "unsupported"),
            quote_status=str(raw.get("quote_status") or ""),
            semantic_status=str(raw.get("semantic_status") or ""),
            claim_kind=str(raw.get("claim_kind") or ""),
            artifact_id=artifact_id)


@dataclass
class VerificationResult:
    """一次产物校验的总线产出：claims + guardrails + manifest（manifest 可后置）。

    eid_map 保留在结果上（本次回答内的 E# → 块字段），seal_artifact 构建
    manifest 时用它把 E# 映射到稳定 chunk_id——E# 不能进 manifest 的键（V1 注意事项）。"""
    artifact_type: str
    claims: list[dict]
    guardrails: list[str]
    eid_map: dict[int, dict]
    manifest: dict = field(default_factory=dict)
    artifact_id: str = ""

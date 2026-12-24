"""V2 论断级证据图谱：问答 claims 的沉淀、去重、关系与查询。

设计约束（纵向拓展方针 V2 注意事项）：
- **不进检索**：claim 图只做展示/审计/冲突分析——实体图通道四次 A/B 不过线的教训；
- 稳定 ID：id = sha1(text_norm + scope + polarity)[:12]（否定句绝不并入正句）；
- 近似合并（改述）走 claim_aliases 账本可追溯；embedding 口径待金标校准后启用
  （先用 difflib near≥0.90 同极性合并，method=near0.90 如实标记）；
- 关系先规则（同主体同指标+数值不一致→contradicts 候选），LLM 分类默认关
  （relation_source 如实标 rule）；只对「同论文池」的 claim 对做关系判定控成本。
"""
from .extract import claim_id_for, extract_numbers, normalize_claim_text, polarity_of
from .query import claim_detail, list_claims, list_conflicts
from .store import upsert_claims

__all__ = [
           "claim_detail",
           "claim_id_for",
           "extract_numbers",
           "list_claims",
           "list_conflicts",
           "normalize_claim_text",
           "polarity_of",
           "upsert_claims",
]

# V2 · 论断级证据图谱 —— 骨架落地（2026-12-24）

纵向拓展方针 V2 的本轮增量：图谱存储/抽取/去重/规则关系/查询 + 总线沉淀 hook +
API + 种子金标评测。**前端论断图视图、LLM 关系分类档、embedding 去重金标校准、
100 条抽取金标标注轮未做**（见缺口，如实登记）。

## 1. 落地内容

| 件 | 内容 | 文件 |
|---|---|---|
| 存储 | claims / claim_evidence / claim_edges / claim_aliases 四表（稳定 ID、evidence 落 chunk_id、关系 UNIQUE 防重、alias 账本可追溯） | `app/db/schema.py` |
| 抽取归一 | text_norm（全角/标点/空白剥除）、polarity（否定词表）、确定性 ID=sha1(text_norm\|scope\|polarity)——**否定句绝不并入正句** | `app/rag/claims/extract.py` |
| 近似合并 | **embedding cosine ≥0.90 优先**（CJK 语序改述字符 difflib 抓不住，实测 0.686），引擎不可用退 difflib 保守档；合并走 claim_aliases（method=near0.90）可追溯 | `app/rag/claims/store.py` |
| 关系 | 规则口径：数值剥除相似度 ≥0.8 + 数值集合不同 → contradicts；≥0.9 + 数值相同 → replicates；**extends/supports 留给 LLM 档（未启用不产出假关系）**，relation_source=rule 如实标 | `app/rag/claims/relations.py` |
| 沉淀 hook | V1 总线 seal 后 `persist_claims`：只接 answer 产物且 thread_id 非空（评测跑批/骨架产物不入图）；开关 `CLAIMS_GRAPH`（默认开）；失败静默降级不阻断交付 | `app/verification/bus.py` + `app/config.py` |
| 查询 | 节点详情（证据+边+alias）/清单（paper_id/q 过滤）/冲突面 | `app/rag/claims/query.py` |
| API | `GET /api/claims/{id}`（404 语义）、`GET /api/claims`、`GET /api/claims/conflicts`（只读；**不进检索通道**） | `app/api_routes/claims_routes.py` |
| 种子金标 | 59 条论断 entailment 三类标（V5 双评：GLM 标注 + doubao 判卷，如实标「模型标注非人工」） | `api/scripts/goldset_claims.json` |
| 评测器 | 离线增量口径（0 次 LLM）：极性 sanity / ID 确定性 / 否定不合并 / 规则关系探针 | `api/scripts/eval_claims.py` |

## 2. 数字（脚本产物）

- 单测 9 例（归一化/极性/否定不合并/ID 确定性/冲突规则/三改述一节点三证据/跨轮
  exact 去重/absent 落库）全过；总线回归 13 passed。
- eval_claims：缺失声明极性 13/13 判 negative；ID 确定性 ✓、否定不合并 ✓；
  规则关系探针 2/3——**语序改述 replicates 未达 0.90（规则口径已知局限）**，
  该对正是 LLM 关系分类档的目标场景（未启用不硬凑）。
- 金样再生并核对：config +claims_graph、ddl +4 表 6 索引、routes +3 端点、
  openapi 同步、import_surface +rag.claims 面。

## 3. 已知缺口（不冒充，如实登记）

1. **方案核心验收「抽取 P/R ≥0.85/0.80（100 条金标）」未做**：需要「答案→人工
   论断集」标注轮；现 59 条是 entailment 双评种子，不做假数字。
2. **去重精度 ≥0.95 未测**：embedding 档金标校准待真实回答沉淀后跑。
3. **关系 macro-F1 ≥0.70 未测**：LLM 关系分类档未启用（成本控制，规则先行）。
4. **前端论断图视图未做**：API 已就位，视图与抽屉下一轮（e2e 相应顺延）。
5. **1 万 claim 查询 p95 ≤300ms 未压测**：索引已建（paper_id/last_seen、hash、
   chunk_id），压测待数据量积累。
6. 时间/版本字段：valid_from/valid_to 未加（旧版本结论不自动覆盖当前靠
   paper 版本号在 evidence.paper_id 侧区分），待冲突分析真实使用时补。

## 4. 过程事故记录（2026-12-24）

- **测试污染（本轮最大教训）**：test_claims_graph 的隔离助手直接赋值
  `db.DB_PATH`/`_rt._local` 不恢复——该文件按字母序在套件 15% 处运行后，
  同进程后续所有依赖默认库的测试继承被删的临时路径 → 全量套件 59 失败/9 错误
  （首轮误判为并发干扰，干净重跑复现 59 失败才定位）。修复：改标准 monkeypatch
  fixture（自动恢复）+ 补路由遮蔽回归测试（/conflicts 被 /{claim_id} 吃掉，
  FastAPI 注册序匹配）。两次事故均为测试自身，产品代码零回归。

## 5. 复现

```bash
cd api
python -m pytest tests/test_claims_graph.py tests/test_verification_bus.py -q
python scripts/eval_claims.py
# 3 条 API（服务起来后）：
#   curl localhost:8100/api/claims?paper_id=p_5e84333e8e1d
#   curl localhost:8100/api/claims/conflicts
#   curl localhost:8100/api/claims/clm_xxx
```

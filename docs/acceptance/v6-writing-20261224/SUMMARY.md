# V6 · 长文可验证写作 —— 后端流水落地（2026-12-24）

纵向拓展方针 V6 的本轮增量：writing_plan（提纲确认制）→ draft_verified_sections
（[E#] 生成 → V1 总线校验 → 未支持句定向改写）→ 跨节一致性标记 → 断点续跑（幂等）。
**前端提纲编辑/覆盖卡、10 任务评测集（eval_writing.py）、独立判卷未支持率金标、
DOCX 导出决策未做**（缺口如实登记；旧 POST /writing 一次性框架路径原样保留）。

## 1. 落地内容

| 件 | 内容 | 文件 |
|---|---|---|
| 计划 | `writing_plan`：LLM 视角+每节子问题（严格 JSON WritingPlanSpec）→ 逐问题 hybrid_search → 证据池 chunk_id 去重（每节 ≤8，llm_claims 6000 字截断口径）；LLM 失败回退规则计划如实记 guardrail；**提纲落库 status=planned 不起草** | `app/agents/copilot.py` + `llm/schemas.py` |
| 校验起草 | `draft_verified_sections`：分节 [E#] 生成 → `_sanitize_section`（[R#] 白名单不被破坏）→ **V1 总线同一条 llm_claims→verify_claims 流水** → 未支持句定向改写（只动未支持句，1-2 轮收敛即停，轮数/形状异常如实记 guardrail）→ 每节 claims/coverage 落库 | 同上 |
| 跨节 | `check_cross_section`：重复论断（相似 ≥0.9）与数值冲突（V2 rule_relation），**只标记不合并**（guardrail cross_section_marks:n） | 同上 |
| 续跑 | resume：sections 列 status=done 的节**字节不变、0 次 LLM**；计划（questions/evidence）存 steps 列——draft 覆写 sections 后计划仍可恢复（首轮踩坑已修） | `copilot_routes.py` |
| 迁移 | writing_drafts +status/steps/topic/claims_json/coverage_json/prompt_version/model/updated_at（幂等 ALTER，旧行 status 缺省 done 零变化） | `app/db/migrations.py` |
| 路由 | POST /writing/plan（planned）、GET /writing/{id}、POST /writing/{id}/draft（409 非 planned）、POST /writing/{id}/resume（SSE 分节进度→final） | `copilot_routes.py` |

## 2. 测试（5 例，0 次 LLM 桩）

- `test_rewrite_only_unsupported_and_converge`：未支持句被定向改写替换、改写收敛
  不加轮（rewrite=1, draft=1）、coverage.unsupported_n=0；
- `test_sanitize_still_enforced`：V6 流水不破坏 [R#] 消毒（编造 R99 剔除+guardrail）；
- `test_resume_byte_identical`（单测+API 两级）：已完成节字节不变、只补未完成节
  （draft=1）、落库 status/steps/claims_json 正确；
- `test_plan_route_persists_planned`：计划阶段 0 次起草 LLM、status=planned。

## 3. 已知缺口（不冒充，逐条登记）

1. **前端未做**：提纲编辑（勾选/改标题）→确认后起草的交互、每节 ClaimTrace、
   覆盖卡、导出 MD/HTML——API 就位，UI 下轮（方案 V6 步骤 6）；
2. **eval_writing.py + 10 任务评测集未建**：独立判卷未支持率 ≤0.10、引用覆盖
   ≥0.90、篇幅 ±20% 等验收线待评测集跑真值；
3. **人工看 3 份产出**（结构/连贯/有据/有用 ≥3/5）未做；
4. DOCX 导出依赖决策：**未引入**（方案明确先决策不默认加）；
5. 逐节 ≤30s / 整篇 ≤5min / 每节 ≤3 次 LLM 的延迟预算未实测（待真跑）；
6. V1 总线的 artifacts 行：writing_section 产物已可通过 verify_artifact 落
   artifacts（类型已在取值域），分节循环内未逐节 seal（成本权衡：每节 1 行×6 节，
   待与前端 ClaimTrace 一起决策）。

## 4. 复现

```bash
cd api
python -m pytest tests/test_copilot_verify.py tests/test_writing_resume.py -q
# API 流（服务起来后）：
#   POST /api/copilot/writing/plan        {idea, paper_ids}  → draft_id (planned)
#   GET  /api/copilot/writing/{id}        → 计划/状态读回
#   POST /api/copilot/writing/{id}/draft  → SSE 分节起草
#   POST /api/copilot/writing/{id}/resume → SSE 断点续跑
```

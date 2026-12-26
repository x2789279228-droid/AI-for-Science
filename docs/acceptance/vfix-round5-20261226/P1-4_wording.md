# P1-4 校验能力口径统一 · 改动对照

> 生成时间：2026-12-26 · 基线 `main @ 12655ffc`
> 统一口径：入库前做证据充分性校验；引用格式非法时回环重生成；生成后逐论断标注四态，未支持与需核对只标注、不自动重写；graph 走参考文献元数据，不做论断校验。可验证写作（V6）另有"未支持句定向改写"。

| 位置 | 改前 | 改后 | 说明 |
|---|---|---|---|
| `README.md:90` | L1-L4 Claim-Citation 校验；ClaimTrace 四态 | L1-L4 Claim-Citation 校验（标注式，不回写）；ClaimTrace 四态 | 明确 claim 校验只标注 |
| `README.md:122` | ④ **Claim-Citation 校验器**：L1…L4… | ④ **Claim-Citation 校验器（标注式，不回写）**：L1…L4…；claim 不过不放回重写，只标注状态 | 防止被读成自动重写 |
| `README.md:131` | `MEMORY_CONFLICT_DETECT`（默认关）；LLM 语义档未启用 | `MEMORY_CONFLICT_DETECT`（默认开）；`MEMORY_CONFLICT_LLM` 默认关（置 1 启用，带记忆回答多 1 次调用） | 代码默认值按性能优先回退为关，与 README 对齐；`api/app/config.py`、`.env.example`、`docs/api.md`、config 金样同步 |
| `README.md:139` | 前端 v5「月面设计系统」（…分支 redesign/v5-moon，未提交） | …（2026-12-05 落地，已并入 main） | 9cdd3af5 已在 main |
| `README.md:279` | 社区摘要走现有抗幻觉链（`[E#]` 强制引用 + claim 校验） | …（`[E#]` 强制引用 + 逐论断标注校验，标注式不回写） | 社区摘要后验标注确实执行，但不回写 |
| `docs/架构图.md:143-144` | 强制 [E#] 引用生成 → Claim-Citation 校验 | 强制 [E#] 引用生成 → `Note over G: 回环只由 ③ 触发，④ 只标注` → Claim-Citation 校验（标注式，不回写） | 时序图明确回环触发条件 |
| `docs/落地架构说明.md:36` | …→L1-L4 Claim 校验，judge 双 κ 校准 | …→L1-L4 Claim 校验，标注式不回写；引用格式非法才回环重生成 | 去掉与"人工标注 0 条"矛盾的 judge 双 κ 表述 |
| `web/components/chat/TracePanel.tsx:265` | `Verifier 打回` | `证据不足→补检索` | Verifier 只判证据充分性 |
| `web/components/graph/InsightCards.tsx:4,84,91` | 社区综述（论断校验）/ 逐论断经 ClaimTrace 校验 / 论断校验（n 条） | 社区综述（论断标注，标注式不回写）/ 逐论断经 ClaimTrace 标注（不回写）/ 论断标注（n 条，仅标注不回写） | 社区摘要确有后验 verify_claims（只标注），按事实写"标注" |
| `web/features/graph/useGraphInsights.ts:55,67` | 逐论断经 ClaimTrace 校验 / n 条论断已校验 | 逐论断经 ClaimTrace 标注（不回写）/ n 条论断已标注 | 同上，去掉"已校验"暗示 |
| `web/lib/api/insights.ts:74` | 社区综述 SSE（…经 ClaimTrace 校验） | 社区综述 SSE（…经 ClaimTrace 标注，标注式不回写） | 注释口径 |
| `web/app/graph/page.tsx:7` | …[E#] 锚点 + ClaimTrace 校验… | …[E#] 锚点 + ClaimTrace 标注… | 注释口径 |

## 未改动但已核对

- `README.md:127` 写作节徽标文字「已校验」不改（`web/e2e/vertical.spec.ts:299` 断言了它）；`/copilot` 写作页同时显示 `coverageLine`（`支持 n / 未支持 n / 待核对 n（共 n 条论断）`），tooltip 说明本节论断覆盖来自 V1 总线。
- V6 可验证写作内部确有"未支持句定向改写 1-2 轮"（见 `README.md:128`），与本统一口径不冲突。
- graph agent 问答路径：`verifier._check_sufficiency` 对 `agent == "graph"` 直接返回 True；responder graph 分支 `finish(answer, [], …)` 不带 claims。文档/界面不再把这个路径描述成 claim 校验。

# V1 · 校验总线 + 证据清单 —— 骨架落地 + 4/5 调用点迁移（2026-12-24）

纵向拓展方针 V1 的本轮增量：总线骨架（契约/清单/落库/导出）+ responder /
survey / future / kg 四个调用点接入。**copilot / translate / briefing 未迁**
（轻量契约待做，见缺口）。

## 1. 落地内容

| 件 | 内容 | 文件 |
|---|---|---|
| 契约 | ClaimContract / VerificationResult / ARTIFACT_TYPES（7 类） | `app/verification/models.py` |
| 总线 | `verify_artifact`（包装 llm_claims+verify_claims，**不重写、不新增 LLM 调用**）+ `seal_artifact`（manifest 落库）+ `artifact_manifest`（读回） | `app/verification/bus.py` |
| 清单 | 确定性 manifest：归一化 SHA256、键排序、无时间戳、截断如实标、E#→chunk_id 映射、指纹（防篡改） | `app/verification/manifest.py` |
| 落库 | `artifacts` 表（12 列 + 2 索引；manifest 全文 + claims/guardrails 冗余审计列） | `app/db/schema.py` |
| 开关 | `VERIFICATION_MANIFEST=1`（默认开；关=旧行为逐字节复现：不写行、final 无 artifact_id） | `app/config.py` |
| 导出 | `GET /api/artifacts/{id}/manifest`（404 语义；指纹一并返回） | `app/api_routes/artifact_routes.py` |
| final 超集 | `artifact_id` 字段（旧字段全保留） | `responder.py` + `runner.py` |
| 前端 | 「导出证据清单」徽标（final 元信息行，下载 `{artifact_id}.evidence.json`） | `web/components/chat/AnswerParts.tsx` |

## 2. 调用点迁移（方针顺序 responder → survey/future/kg → copilot/translate/briefing）

- **responder.py**：llm_claims+verify_claims 对 → `verify_artifact()`（同一组合，
  校验链计时卡口径不变：bus 单独填 timings["claims"]=llm_claims 段）；锚点精化与
  claim_kind 定稿后 `seal_artifact`（E#→稳定块映射才完整）；final 带 artifact_id。
- **survey.py / future.py / kg/summaries.py**：保留各自 llm_claims_safe+verify_claims
  原路径（契约不破坏），校验后经总线 seal（survey 每小节一条；future_check /
  community_summary 各一条）；失败只记 `artifact_seal_failed` guardrail，不阻断交付。
- **copilot.py / translate.py / memory/briefing.py 未迁**：方针明确「翻译/记忆简报
  不一定有 [E#] 论断，给轻量契约（保真标志 / M# 引用），不要硬套 claim 结构」——
  留待下轮按轻量契约接入。

## 3. 验收对照（方针 V1 验收标准）

| 条 | 状态 |
|---|---|
| 5 类产物都有 artifacts 行 | ⚠️ 部分：answer/survey/future_check/community_summary 4 类已接；writing_section/translation/memory_brief 待 V6/V9/记忆轻量契约（架构已就位，seal 一行即接） |
| manifest 重放 hash 一致 | ✅ 单测覆盖：同输入逐字节相等（含 paper_ids 键序扰动）；`manifest_fingerprint` 入库可校验 |
| 每条 claim 有 support 或 status∈{unsupported,absent} | ✅ manifest._claims_view 如实落空 support |
| support 解析到 chunk/block/page | ✅ 单测：chunk_id/block_id/page 均入 manifest；E# 仅作索引键不作身份 |
| 门禁不劣化 | ✅ 校验流水未动（verify_claims 原签名/原实现）；全量 pytest 451s：**1369 passed / 4 skipped / 0 failed**（含契约 11 项） |
| 总线不新增 LLM 调用 | ✅ 单测断言 llm_claims/verify_claims 各恰 1 次 |
| pytest/ruff/tsc/vitest 绿 + 金样更新 | ✅ ruff 0 错；tsc 0 错；vitest 234 绿；金样 GOLDEN_REGEN=1 再生并人工 diff（config+1 开关、routes+1 端点、ddl+artifacts 表、openapi+1 path、import_surface+app.verification{,.manifest}） |

## 4. 已知缺口

1. copilot/translate/briefing 三类产物未接（轻量契约，见上）。
2. 「随机抽 20 个产物重算 SHA256 100% 一致」的全量抽验待真实回答积累后做
   （e2e 建议下一轮与 V6 一起跑）。
3. e2e（Playwright）未在本轮跑——前端只加了一个徽标按钮，vitest/tsc 已覆盖类型
   与组件层；完整 e2e 随阶段 D 收口统一跑。

## 5. 复现

```bash
cd api
python -m pytest tests/test_verification_bus.py tests/test_artifact_manifest.py -q
python -m pytest tests/ -q          # 全量：1369 passed / 4 skipped / 0 failed（2026-12-24）
cd ../web && npx tsc --noEmit && npx vitest run   # 234 passed
```

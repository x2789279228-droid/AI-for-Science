# Round2 验收报告

- 时间：2026-12-21 02:26:41
- 仓库：`D:\传智杯\scholar-agent`
- 命令：`scripts/accept_round.py --suite serial-all`

## 结果

| 步骤 | 结果 | 说明 |
|---|---|---|
| git 工作区 | **WARN** | 3 项未提交（--strict-git 时为 FAIL） |
| git 已推送 | **WARN** | 0	108 |
| HEAD 有验收 tag | **SKIP** | 未打 tag（建议验收后 git tag v0.5.0） |
| Dockerfile 含 uv.lock | **PASS** | ok |
| .gitignore 覆盖测试临时目录 | **PASS** | _prs_* |
| .env 未被跟踪 | **PASS** | ok |
| ruff 静态检查 | **PASS** | All checks passed |
| pytest 全量+覆盖率 | **PASS** | 1122 passed / 0 failed（下限 1122） · 覆盖率 TOTAL 90%（门禁 85%） |
| P0 回归测试 | **PASS** | 8 条（下限 7）· test_p0_regressions.py:8 |
| web tsc --noEmit | **PASS** |  |
| web next lint | **PASS** |  |
| web vitest 单测 | **PASS** |  |
| web next build | **PASS** |  |
| web 对比度门禁（双主题） | **PASS** |  |
| Playwright e2e（E2E_STRICT=1） | **PASS** | 49 passed |
| 官方 3 用例（真素材 + 真引擎） | **PASS** | 汇总：3/3 PASS |
| 金标评测 fast（检索档） | **PASS** | 4/4 gates PASS（eval-fast 档） |

**总计：16 PASS / 0 FAIL / 1 SKIP**

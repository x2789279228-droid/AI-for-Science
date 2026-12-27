# 在途三提交的干净检出验证记录（2026-12-27）

门禁证据封存（[`../latest-verify/`](../latest-verify/summary.md)，2026-12-27 09:28:04）之后，当日中午又有三个提交入库：
`9fb25874`（api）、`f4d7feae`（web）、`d8495bdc`（docs + CI）。每个提交都在独立 worktree 的**干净检出**上跑过完整验证
（ruff → pytest 全量 → tsc → vitest → ESLint → 泄漏检查；复现步骤见测试报告 §十）。本目录是当时的原始记录（未改动），
补充 `latest-verify/` 之后的代码状态。

| 记录文件 | 被验证提交 | pytest | vitest | 其它 |
|---|---|---|---|---|
| `verify-inflight-api.json` / `.log` | `9fb25874` | 2660 passed · 0 failed · 0 errors · 14 skipped（313 s，6 进程） | 1047 passed | ruff / tsc / ESLint = 0；泄漏 0 |
| `verify-inflight-web.json` / `.log` | `f4d7feae` | 2660 passed · 0 failed · 0 errors · 14 skipped（334 s，6 进程） | 1181 passed | 同上 |
| `verify-inflight-docs-ci.json` / `.log`（并行首跑） | `d8495bdc` | 2659 passed · 1 failed（见下） | 1181 passed | 同上 |
| `verify-inflight-docs-ci-rerun.json` / `.log`（并行复跑） | `d8495bdc` | 2659 passed · 1 error（见下） | 1181 passed | 同上 |
| `verify-inflight-docs-ci-serial.log`（串行全量，**最终采用**） | `d8495bdc` | 2660 passed · 14 skipped · 445.78 s | —（同一提交的并行轮已跑） | 泄漏检查 ok |
| `inflight-build-summary.json` | 三个提交 | — | — | 构建摘要：文件数 27 / 27 / 12；完整验证墙钟 374 / 395 / 370 s；`verify_ok` true / true / false（第三组并行轮未过，改以串行全量为准） |

## 说明

1. **14 skipped 与封存口径 4 skipped 的差异**：干净检出没有 `data-real/`，依赖它的 10 条用例按设计跳过；
   两个口径的用例总数一致（2660 + 14 = 2670 + 4 = 2674）。
2. **两次并行异常如实保留，未修改代码、未修改测试**：
   - 首跑 1 条失败：`api/tests/test_tools44.py::test_sandbox_stdout_and_plot` 触到沙箱自带的 30 s 超时
     （当时机器同时运行 10 个文档子 agent 与 6 个 pytest 进程）；该用例单独运行约 3.3 s 通过（一次性复核，未单独入库）。
   - 复跑 1 条 error：`api/tests/test_memory_graph_tail.py` 的夹具在新建临时库上执行 `PRAGMA journal_mode=WAL` 报
     `database is locked`（并行负载下的偶发）。
   - 以**串行全量**结果为准；两项在串行全量复跑中均通过。两份异常记录与串行日志一并入库，不隐藏。
3. **未重跑项**：这三个提交没有重跑 Playwright e2e、金标评测与官方 3 用例，这三项仍以 `latest-verify/` 的封存证据为准
   （封存时的工作区状态见 `latest-verify/summary.md` 文件头）。
4. 本目录的记录由提交构建流程的 worktree 验证脚本生成（脚本未入库），不含密钥；
   JSON 里的 `node_modules: junction->main` 表示验证时前端依赖目录是指向主检出的目录联接，`lockfile` 与基线一致；
   日志里的绝对路径是当时 worktree 的本机路径，仅作过程记录。

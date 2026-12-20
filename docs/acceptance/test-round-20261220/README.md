# 单轮验收取证 · `accept_round.py --suite serial-all` 一次全 PASS

> 对应准出标准 #1「`accept_round.py --suite serial-all` 一次通过」。
> 本目录是两次尝试的完整轮次日志（`cp -p` 归档，保留原始时间戳）；**数字一律看各目录里 `summary.md` 的逐步表与日志，
> 本文件只做说明，不另抄结果表。** `summary.md` 末尾的「总计」行当时把 WARN 并进了 PASS（见第四节），以逐步表为准。

## 一、目录

| 位置 | 时间 | 内容 |
|---|---|---|
| `attempt-010337/` | 2026-12-21 01:03 → 02:26 | **第 2 次尝试（权威）：14 PASS / 0 FAIL / 2 WARN / 1 SKIP** |
| `attempt-233242/` | 2026-12-20 23:32 → 12-21 00:51 | 第 1 次尝试：13 PASS / 1 FAIL / 2 WARN / 1 SKIP——e2e 步因环境问题整步失败 |
| `e2e_confirm_localtmp_20261221.log` | 2026-12-21 00:5x | 修正后的全量 e2e 确认跑（与第 2 次整轮分开、先于整轮执行） |

每个 `attempt-*/` 内：`summary.md` / `summary.json`（逐步结果）、`pytest.log`（`-rA` + 覆盖率表）、
`e2e_strict.log`（list reporter）、`official_cases.log`（官方 3 用例全文）、`eval_fast.log` 与 `eval-fast/eval_gold.json`、
`web_*.log`（tsc / lint / vitest / build / contrast）、`ruff.log`、`git_*.log`（轮次开始时的工作区 / 推送状态 / tag / `.env` 未被跟踪）。

## 二、第 1 次为什么失败（如实）

e2e 步 46 条失败 / 3 条通过，错误完全一致：

```
browserType.launch: EPERM: operation not permitted, mkdtemp 'C:\Users\Admin\AppData\Local\Temp\playwright_chromiumdev_profile-XXXXXX'
```

Chromium 启动时要在系统临时目录里建 profile 目录，被本机拒绝——与 DEF-S5-4（本机部分子进程写系统临时目录会 EPERM / 挂起）
是同一类环境问题。其余步骤全部 PASS（pytest、web 五步、官方 3 用例、eval-fast，见 `attempt-233242/summary.md`）。

这个问题是瞬态的：失败后几分钟，同一条用例单独复跑能通过。**没有把它算作通过，也没有靠重试凑结果**——
处理办法是让 e2e 步不再依赖系统临时目录。

## 三、修正与验证顺序

1. `scripts/accept_round.py` 的 e2e 步给 Playwright 进程设 `TEMP` / `TMP` / `TMPDIR` = `<轮次目录>/tmp_e2e`（提交 2548d3d4）。
2. 先用单条用例确认中文路径下 Chromium 能启动。
3. 再用同样的环境把全量 49 条单独跑一遍：`e2e_confirm_localtmp_20261221.log`，末尾 `49 passed (6.2m)`。
4. 然后才跑第 2 次整轮。

## 四、第 2 次尝试的几点说明

- **SKIP 是「HEAD 有验收 tag」**：没打 tag，不适用，不是失败。
- **2 条 WARN 不计入 PASS / FAIL**：「git 工作区」3 项未提交（本目录当时尚未入库 + 负责人的 2 个未跟踪文件）；
  「git 已推送」0 / 108（分支按约定只在本地提交，不 push）。
- **运行条件**：机器空闲（启动时可用内存 49.7% / 31.3 GB，无其他测试进程），dev 栈（:8100 / :3003）在位。
- **轮次期间的工作区**：`app/`、`web/` 源码自 2548d3d4 起未变；轮次进行中只动过 `docs/` 与两个证据脚本
  （`scripts/test_evidence.py`、`scripts/build_test_report.py`，`accept_round.py` 不加载它们）。
- `summary.md` 的标题「Round2 验收报告」是脚本沿用的旧标题，与尝试次数无关。
- **`summary.md` 末尾的「总计」行多报了 PASS**：两次尝试的归档里分别写成「16 PASS / 0 FAIL / 1 SKIP」和「15 PASS / 1 FAIL / 1 SKIP」——脚本原先用「总步数 − FAIL − SKIP」当 PASS，把 2 条 WARN 也算了进去。按逐步表：第 2 次 14 PASS / 0 FAIL / 2 WARN / 1 SKIP，第 1 次 13 PASS / 1 FAIL / 2 WARN / 1 SKIP（各 17 步）。归档文件保持原样；`scripts/accept_round.py` 已改为 WARN 单列。
- pytest 的 4 条 skipped 在 `-rA` 日志里逐条列明，全部在 `tests/test_engine_smoke.py`
  （需 `SCHOLAR_ENGINE_TESTS=1` 才跑的密闭自证用例）。

## 五、复现

```bash
# 仓库根目录；约 80 分钟，需机器空闲
env -u PYTHONHOME -u PYTHONPATH api/.venv/Scripts/python.exe scripts/accept_round.py --suite serial-all
# 归档（保留时间戳）：scripts/runs/<轮次>/ 下除 tmp_e2e、tmp_cases、eval-fast/_isolated 外的文件
```

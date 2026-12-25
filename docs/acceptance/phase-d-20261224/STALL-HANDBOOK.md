# 全量门禁复算 · 挂起诊断与续跑手册（2026-12-24）

> 状态：全量 eval_gold 在 CORE-R 第 87 题附近确定性挂起（两轮同位置，日志零输出
> 74 分钟、进程存活 CPU 空闲）。py-spy 已装好，按本手册执行即可定位。

## 已排除
- HTTP 无超时：stream 180s / chat 120s / embed 120s 全覆盖（app/llm/client.py:292,452、
  indexing/embeddings.py:241）——不是「无超时黑hole」；
- 代码错误：无 traceback、无 SystemExit（首轮 2h9m 是后台任务硬上限截断，非崩溃）；
- 缓存失效：续跑 90 秒闪过 86 题（缓存命中正常）。

## 嫌疑（按可能性）
1. 线程/锁等待：db.tx() 写锁被某次未释放的事务占住（busy_timeout 30s 会报错，
   但若在应用层 signal/Event 上等待则无限）；httppool 连接池耗尽等待；
2. eval 自身循环：TestClient SSE 流在特定回答上不闭合（idle 超时未触发？）；
3. 特定题触发端点长尾（重试×3 × 180s 串行 ≈ 数分钟级，解释不了 74 分钟——
   除非多路调用嵌套）。

## 定位步骤（另一窗口收尾完成后执行）
```bash
cd api
# 1) 续跑（缓存命中会快速回到第 87 题附近）
./.venv/Scripts/python.exe -u scripts/eval_gold.py --profile full \
    --out ../docs/acceptance/phase-d-20261224 &
# 2) 日志停止增长后（tail -f run 日志确认），抓栈：
./.venv/Scripts/py-spy.exe dump --pid <eval 进程 PID>
# 3) 栈顶即挂起点——按模块归因：
#    app/db/_runtime.py tx → 写锁/事务问题
#    app/llm/*             → 端点调用（核对超时生效）
#    app/agents/runner.*   → SSE/队列闭合
#    scripts/eval_gold.*   → 评测循环自身
# 4) 连续 dump 3 次（间隔 10s）栈不变 = 真挂起；栈变化 = 慢循环。
```

## 处置预案
- 定位为单点 bug → 修复 + `tests/` 回归，再续跑；
- 定位为特定题数据触发 → `--only` 分批绕行该题，快照如实登记「1 题绕行」；
- 短期无法修复 → 全量轮改用 `--only` 分批（core_answer/core_retrieval/… 分次），
  各批产物合并对照（口径在 eval_gold 内一致）。

## 缓存与产物位置
- 隔离副本（含 answer_cache/translations 缓存）：`docs/acceptance/phase-d-20261224/_isolated/`
- 跑批日志：`phase-d-20261224_run.log`（首轮，GBK 乱码但结构可读）、`_run2.log`（续跑）
- 目标产物：`phase-d-20261224/eval_gold.json`（关注 compare_cell_quote ≥0.8 复算
  与 20 门禁零回归；结果出来后回填 SNAPSHOT.md「门禁复算」节）

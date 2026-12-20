# TC-07 · 写作 Copilot（CPL）

> 分册口径：无幻觉框架、CSV 可视化、中→英翻译、拓扑图四功能。评分点：AI4S 学术价值、功能闭环。

| 编号 | 名称 | 优先级 | 前置条件 | 步骤 | 预期结果 | 自动化锚点 | 最近结果 |
|---|---|---|---|---|---|---|---|
| TC-CPL-F001 | 无幻觉论文框架（References 白名单+配额） | P0 | 演示库 | ① 生成框架 | 框架仅引用库内文献；配额约束生效 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F002 | CSV→图表（table/line/bar/radar/scatter3d） | P0 | 合法 CSV | ① 上传 CSV ② 逐类型渲染 | 各类型 chart_spec 正确；Figure Caption 可回溯 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F003 | CSV 护栏（>5MB 拒绝 + 超列数） | P0 | 超限 CSV | ① 上传超限 CSV | 明确拒绝且提示限额，不崩溃 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F004 | CSV 空列/非数值容错 | P2 | 异常 CSV | ① 上传 | 如实报错；给出可修正提示 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F005 | 中→英学术翻译 | P1 | 中文段落 | ① 翻译 | 术语一致性；无漏段 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F006 | 拓扑图 DiagramSpec→Mermaid/DOT/TikZ | P1 | 图数据 | ① 逐格式导出 | 三格式语法有效；规则降级路径可用 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F007 | matplotlib sandbox 出图（PNG） | P2 | 合法 DiagramSpec | ① 触发沙箱渲染 | PNG 产出；沙箱无网络/文件越权 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-F008 | Copilot 四 Tab 页面 | P2 | /copilot | ① 逐 Tab 打开 | 四功能入口渲染正常 | e2e:pages.spec.ts（copilot 四 Tab） | 通过 2026-12-19（e2e 该 spec 5/5 passed） |
| TC-CPL-S001 | 沙箱代码执行防护 | P0 | 恶意 spec（os 调用） | ① 注入危险代码 | 沙箱拒绝执行非白名单调用 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-S002 | 上传 CSV 内容注入（公式注入） | P2 | 含 =cmd() 单元格 | ① 上传并导出 | 导出转义，不产生公式注入 | pytest:tests/test_fixparse_csv.py::test_formula_injection_still_escaped | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-R001 | LLM 失败时规则降级 | P1 | 打桩 LLM 500 | ① 触发框架/拓扑 | 规则降级产出（如实标注降级），不 500 | pytest:tests/test_copilot.py | 通过 2026-12-19（pytest 文件级 · 全量 1122 passed / 4 skipped / 0 failed） |
| TC-CPL-E001 | copilot_live 真模型验收 | P2 | 真 .env | ① 跑 copilot_live.py | 框架引用全部可回溯库内文献 | script:copilot_live.py | 未执行 |

## 锚点备注

- `test_copilot.py` 26 条覆盖四功能主路径；CSV/沙箱的负向分支在 P3-2 补强。

## 覆盖文件补充（反向追溯，勿删）

以下测试文件由本分册整体覆盖（用例行只列主干锚点）：

- vitest:features/copilot/__tests__/use-copilot.test.ts
- pytest:tests/test_routes_gaps.py（copilot 校验组）

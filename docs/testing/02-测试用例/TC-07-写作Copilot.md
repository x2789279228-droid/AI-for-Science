# TC-07 · 写作 Copilot（CPL）

> 分册口径：无幻觉框架、CSV 可视化、中→英翻译、拓扑图四功能。评分点：AI4S 学术价值、功能闭环。

| 编号 | 名称 | 优先级 | 前置条件 | 步骤 | 预期结果 | 自动化锚点 | 最近结果 |
|---|---|---|---|---|---|---|---|
| TC-CPL-F001 | 无幻觉论文框架（References 白名单+配额） | P0 | 演示库 | ① 生成框架 | 框架仅引用库内文献；配额约束生效 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F002 | CSV→图表（table/line/bar/radar/scatter3d） | P0 | 合法 CSV | ① 上传 CSV ② 逐类型渲染 | 各类型 chart_spec 正确；Figure Caption 可回溯 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F003 | CSV 护栏（>5MB 拒绝 + 超列数） | P0 | 超限 CSV | ① 上传超限 CSV | 明确拒绝且提示限额，不崩溃 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F004 | CSV 空列/非数值容错 | P2 | 异常 CSV | ① 上传 | 如实报错；给出可修正提示 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F005 | 中→英学术翻译 | P1 | 中文段落 | ① 翻译 | 术语一致性；无漏段 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F006 | 拓扑图 DiagramSpec→Mermaid/DOT/TikZ | P1 | 图数据 | ① 逐格式导出 | 三格式语法有效；规则降级路径可用 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F007 | matplotlib sandbox 出图（PNG） | P2 | 合法 DiagramSpec | ① 触发沙箱渲染 | PNG 产出；沙箱无网络/文件越权 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-F008 | Copilot 四 Tab 页面 | P2 | /copilot | ① 逐 Tab 打开 | 四功能入口渲染正常 | e2e:pages.spec.ts（copilot 四 Tab） | 通过 2026-12-27（e2e 该 spec 5/5 passed） |
| TC-CPL-S001 | 沙箱代码执行防护 | P0 | 恶意 spec（os 调用） | ① 注入危险代码 | 沙箱拒绝执行非白名单调用 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-S002 | 上传 CSV 内容注入（公式注入） | P2 | 含 =cmd() 单元格 | ① 上传并导出 | 导出转义，不产生公式注入 | pytest:tests/test_fixparse_csv.py::test_formula_injection_still_escaped | 通过 2026-12-27（pytest 逐条 · 1 passed） |
| TC-CPL-R001 | LLM 失败时规则降级 | P1 | 打桩 LLM 500 | ① 触发框架/拓扑 | 规则降级产出（如实标注降级），不 500 | pytest:tests/test_copilot.py | 通过 2026-12-27（pytest 逐条 · 26 passed） |
| TC-CPL-E001 | copilot_live 真模型验收 | P2 | 真 .env | ① 跑 copilot_live.py | 框架引用全部可回溯库内文献 | script:copilot_live.py | 通过 2026-12-21（copilot_live 断言 5 PASS / 0 FAIL · 章节数 6） |
| TC-CPL-F009 | Copilot 路由补尾（写作 SSE / plan / draft / resume 校验与持久化） | P1 | 进程内 TestClient | ① writing 流成功/错误 ② plan 校验与落库 ③ steps_for ④ draft/resume 错误码 | writing SSE 按 status→final→done 并发事件持久化，错误发 error+done；空 idea/paper_ids 拒绝；plan 落 planned 草稿并可回读，missing/坏 JSON 回落；steps_for 保留 pending 并标 done；draft/resume 缺或已完成给明确 HTTP 错误 | pytest:tests/test_copilot_routes_gaps.py | 通过 2026-12-27（pytest 逐条 · 22 passed） |
| TC-CPL-F010 | 写作 V6 断点续跑与并发租约（已完成节字节不变 / 409 / 租约过期 / target_words） | P1 | 进程内 + 隔离数据 | ① 续跑字节一致 ② 并发 409 ③ 过期租约可续 ④ target_words | resume 已完成节字节一致且不重复起草；并发起草返回 409；过期租约可续跑；target_words 落库并进入 prompt | pytest:tests/test_writing_resume.py | 通过 2026-12-27（pytest 逐条 · 6 passed） |
| TC-CPL-F011 | 写作校验（合并检查 / 未支持句定向改写 / 待核对清单与导出） | P1 | 打桩 LLM | ① 合并检查单次调用 ② 改写收敛与失败如实 ③ 待核对导出 | 合并检查单次调用；只改写未支持句并收敛（多轮后仍 pending 如实标记）；待核对列最近证据并出现在导出的 MD；target 缺失写 guardrail；检查失败如实 | pytest:tests/test_copilot_verify.py | 通过 2026-12-27（pytest 逐条 · 14 passed） |
| TC-CPL-F012 | 写作 Copilot 尾部（白名单键位 / 补引重试 / 框架与提纲解析 / 批量改写） | P2 | 打桩 LLM | ① whitelist 键位 ② 补引重试 ③ 框架/提纲解析 ④ 批量改写 | 文件级锚点（第二波进行中）：键位 DOI→arXiv→title_norm、白名单去重、补引重试降级、框架空白名单/进度/LLM 不可用、提纲解析与回退、批量改写进度与异常 | pytest:tests/test_copilot_tail.py | 通过 2026-12-27（pytest 逐条 · 16 passed） |
| TC-CPL-F013 | 写作 Copilot 前端 hook（use-writing-v6：planWriting / 起草 / 续跑 / 导出） | P2 | vitest | ① planWriting 守卫 ② 起草/续跑帧 ③ 导出与状态徽标 | 空 idea 或未选论文不发请求；status/final 帧落 plan 与 draft；resume 传参、error 复位 busy；无 draft 不导出，md 直出、html 转义并延迟回收；状态徽标与色调正确 | vitest:features/copilot/__tests__/use-writing-v6.test.ts | 通过 2026-12-27（vitest 全量 1181 passed / 0 failed） |
| TC-CPL-F014 | CSV 可视化尾部（编码探测 / 解析护栏 / 公式清洗 / 序列化预算 / 数据集存取） | P2 | 夹具 | ① 编码与方言 ② 解析与清洗 ③ 行预算与数据集 | 文件级锚点（第二波进行中）：UTF-8 BOM/GBK 探测与回退、方言嗅探、空表/重复表头/超宽截断/公式清洗、行预算截断仍为合法 JSON、store/load 往返、图表聚合 | pytest:tests/test_csv_viz_tail.py | 通过 2026-12-27（pytest 逐条 · 19 passed） |
| TC-CPL-F015 | Copilot 页面（copilot page：写作区与四功能 tab / 选文 / 生成与导出） | P3 | jsdom 渲染 | ① 默认写作区与四个 tab ② tab 切换 ③ 输入/选文/生成/导出与结果审计 | 页面渲染四功能区并把 tab 传给 `useCopilot`；写作区交互按契约 | vitest:app/__tests__/copilot-page.test.tsx | 通过 2026-12-27（vitest 全量 1181 passed / 0 failed） |

## 锚点备注

- `test_copilot.py` 26 条覆盖四功能主路径；CSV/沙箱的负向分支在 P3-2 补强。

## 覆盖文件补充（反向追溯，勿删）

以下测试文件由本分册整体覆盖（用例行只列主干锚点）：

- vitest:features/copilot/__tests__/use-copilot.test.ts
- pytest:tests/test_routes_gaps.py（copilot 校验组）

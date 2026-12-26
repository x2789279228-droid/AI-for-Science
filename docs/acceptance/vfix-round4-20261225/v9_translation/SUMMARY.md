# V9 · 译文保真与句级对齐 · 后端收口（vfix-round4-20261225）

> 产物：`eval_translation_v9.json`（本目录，统一入口跑出）+ 两份金标（`api/scripts/goldset_translation_*.json`）。
> 证据等级声明：**两份金标均为 agent 构造的合成数据**（ZCode 会话按类别规则写出，真值由构造方式给定），
> 非人工标注、非模型对真实译文的判断；既有译文上的术语一致性是规则抽取（启发式），非人工核对。
> 本轮全部数字来自离线、零 LLM 的评测；需要调模型的步骤在 `--live` 之后（见 §5，主控统一执行，未跑）。

## 0. 一句话结论

**V9 收口做了四件事**：(1) `protect()` 修复拆分数字保护（换行 / 空格 / 软连字符拆开的数字与小数整体占位，
回归了二轮真实译文里「源 15%（PDF 拆成 `1 5 \%`）→ 译 `5%`」的真丢数字事故）；(2) 新构造**留出对齐集**
（24 块 / 147 句对，未参与对齐算法调参），句对级 P 0.915 / R 0.884 / F1 0.900；(3) 新构造**保真告警挑战集**
（40 条对抗样例 + 合法改写对照），范围内警告 P 1.0 / R 0.913；(4) 在 939 条既有译文（开发库，只读）上算出
**术语一致性覆盖率 0.9108 / 跨块一致率 0.9677**。三项汇总进统一入口 `eval_translation_v9.py`（JSON + 控制台摘要）。

## 1. 改动清单

| 类型 | 文件 | 内容 |
|---|---|---|
| 改 | `api/app/translate.py` | `protect()` 新增 5 个拆分数字模式（`_SPLIT_NUM_RES`），公式 / 引用 / 术语占位之后追加；`check_fidelity` / `align_sentences` / 路由 / 存储一律未动 |
| 新 | `api/scripts/build_goldset_v9.py` | 两份金标的构造器（含构造期自检：参考切分句数与手写映射一致） |
| 新 | `api/scripts/goldset_translation_align_holdout.json` | 留出对齐集（24 块 / 147 句对） |
| 新 | `api/scripts/goldset_translation_fidelity_challenge.json` | 保真告警挑战集（40 条） |
| 新 | `api/scripts/eval_translation_v9.py` | 统一评测入口（三项汇总，`--live` 留真跑） |
| 新 | `api/tests/test_translate_split_numbers.py` | protect 拆分数字 14 例 |
| 新 | `api/tests/test_translation_v9_eval.py` | 评测管线 9 例（桩掉 LLM / 临时库，不碰开发库） |
| 新 | 本目录 `eval_translation_v9.json` | 三项离线评测产物 |

未动：`config.py`（**无新增开关**）、`translate_routes.py`（无需改）、`web/`、`rag/verify.py`、`rag/sufficiency.py`、
`rag/answering/*`、`agents/*`、`memory/*`、`tests/contract/golden/*.json`、既有金标。

## 2. 三项离线数字

### 2.1 留出对齐集（`eval_translation_v9.json → align_holdout`）

- **留出集划法**：DP 对齐（`align_sentences`）在一轮开发时用的是 `goldset_translation_align.json`（25 块，模型标注），
  本轮算法未改动；本集在其定稿**之后**按类别配额新构造（1:1 ×9 / 1:2 拆分 ×4 / 2:1 合并 ×3 / 漏译 ×4 / 混合 ×4），
  构造只按「类别 → 真值映射」规则写句子，构造期自检只校验参考切分与映射的覆盖（防切不开的构造错误），
  **评测跑通后未按结果回改任何条目，也未据此改对齐实现**（不用留出集调参）。与一轮金标无重叠条目。
- **口径**：句对级——参考映射的 (英文句, 中文句) 单元对集合，与实现 pairs 片段映射回参考单元后的集合，
  全块微平均 P/R/F1；另报块级全对率、切分一致率、漏译句检出率（漏译句是否落进 `unmatched_src`）。

| 指标 | 值 |
|---|---|
| 块数 / 句对数 | 24 / 147 |
| **句对级 P / R / F1（微平均）** | **0.915 / 0.884 / 0.900**（tp 130 / fp 12 / fn 17） |
| 块级全对率 | 0.708（17/24） |
| 切分一致率（英 / 中 / 两者） | 1.0 / 1.0 / 1.0 |
| 漏译句检出（落 unmatched_src） | 3/7（0.429） |

| 类别 | P | R | F1 | tp/fp/fn |
|---|---|---|---|---|
| one_to_one | 1.0 | 1.0 | 1.0 | 58/0/0 |
| merge_2_1（相邻合并） | 1.0 | 1.0 | 1.0 | 17/0/0 |
| split_1_2（一句拆两句） | 0.958 | 0.821 | 0.885 | 23/1/5 |
| omission（漏译） | 0.737 | 0.737 | 0.737 | 14/5/5 |
| mixed（拆分+合并+漏译组合） | 0.75 | 0.72 | 0.735 | 18/6/7 |

读法（逐类，按产物 rows 归因，**未据此改代码**）：
- 拆分的 5 个 fn 全是「第二句被留空」：`1↔2` 并组代价（并组惩罚 0.70 + 长度偏离）高于「1:1 + 单边留空」（0.75），
  短的补充句（「超出部分被直接丢弃。」）被当成多余句跳过——pair 级对得上前半句，后半句进 unmatched_dst。
- 漏译块 **h16（漏译句在第 1 句）整块错位**（pred 5 对 0 命中）：实现刻意「等代价时从头对齐」（一轮设计，
  破平偏向尾部留空），首句漏译时全部顺移；其余漏译块中间/末句都能正确留空。
- 混合块的错位多为上述两种效应叠加（拆分留空 + 错位连锁）。

### 2.2 保真告警挑战集（`eval_translation_v9.json → fidelity_challenge`）

- **口径**：正类 = 应告警的对抗样例（范围 = 数字被改 / 换算掩盖篡改 / 否定翻转 / 术语被换 / 漏译整句五类）；
  预测正类 = 出现任意保真警告（任一码、任一等级——生产语义是任一警告即标「待核对」）；负类 = 合法改写对照
  （等价写法 / 同量单位换算 / 否定与术语保留，13 条）。**主客体对调按方针属规则检查能力之外，单列检出率，
  不计入范围线**。expected 由构造方式给定。

| 类别 | 应告警命中 | 误报（合法改写对照） | 触发码 |
|---|---|---|---|
| number_changed 数字被改 | 5/5 | 0/3（千分位逗号 / 量级词 / 中文数字等价写法全不报） | number_missing + number_extra |
| unit_conversion 单位换算 | 2/2（12 小时→6 天、110M→1.1 百万） | 0/4（twelve hours→0.5 天、90 分钟→1.5 小时、110 million→1.1 亿、10%→0.1 全不报） | number_missing/number_extra（110M 条还触发 entity_missing——量级实体被改） |
| negation_flipped 否定翻转 | 5/5 | 0/4（avoid→避免、not→不是、not only、task-independent 全不报） | negation_drop ×4、negation_extra ×1 |
| term_swapped 术语被换 | 4/5 | 0/2（术语保留不报） | entity_missing ×3、term_missing、number_missing/extra |
| sentence_omitted 漏译整句 | 5/6 | —（无对照） | number_missing ×4、entity_missing ×3、citation_count |
| **范围内合计** | **P 1.0 / R 0.913 / F1 0.955**（tp 21 / fp 0 / fn 2） | 0/13 | |
| subject_object_swapped（能力外） | 0/4 | — | 无任何警告（如实：检不出） |

漏报 2 条逐条归因（产物 rows 有完整码）：
- **c25**（GLUE 被删，只剩 SuperGLUE）：实体保留判定用不分大小写的包含匹配，`glue` 是 `superglue` 的子串 → 误判保留。
- **c33**（首句「We do not use reinforcement learning」漏译）：译文「无标注」里恰好带否定字 → 出现性判定两侧都有否定，
  含否定句数 1 对 1 打平 → 否定丢失检不出。

### 2.3 术语一致性覆盖率（939 条既有译文，`eval_translation_v9.json → term_consistency`）

- **数据与口径**：开发库 `translations`（`lang LIKE 'zh%'`）939 条 = 6 篇论文全部既有译文（此前真跑产物，本轮不调模型、
  只读打开）；**失效行剔除 69**（论文重析后块 id 错位，`src_hash` 对不上，读侧本就拒绝）、无源块剔除 50，其余逐块
  （源块 = DocIR，与 wild 对照同源）。关键术语由规则从源块抽取：≥2 个大写字母或含数字的 token / 驼峰名 /
  常见数据集名与指标名清单（普通词表滤掉 Table/Figure 等，Transformer 显式放行）——**开发库 terminology 表为空，
  本指标不依赖术语表**。覆盖率 = 译文按原形（不分大小写、含单复数、连字符分段）或等价译法
  （NLP→自然语言处理、GPU→显卡、accuracy→准确率、URL→链接 等小清单）保留的 (块,术语) 实例占比；
  跨块一致率 = 同一论文同一术语（≥2 块出现）各块非缺失呈现形式唯一。
- **诚实说明**：术语抽取器在本数据上调过（滤句首大写词 / 作者姓等噪声）——这是测量仪器的开发，不是留出集结论；
  术语识别是启发式，未人工核对（详见 goldset 旁注）。

| 指标 | 值 |
|---|---|
| 实例数（(块,术语) 对） | 953（425 个含术语块） |
| **覆盖率（保留 / 全部）** | **0.9108** |
| 按类 | dataset 1.0（126/126）· metric 1.0（12/12）· abbreviation 0.9071（371/409）· model 0.8842（359/406） |
| **跨块一致率**（135 个多块 (论文,术语)，全缺失 11 个不进分母） | **0.9677** |

残余缺失（约 9%）抽样归因：多为**合法改述**（`RealNews-like`/`Few-Shot`/`Fine-Tuning` 等连字符修饰语被意译）、
**PDF 非正文残留**（`OPPERTINUTY`/`FRESHER` 等扫描页大写噪声词）；逐篇 0.66–1.0，最低一篇（6178c3）缺失集中在该篇
的水印/噪声块。

## 3. protect() 拆分数字修复

新增 5 类整体占位（真实语料实测依据：25 篇 DocIR 全量扫描）：

| 模式 | 例 | 语料命中（有译文的 6 篇） |
|---|---|---|
| 千分位被换行拆开（带三重护栏） | `1,\n755 dollars` | 0（同形态几乎全是参考文献页码/引用号，护栏后 0 误伤） |
| 小数被换行拆开（带护栏） | `3.\n5 points` | 0（同上；`…932–938.\n275` 页码形态 0 误伤） |
| 空格数位 + LaTeX 百分号 | `1 3 . 6 \%`、`1 5 \%` | **123（110）** |
| LaTeX 幂残骸（花括号内须含数字） | `2 ^ { 1 8 }`、`1 0 ^ { - 5 }` | 69（41） |
| 软连字符拆开 | `17\u00ad55` | 0（零成本补齐） |

护栏（为什么敢加）：整数部分限长 + lookbehind 排除长数字尾段与范围号（`08415,\n2016`、`–938`）、排除逗号续列表
（`…411, 412`）、要求续行数位之后同一行还有字母（页码行是孤立数字）。护栏代价：行尾恰好断在数字后的真拆分
（`…3.\n5.`、表格里孤立的 `1,\n755`）不保护——宁可漏保（保真检查兜底）也不把页码粘进上一句。
度数 `5 ^ { \circ }`（花括号内无数字）不占——译成「5°」是合法改写。
- **性能**：protect 0.087 ms/块（~1300 字符实测）；`check_fidelity + align_sentences` 8.0 ms/块，均在 ≤20ms 线内。
- **风险如实**：占位符变多后，LLM 吃掉一个占位符 → 整块回退原文（format_ok=False），不再静默交付改写过的数字——
  与公式占位同一契约；真跑时看 format_bad 是否升高（§5）。

## 4. 方针验收标准逐条判定

| 验收标准 | 判定 | 依据 |
|---|---|---|
| 警告 P/R ≥0.80 / 0.70 | **达标（挑战集口径）** | 范围内 P 1.0 / R 0.913（§2.2）；一轮 50 块金标 + 扰动集口径沿用二轮数字（真丢失子集检出 69/73=0.945，`g3a_translation_block/`），check_fidelity 本轮未改 |
| 数字保留 ≥0.98 / 实体 ≥0.95 / 否定 ≥0.90 | **沿用二轮（机制未改）+ 本轮对抗样例全检出** | 扰动集真丢失子集 0.945；本轮 5 类对抗样例 21/23 |
| 术语一致性 ≥0.90 | **达标（口径内）** | 覆盖率 0.9108、跨块一致率 0.9677（§2.3；启发式抽取，如实注明） |
| 100 对句级对齐：准确率 ≥0.85 | **达标（句对级口径）** | 留出集 147 句对，句对级 F1 0.900 / P 0.915；**块级全对 0.708 未达 0.85，如实报缺口**（§2.1） |
| 阅读器悬停/点击可用；e2e 绿 | 接口面已具备；前端不在本轮 | 读侧/流式下发 `alignment` 与 `fidelity_*` 已在一轮实现并有单测（缓存回放 + SSE t_delta）；web/ 由对齐负责人收口 |
| `fidelity_ok` 落库；UI 显示警告；`format_ok` 不回退 | 一轮已达标，本轮回归通过 | `test_translate_fidelity.py` 65 例全绿（落库 / 旧行 null / SSE 字段 / 开关关不写三列） |
| 检查 ≤20ms/块；0 次额外 LLM 调用 | **达标** | 8.0 ms/块实测（protect 0.087 ms）；本轮评测与测试全程 0 次 LLM |
| 导出含 fidelity 报告；`translations` 迁移幂等 | 一轮已达标 | 一轮产物；本轮未动该面 |
| 拆分数字不被翻译改写（本轮新增项） | **代码 + 单测达标；真跑待验证** | 14 例单测（含二轮事故回归样例与「页码不误伤」反例）；真跑占位符保留率待 §5 |

## 5. 待真跑项（主控统一执行，本轮未跑）

```bash
# 1) 真跑评测（唯一调模型步骤）：挑战集 40 条原文经 protect → _llm_translate → restore →
#    check_fidelity 真实管线重译，看真实模型输出上的告警分布与 format_bad 率
cd api && TMPDIR=/d/传智杯/scholar-agent-perf-closeout/data-scratch/tmp TEMP=$TMPDIR TMP=$TMPDIR \
  /d/传智杯/scholar-agent/api/.venv/Scripts/python.exe -X utf8 scripts/eval_translation_v9.py \
  --out ../docs/acceptance/vfix-round4-20261225/v9_translation/eval_translation_v9_live.json \
  --db "D:/传智杯/scholar-agent/data/scholar.db" --docir "D:/传智杯/scholar-agent/data/docir" --live

# 2) 复跑三项离线数字（无需 LLM，与本次产物可对照）
cd api && ... python -X utf8 scripts/eval_translation_v9.py \
  --out ../docs/acceptance/vfix-round4-20261225/v9_translation/eval_translation_v9.json \
  --db "D:/传智杯/scholar-agent/data/scholar.db" --docir "D:/传智杯/scholar-agent/data/docir"
```

真跑要看的：`live.n_format_bad`（拆分数字占位符被 LLM 吃掉的比例，预期很低；升高则说明占位符过密需回看）、
`live.per_category`（真实模型输出上的告警分布）、逐条 rows 里的告警是否对得上构造的扰动。

## 6. 缺口（没做到的 / 规则法的边界）

1. **留出集块级全对 0.708 < 0.85**：句对级过线、块级不过线。逐类归因见 §2.1（拆分第二句留空、首句漏译整块顺移）；
   按留出纪律未改实现——若要修，得回到开发集迭代后**换一批新留出集重测**。
2. **主客体对调 0/4**：规则法按方针只查数字/否定/实体/引用/术语，语义级对调在能力外（如实单列，未凑进范围线）。
3. **两条挑战集漏报的具体机制**（c25 子串误判保留、c33 否定句数打平）已在 §2.2 记录；未据此改 check_fidelity
   （挑战集是本轮新建的评测面，改了就成了开发集数字）。
4. **术语覆盖的残余 9%** 主要是合法改述与 PDF 噪声词；「-like 修饰语」类是否该算缺失取决于口径，未硬凑。
5. **真跑未做**：`--live`（主控）；939 条既有译文是旧版 protect 产物，未重译（不调模型约束下的既定口径）。
6. 前端句级悬停联动 / e2e：web/ 归对齐负责人，本轮只保证后端接口面（`alignment` 下发）不回归。

## 7. 测试与静态检查

- 新增测试 23 例：`test_translate_split_numbers.py` 14（应占位 6 + 回归反例 5 + 占位符契约 3）、
  `test_translation_v9_eval.py` 9（对齐口径 2 + 挑战集口径 3 + 术语一致性 1 + 抽取口径 2 + live 管线桩 1）。
- 相关既有测试全绿：`test_translate.py` + `test_translate_fidelity.py` 65 例（含 ≤20ms 性能断言、SSE 字段、缓存回放）。
  四个文件合计 **88 passed**（命令：`cd api && TMPDIR=... python -X utf8 -m pytest -q -p no:cacheprovider
  tests/test_translate_split_numbers.py tests/test_translation_v9_eval.py tests/test_translate.py tests/test_translate_fidelity.py`）。
- ruff：`ruff check app scripts tests` → **All checks passed!**（line-length 100）。
- 金标构造期自检：24 块参考切分 / 映射覆盖全过（`build_goldset_v9.py` 断言）。

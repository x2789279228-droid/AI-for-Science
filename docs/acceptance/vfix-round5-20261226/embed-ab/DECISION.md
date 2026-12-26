# 第 05 项 · 嵌入平台切换决策（2026-12-26）

## 结论：不切换，保留现引擎（方舟 `doubao-embedding-vision`），执行第 06 项进度可见

按整改方案「不达标就不切，`.env` 不动，如实披露旧数字」执行。

## 实测记录

### 1) 候选平台：阿里云百炼 compatible-mode（OpenAI 兼容）

- 端点：`https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1`（同 host/key 的 `/apps/anthropic` 只支持 Anthropic Chat，不支持 `/embeddings`；compatible-mode 支持）
- 初测（`qwen3.7-text-embedding-flash`，1024 维，0 次 429）：
  - 真实 UDL 后段切块，批 8：**234.9 条/分钟**（`embed-probe/batch8.json`）
  - 批 20：**536.3 条/分钟**（`embed-probe/batch20.json`），超过通过线 250 条/分钟
  - 批 25 长文本被端点拒（HTTP 400，批上限 20）；`text-embedding-v4` 批上限 10
- 随后账户返回 `HTTP 400 Arrearage`（阿里云百炼欠费：`Access denied, please make sure your account is in good standing ... overdue-payment`），
  embedding / chat 全部模型均被拒；`backfill_embeddings.py --reembed` 在 `data-real-ab` 隔离副本跑到第 4 篇时
  出现 23 个批次失败，被迫中止（副本已删，未污染 `data-real` / `.env`）。
- 因此无法完成吞吐稳定性 + 检索质量 A/B 两项验收，不能切换。

### 2) 备选：本地 fastembed

- `intfloat/multilingual-e5-large`（1024 维）可下载（需 `HF_ENDPOINT=https://hf-mirror.com` + `HF_HUB_DISABLE_XET=1`；
  首次下载约 3 分钟），但本机 CPU 实测稳态 **≈0.9 条/秒（≈54 条/分钟）**：
  UDL 3.2b 同步段 2250 条 ≈ 42 分钟，全库重嵌 16509 条 ≈ 4.5 小时，**没有比现引擎更快**，不选。

### 3) 现引擎基线（保留）

- 方舟 `/api/plan/v3` + `doubao-embedding-vision`（2048 维）；历史实测 429 退避 1158 次/85 分钟，
  有效吞吐 **≈6.2 批/分钟（批 8）≈50 条/分钟**（`docs/acceptance/tiered-index-s0/README.md` §四）。
- UDL 541 页 3.2b 同步段（前 120 页 + 全书目录层 = 750 chunks × 3 列 ≈ 2250 条）≈ **42–46 分钟**，
  第 10 项重跑会再次实测并如实入册；第 06 项进度可见落地，上传界面会持续显示「建索引 第 k/M 批」。

## 保留的代码改动（与平台无关）

- `api/scripts/measure_embed_throughput.py`：新增 `--batch N`，输出 `batch_size` / `effective_items_per_min`
- `api/scripts/backfill_embeddings.py`：`reembed_paper` 批大小跟随 `EMBED_BATCH_SIZE`（默认 16），换大上限端点时可直接用
- `.env.example`：补充 compatible-mode 与本地 fastembed 的配置示例/坑

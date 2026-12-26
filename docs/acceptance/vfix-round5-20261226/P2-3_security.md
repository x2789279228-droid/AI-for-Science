# P2-3 · 密钥与交付卫生核查（2026-12-26）

- `.env`：`.gitignore` 已忽略、`git ls-files .env` 为空、`git log --all -- .env` 无提交；当前本机 `.env` 存在且含
  4 个非空凭据变量（LLM / EMBEDDING / VISION_EMBEDDING / RERANK，长度 ≥16，此处不打印值）。
- `DASHSCOPE_API_KEY`：当前 `.env` 为空串（本机已不使用）。
- 历史暴露记录：`docs/acceptance/vfix-round4-20261225/SUMMARY.md:144` 与 `HANDOFF.md:110` 均写明
  「主仓库 `.env` 里的 DASHSCOPE key 曾在对话中贴出过，建议撤销并换新」。
- 仓库受跟踪文件：grep 未见 `sk-` 样式真实密钥；`gitleaks` 配置（`.gitleaks.toml` 含 `[extend] useDefault=true`）
  与 pre-commit / 原生 hook 均在仓。

## 待人工（无法由代码完成）

1. 登录阿里云百炼控制台确认曾贴出的 DASHSCOPE key **已删除/禁用并轮换**（记下日期）；若其他 key 也曾在对话/截图中出现，一并轮换。**用户 2026-12-26 确认：本轮不执行轮换，提交资料前自行完成。**
2. 交付压缩包排除 `.env`、`cloud-caddy-password`、`backup-*/`、`data/`、`data-app/`、`data-sandbox/`、`scripts/runs/`。
3. 不要把本机 `.env` 或 `cloud-caddy-password` 上传到 GitHub Release / 网盘公开链接。**本轮经用户确认不上传公开 GitHub Release（裁剪该项），本地 zip 作为交付包。**

> 本轮未修改/轮换任何真实凭据；仅核查仓库卫生并登记待办。

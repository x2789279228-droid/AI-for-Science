# 科研助手 Agent · 一键入口（Windows 本地开发 + docker 两用）
# demo 数据快照：data-real/（对比语料 v7/BERT/PreLN/GPT-2 + UDL 已解析产物）；
# 快照由 make corpus 刷新（fetch_corpus.py --snapshot 固化）。

SHELL := /bin/bash

.PHONY: install api web dev demo demo-data test test-fast lint cases smoke corpus contrast clean verify e2e hooks gates-local eval-fast

install:            ## 安装后端 + 前端依赖
	cd api && uv sync
	cd web && pnpm install

api:                ## 本地起 API（uvicorn :8100）
	cd api && uv run uvicorn app.main:app --port 8100 --reload

web:                ## 本地起前端 dev（:3005；3000 留给 Docker/compose，见 demo）
	cd web && pnpm dev
	@echo "→ http://localhost:3005  （dev；docker demo 才是 :3000）"

demo:               ## 演示环境：恢复 data-real 快照（对比语料 v7/BERT/PreLN/GPT-2 + UDL）+ docker 起全栈
	@if [ ! -d data-real ] || [ ! -f data-real/scholar.db ]; then \
		echo "✗ 缺少 data-real/ 演示快照（克隆后不含数据，不会静默空库启动）"; \
		echo "  获取演示数据：make demo-data"; \
		echo "  或离线 zip：  make demo-data DEMO_DATA_ZIP=/path/to/scholar-demo-data-YYYYMMDD.zip"; \
		echo "  或自行重建：  make corpus（需 .env key，耗时长）"; \
		exit 1; \
	fi
	@if [ ! -f data/.demo_loaded ]; then mkdir -p data && cp -r data-real/. data/ && touch data/.demo_loaded; echo '已恢复 data-real 演示快照'; fi
	@if [ ! -f api/requirements-prod.txt ] || ! ls api/wheelhouse/*.whl >/dev/null 2>&1; then \
		echo '→ 离线构建物料缺失，自动生成（requirements-prod.txt + wheelhouse/，需 uv 与网络，约 1–3 分钟）'; \
		bash deploy/prepare-offline-wheels.sh || { echo '✗ 离线物料生成失败——生产构建为纯离线安装（构建期不访问网络），物料见 deploy/prepare-offline-wheels.sh'; exit 1; }; \
	fi
	docker compose up --build -d
	@echo "→ http://localhost:3000  （API http://localhost:8100/api/health）"

demo-data:          ## 获取演示数据包（GitHub Release / DEMO_DATA_ZIP 本地导入）→ data-real/ + downloads/
	cd api && uv run python scripts/fetch_demo_data.py $(if $(DEMO_DATA_ZIP),--zip "$(DEMO_DATA_ZIP)",)

corpus:             ## 对比语料收录：BERT/PreLN/GPT-2 下载→入库→解析 + data-real 快照固化
	cd api && uv run python scripts/fetch_corpus.py --snapshot

verify:             ## 一键验证门禁：后端 ruff+pytest + 前端 tsc（-Full 加 build，见 scripts/verify.ps1）
	powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify.ps1

test:               ## 全量门禁：后端 ruff+pytest、前端 tsc+lint+vitest+build+对比度（覆盖率见 cov，引擎密闭自证见 gates-local）
	cd api && uv run ruff check app/ tests/ && uv run pytest -q
	cd web && npx tsc --noEmit && pnpm lint && pnpm test:unit && pnpm build
	python scripts/audit_theme_contrast.py

test-fast:          ## 后端并行 pytest（免 pytest-xdist，按连续切片多进程；全量约 1.5~2 分钟，串行约 5.7 分钟）
	cd api && uv run python scripts/pytest_parallel.py

cov:                ## 后端覆盖率报告 + 本机 85% 总量门禁（CI 为 82%：本机有 data-real 与真素材夹具、CI 没有，口径见 docs/testing/01-测试计划.md；pytest-cov 为本机 venv 开发依赖，不入 uv.lock）
	cd api && uv run python -m pytest -q --cov=app --cov-report=term-missing --cov-fail-under=85

lint:               ## 仅静态检查
	cd api && uv run ruff check app/ tests/
	cd web && npx tsc --noEmit && pnpm lint

cases:              ## 官方 3 用例断言式验收（进程内，无需起服务）
	cd api && uv run python scripts/run_official_cases.py

contrast:           ## 双主题对比度门禁（亮 / 暗各一遍：核心文字对 ≥4.5、控件边线 ≥3.0、时间机文字白名单，产出 latest-verify/contrast.log）
	python scripts/audit_theme_contrast.py

smoke:              ## 真 HTTP 冒烟（先 make api 或 compose 起栈）
	cd api && uv run python scripts/smoke_web.py

clean:              ## 清理本地运行数据（保留 data-real 快照）
	rm -rf data api/tests/_ses_*/ scripts/runs
	docker compose down -v 2>/dev/null || true


e2e:              ## Playwright UI 验收（自起 api:8100 + web:3005；默认非严格：缺语料如实 skip，E2E_STRICT=1 为验收门禁口径；条数由 write_evidence 渲染入 summary/README，勿手写）
	cd web && pnpm e2e && cp test-results/.last-run.json ../docs/acceptance/latest-verify/ 2>/dev/null || true

hooks:              ## 安装原生 git 钩子（pre-commit: ruff+密钥兜底扫描 · pre-push: ruff+vitest+tsc）
	cp scripts/hooks/pre-commit scripts/hooks/pre-push .git/hooks/
	chmod +x .git/hooks/pre-commit .git/hooks/pre-push
	@echo "已安装：.git/hooks/{pre-commit,pre-push}（框架用户可用 pre-commit install 走 .pre-commit-config.yaml）"

gates-local:        ## 本机全套门禁（make test + 引擎密闭自证 4 条 + 官方用例；不跑 e2e——真栈另用 make e2e，约 10 分钟）
	$(MAKE) test
	cd api && SCHOLAR_ENGINE_TESTS=1 uv run python -m pytest -q -p no:cacheprovider tests/test_engine_smoke.py
	cd api && uv run python scripts/run_official_cases.py

eval-fast:          ## 检索档金标评测（不调 LLM，约 1 分钟；出门禁失败码）
	cd api && uv run python scripts/eval_gold.py --profile fast --out ../docs/acceptance/latest-verify/eval-fast/

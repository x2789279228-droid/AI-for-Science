#!/usr/bin/env bash
# docker 形态冒烟取证（TC-SYS-D003 / C011 / D008 部分）。
# 与 dev 栈完全隔离：API 发布到 18100、web 发布到 13000，数据目录挂 data-real 的隔离副本
# （scripts/runs/post-round-20261221/_isolated，见 compose.override.yml），不碰 8100 / :3000 / data/。
# 产物：本目录 docker_smoke.log（逐步）+ smoke_docker_20261221.log（smoke_web 9 项）。
# 结束后 docker compose down（容器删除，镜像保留）。
set -u
ROOT="$(git rev-parse --show-toplevel)"
ACC="$ROOT/docs/acceptance/test-round-20261221/docker"
OVR="$ROOT/docs/acceptance/test-round-20261221/docker/compose.override.yml"
cd "$ROOT" || exit 2
LOG="$ACC/docker_smoke.log"
export API_HOST_PORT=18100 WEB_HOST_PORT=13000 NEXT_PUBLIC_API_BASE=http://localhost:18100
COMPOSE=(docker compose -f docker-compose.yml -f "$OVR")

{
  echo "\$ HEAD $(git rev-parse --short HEAD) · $(date '+%Y-%m-%d %H:%M:%S') · docker $(docker --version 2>&1)"
  echo "\$ 端口/数据隔离：API→18100 web→13000 data→scripts/runs/post-round-20261221/_isolated（data-real 副本）"

  echo "\$ ${COMPOSE[*]} up -d --build"
  "${COMPOSE[@]}" up -d --build 2>&1 | tail -n 30
  echo "up exit=$?"

  ok=""
  for i in $(seq 1 36); do
    if curl -sf -m 4 http://127.0.0.1:18100/api/health > "$ACC/health_docker.json" 2>&1; then
      ok="ready after ~$((i*5))s"
      break
    fi
    sleep 5
  done
  echo "[DOCKER] api health: ${ok:-TIMEOUT(180s)} · $(head -c 200 "$ACC/health_docker.json" 2>/dev/null)"

  code_web=$(curl -s -o /dev/null -w '%{http_code}' -m 8 http://127.0.0.1:13000/ 2>&1)
  echo "[DOCKER] web http://127.0.0.1:13000/ → HTTP $code_web（首页 HTML）"
  code_api=$(curl -s -o /dev/null -w '%{http_code}' -m 8 http://127.0.0.1:18100/api/health 2>&1)
  echo "[DOCKER] api http://127.0.0.1:18100/api/health → HTTP $code_api"

  echo "\$ ${COMPOSE[*]} ps"
  "${COMPOSE[@]}" ps 2>&1

  echo "\$ cd api && API_BASE=http://127.0.0.1:18100 .venv/Scripts/python.exe scripts/smoke_web.py"
  ( cd "$ROOT/api" && API_BASE=http://127.0.0.1:18100 env -u PYTHONHOME -u PYTHONPATH PYTHONUTF8=1 \
      .venv/Scripts/python.exe scripts/smoke_web.py 2>&1 \
      | tee "$ACC/smoke_docker_20261221.log" )
  echo "smoke exit=$?"

  echo "\$ ${COMPOSE[*]} down（容器删除；镜像 scholar-agent-api / scholar-agent-web 保留）"
  "${COMPOSE[@]}" down 2>&1 | tail -n 6
  echo "down exit=$? · end $(date '+%Y-%m-%d %H:%M:%S')"
} 2>&1 | tee "$LOG"

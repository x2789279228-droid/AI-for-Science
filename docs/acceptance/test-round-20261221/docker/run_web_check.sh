#!/usr/bin/env bash
# docker web 容器就绪补验（第一次冒烟里 web 的 GET 在容器刚起时就打了，HTTP 000 疑为竞态）。
# 与首次冒烟同一隔离口径（18100 / 13000 / 隔离数据目录），up 不带 --build（镜像已在首次冒烟构建）。
# 产出与证据层 docker_compose 判定同格式的标记行（up exit=0 / api health: ready / web HTTP 200 / down exit=0）。
set -u
ROOT="$(git rev-parse --show-toplevel)"
OVR="$ROOT/docs/acceptance/test-round-20261221/docker/compose.override.yml"
cd "$ROOT" || exit 2
export API_HOST_PORT=18100 WEB_HOST_PORT=13000 NEXT_PUBLIC_API_BASE=http://localhost:18100
COMPOSE=(docker compose -f docker-compose.yml -f "$OVR")
LOG="$ROOT/docs/acceptance/test-round-20261221/docker/docker_web_check_20261221.log"

{
  echo "\$ HEAD $(git rev-parse --short HEAD) · $(date '+%Y-%m-%d %H:%M:%S') · 补验 web 容器就绪（首次冒烟的 web GET 疑为启动竞态）"
  echo "\$ ${COMPOSE[*]} up -d（不带 --build，镜像沿用首次冒烟构建产物）"
  "${COMPOSE[@]}" up -d 2>&1 | tail -n 4
  echo "up exit=$?"

  ok=""
  for i in $(seq 1 12); do
    if curl -sf -m 4 http://127.0.0.1:18100/api/health > /dev/null 2>&1; then ok="ready after ~$((i*5))s"; break; fi
    sleep 5
  done
  echo "[DOCKER] api health: ${ok:-TIMEOUT(60s)}"

  code=""; tries=0
  for i in $(seq 1 24); do
    code=$(curl -s -o /dev/null -w '%{http_code}' -m 8 http://127.0.0.1:13000/ 2>&1)
    tries=$i
    [ "$code" = "200" ] && break
    sleep 5
  done
  echo "[DOCKER] web http://127.0.0.1:13000/ → HTTP $code（第 $tries 次探测；web http://127.0.0.1:13000/ → HTTP $code）"
  echo "\$ web http://127.0.0.1:13000/ → HTTP $code"
  title=$(curl -s -m 8 http://127.0.0.1:13000/ 2>&1 | grep -o "<title>[^<]*</title>" | head -1)
  echo "[DOCKER] web 首页 <title>：${title:-（未取到）}"

  echo "\$ ${COMPOSE[*]} ps"
  "${COMPOSE[@]}" ps 2>&1

  echo "\$ ${COMPOSE[*]} down"
  "${COMPOSE[@]}" down 2>&1 | tail -n 4
  echo "down exit=$? · end $(date '+%Y-%m-%d %H:%M:%S')"
} 2>&1 | tee "$LOG"

#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"

cd "${PROJECT_ROOT}"
compose=(docker compose -f compose.yaml -f compose.offline.yaml)

if [[ ! -f .env ]]; then
  echo "[ERROR] 未找到 .env。" >&2
  exit 1
fi

# Check only public lock inputs; never mount data or credentials here.
image="$("${compose[@]}" config --images app | sed '/^postgres:/d' | sort -u)"
if [[ -z "${image}" || "${image}" == *$'\n'* ]]; then
  echo '[ERROR] 无法确定应用运行镜像。' >&2
  exit 1
fi
if ! docker run --rm --pull never --network none \
  --mount "type=bind,src=${PROJECT_ROOT}/backend/pyproject.toml,dst=/app/backend/pyproject.toml,readonly" \
  --mount "type=bind,src=${PROJECT_ROOT}/backend/uv.lock,dst=/app/backend/uv.lock,readonly" \
  --mount "type=bind,src=${PROJECT_ROOT}/backend/.python-version,dst=/app/backend/.python-version,readonly" \
  --entrypoint /usr/local/bin/cutting-entrypoint "${image}" test -r /opt/python-project.sha256 >&2; then
  echo '[ERROR] 请导入使用当前 uv.lock 构建的配套镜像，不能复用旧版依赖镜像。' >&2
  exit 1
fi

if [[ ${1:-} == --check-image ]]; then
  printf '%s\n' "$image"
  exit 0
fi

# Schema installation/import is an explicit maintenance step, never automatic.
"${compose[@]}" up -d --no-recreate --no-build --pull never --wait --wait-timeout 180 postgres
if ! "${compose[@]}" run --pull never --rm --no-deps -T app \
  python scripts/manage_postgres.py readiness; then
  echo '[ERROR] PostgreSQL 尚未准备完成。请按部署说明区分新装或旧版升级，完成 023 及业务配置核验，禁止直接启动。' >&2
  exit 1
fi

"${compose[@]}" up -d --no-deps --no-build --pull never --remove-orphans --force-recreate --wait --wait-timeout 180 app
"${compose[@]}" ps

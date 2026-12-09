#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
PYTHON_BIN="${PROJECT_ROOT}/.venv/bin/python"

cd "${PROJECT_ROOT}"

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "[ERROR] 应用尚未安装，请先运行 ./scripts/linux/install_kylin.sh。" >&2
  exit 1
fi

if [[ ! -f .env ]]; then
  echo "[ERROR] 未找到 .env，请先完成部署配置。" >&2
  exit 1
fi

exec env PYTHONPATH="${PROJECT_ROOT}/backend" "${PYTHON_BIN}" -m app.docker_runtime "$@"

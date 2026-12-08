#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
mode="${1:-all}"
case "$mode" in
  all|backend|e2e) ;;
  *) echo "Usage: $0 [all|backend|e2e]" >&2; exit 2 ;;
esac

export TEST_PYTHON="${TEST_PYTHON:-$PWD/.venv/bin/python}"
if [[ ! -x "$TEST_PYTHON" ]]; then
  echo "Install the locked backend dependencies in .venv, or set TEST_PYTHON to an absolute path." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Start Docker before running the isolated test suite." >&2
  exit 1
fi

compose=(docker compose --env-file /dev/null --project-directory "$PWD" -f scripts/test.compose.yaml -p "cutting-test-$$")
trap '"${compose[@]}" down --volumes --remove-orphans' EXIT
services=(postgres)
if [[ "$mode" != e2e ]]; then services+=(mysql); fi
"${compose[@]}" up -d --wait --wait-timeout 120 "${services[@]}"
postgres_endpoint=$("${compose[@]}" port postgres 5432)
export TEST_POSTGRES_PORT="${postgres_endpoint##*:}"
export TEST_POSTGRES_PASSWORD=p5-isolated-test-only

if [[ "$mode" != e2e ]]; then
  mysql_endpoint=$("${compose[@]}" port mysql 3306)
  export TEST_MYSQL_PORT="${mysql_endpoint##*:}"
fi
if [[ "$mode" != backend ]]; then command -v pnpm >/dev/null; fi

# Run each requested suite even if an earlier one fails. Keep its failing exit status.
result=0
mkdir -p tmp/test-results
if [[ "$mode" != e2e ]]; then
  "$TEST_PYTHON" -m pytest backend/tests -ra --cov=app --cov-report=term \
    --cov-report=xml:tmp/test-results/backend-coverage.xml \
    --junitxml=tmp/test-results/backend.xml || result=1
fi
if [[ "$mode" == all ]]; then
  pnpm --dir frontend run test:coverage || result=1
fi
if [[ "$mode" != backend ]]; then
  pnpm --dir frontend run typecheck:tests || result=1
  pnpm --dir frontend run test:e2e || result=1
fi
exit "$result"

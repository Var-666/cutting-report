#!/usr/bin/env bash
# Online deployment: build and check the same candidate; never replace a working app before readiness.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
docker compose build app
docker compose run --pull never --rm --no-deps -T app python scripts/manage_postgres.py readiness
docker compose up -d --no-deps --no-build --pull never --remove-orphans --force-recreate --wait --wait-timeout 180 app

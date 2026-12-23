#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
uv sync --project factory --locked
if [[ ! -d factory/web/node_modules ]]; then
  npm ci --prefix factory/web --no-audit --no-fund
fi
npm run build --prefix factory/web
if [[ ! -f "${FACTORY_DATA:-out/factory}/operator.json" ]]; then
  uv run --project factory factory init
fi
uv run --project factory factory migrate
uv run --project factory factory worker &
factory_worker_pid=$!
cleanup() {
  kill "$factory_worker_pid" 2>/dev/null || true
  wait "$factory_worker_pid" 2>/dev/null || true
}
trap cleanup EXIT
uv run --project factory factory serve --port "${FACTORY_PORT:-8787}"

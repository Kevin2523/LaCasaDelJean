#!/usr/bin/env bash
# Reproducible DEV smoke check for Issue #15 (core stack: postgres + api + web).
# Usage:
#   ./infra/scripts/smoke_dev.sh [ENV_FILE]
# Default ENV_FILE: .env.dev (falls back to default DEV ports 8001 / 4201).
# Scope: validates local HTTP health and Angular/Nginx proxy only (no Telegram/voice).

set -euo pipefail

ENV_FILE="${1:-.env.dev}"
if [[ -f "${ENV_FILE}" ]]; then
  # shellcheck disable=SC1090
  set -a && source "${ENV_FILE}" && set +a
fi

API_PORT="${API_PORT:-8001}"
WEB_PORT="${WEB_PORT:-4201}"

echo "[1/4] Checking API /health on 127.0.0.1:${API_PORT}..."
curl -fsS "http://127.0.0.1:${API_PORT}/health"
echo ""

echo "[2/4] Checking Web Angular index on 127.0.0.1:${WEB_PORT}..."
curl -fsS -I "http://127.0.0.1:${WEB_PORT}/" | head -n 1

echo "[3/4] Checking Web -> API /health proxy on 127.0.0.1:${WEB_PORT}/health..."
curl -fsS "http://127.0.0.1:${WEB_PORT}/health"
echo ""

echo "[4/4] Checking Web -> API catalog proxy on 127.0.0.1:${WEB_PORT}/api/v1/catalog/products..."
curl -fsS -o /dev/null -w "HTTP %{http_code}\n" "http://127.0.0.1:${WEB_PORT}/api/v1/catalog/products"

echo "DEV core smoke check passed."

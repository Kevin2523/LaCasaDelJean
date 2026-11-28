#!/usr/bin/env bash
# Reproducible DEV smoke check for Issue #15 (core stack: postgres + api + web).
# Usage:
#   ./infra/scripts/smoke_dev.sh [ENV_FILE]
# Default ENV_FILE: infra/env/dev.env (falls back to default DEV ports 8001 / 4201).
# Scope: validates local HTTP health and Angular/Nginx proxy only (no Telegram/voice).

set -euo pipefail

ENV_FILE="${1:-infra/env/dev.env}"

read_port_from_env() {
  local key="$1"
  local default_val="$2"
  local value=""
  if [[ -f "${ENV_FILE}" ]]; then
    value="$(
      awk -F'=' -v k="${key}" '
        $0 ~ "^[[:space:]]*" k "[[:space:]]*=" {
          val = substr($0, index($0, "=") + 1)
          gsub(/\r$/, "", val)
          gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
          gsub(/^["\047]|["\047]$/, "", val)
          last = val
        }
        END { print last }
      ' "${ENV_FILE}"
    )"
  fi
  if [[ "${value}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "${value}"
  else
    printf '%s\n' "${default_val}"
  fi
}

API_PORT="${API_PORT:-$(read_port_from_env API_PORT 8001)}"
WEB_PORT="${WEB_PORT:-$(read_port_from_env WEB_PORT 4201)}"

echo "[1/4] Checking API /health on 127.0.0.1:${API_PORT}..."
curl -fsS "http://127.0.0.1:${API_PORT}/health"
echo ""

echo "[2/4] Checking Web Angular index on 127.0.0.1:${WEB_PORT}..."
curl -fsS -I "http://127.0.0.1:${WEB_PORT}/" | head -n 1

echo "[3/4] Checking Web -> API /health proxy on 127.0.0.1:${WEB_PORT}/health..."
curl -fsS "http://127.0.0.1:${WEB_PORT}/health"
echo ""

echo "[4/4] Checking Web -> API products proxy on 127.0.0.1:${WEB_PORT}/api/v1/products..."
curl -fsS -o /dev/null -w "HTTP %{http_code}\n" "http://127.0.0.1:${WEB_PORT}/api/v1/products"

echo "DEV core smoke check passed."

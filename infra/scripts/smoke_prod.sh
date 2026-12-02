#!/usr/bin/env bash
# Smoke check reproducible y de SOLO LECTURA para PROD (loopback local y HTTPS opcional).
# Uso:
#   ./infra/scripts/smoke_prod.sh [ENV_FILE] [PROD_PUBLIC_URL]
# Por defecto:
#   ENV_FILE=infra/env/prod.env (fallback puertos PROD 8002 / 4202)
#   PROD_PUBLIC_URL="" (si se pasa como $2, o con ENABLE_PUBLIC_HTTPS_SMOKE=true, ej. https://lacasadeljean.mena.date)
#
# Alcance: solo peticiones HTTP GET/HEAD de lectura; cero mutaciones en PROD.

set -euo pipefail

ENV_FILE="${1:-infra/env/prod.env}"
EXPLICIT_PUBLIC_URL="${2:-}"
ENABLE_PUBLIC_HTTPS_SMOKE="${ENABLE_PUBLIC_HTTPS_SMOKE:-false}"
if [[ -n "${EXPLICIT_PUBLIC_URL}" ]]; then
  PROD_PUBLIC_URL="${EXPLICIT_PUBLIC_URL}"
elif [[ "${ENABLE_PUBLIC_HTTPS_SMOKE}" == "true" ]]; then
  PROD_PUBLIC_URL="${PROD_PUBLIC_URL:-}"
else
  PROD_PUBLIC_URL=""
fi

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

API_PORT="${API_PORT:-$(read_port_from_env API_PORT 8002)}"
WEB_PORT="${WEB_PORT:-$(read_port_from_env WEB_PORT 4202)}"

echo "[1/4] Checking PROD local API /health on 127.0.0.1:${API_PORT}..."
curl -fsS "http://127.0.0.1:${API_PORT}/health"
echo ""

echo "[2/4] Checking PROD local Web index on 127.0.0.1:${WEB_PORT}..."
curl -fsS -I "http://127.0.0.1:${WEB_PORT}/" | head -n 1

echo "[3/4] Checking PROD local Web -> API /health proxy on 127.0.0.1:${WEB_PORT}/health..."
curl -fsS "http://127.0.0.1:${WEB_PORT}/health"
echo ""

echo "[4/4] Checking PROD local Web -> API products proxy on 127.0.0.1:${WEB_PORT}/api/v1/products..."
curl -fsS -o /dev/null -w "HTTP %{http_code}\n" "http://127.0.0.1:${WEB_PORT}/api/v1/products"

if [[ -n "${PROD_PUBLIC_URL}" ]]; then
  BASE_URL="${PROD_PUBLIC_URL%/}"
  echo "[HTTPS 1/3] Checking ${BASE_URL}/..."
  curl -fsS -I "${BASE_URL}/" | head -n 1

  echo "[HTTPS 2/3] Checking ${BASE_URL}/health..."
  curl -fsS "${BASE_URL}/health"
  echo ""

  echo "[HTTPS 3/3] Checking ${BASE_URL}/api/v1/products..."
  curl -fsS -o /dev/null -w "HTTP %{http_code}\n" "${BASE_URL}/api/v1/products"
fi

echo "PROD smoke check passed."

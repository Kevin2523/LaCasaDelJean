#!/usr/bin/env bash
# Script idempotente de pull + deploy seguro + health/smoke gate + rollback automático para PROD.
# Diseñado para ejecutarse periódicamente mediante systemd timer SIN despliegues rutinarios por SSH.
#
# Uso:
#   sudo ./infra/scripts/deploy_prod_from_registry.sh [ENV_FILE]
#
# Variables de control (opcionales):
#   ENABLE_AUTO_DEPLOY=true          (obligatorio para habilitar cambios reales; default: false)
#   REQUIRE_BACKUP_CHECK=true        (exige respaldo previo antes de desplegar; default: true)
#   BACKUP_ROOT=/var/backups/lacasadeljean
#   STATE_DIR=/var/lib/lacasadeljean/prod
#   LOCK_FILE=/var/lock/lacasadeljean-prod-deploy.lock
#   HEALTH_TIMEOUT_SECONDS=90

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
PROD_COMPOSE_FILE="${PROD_COMPOSE_FILE:-${REPO_ROOT}/docker-compose.prod.yml}"
ENV_FILE="${1:-${ENV_FILE:-${REPO_ROOT}/infra/env/prod.env}}"
DOCKER_BIN="${DOCKER_BIN:-docker}"
SMOKE_SCRIPT="${SMOKE_SCRIPT:-${SCRIPT_DIR}/smoke_prod.sh}"
BACKUP_SCRIPT="${BACKUP_SCRIPT:-${SCRIPT_DIR}/backup_stack.sh}"

ENABLE_AUTO_DEPLOY="${ENABLE_AUTO_DEPLOY:-false}"
REQUIRE_BACKUP_CHECK="${REQUIRE_BACKUP_CHECK:-true}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/lacasadeljean}"
STATE_DIR="${STATE_DIR:-/var/lib/lacasadeljean/prod}"
LOCK_FILE="${LOCK_FILE:-/var/lock/lacasadeljean-prod-deploy.lock}"
HEALTH_TIMEOUT_SECONDS="${HEALTH_TIMEOUT_SECONDS:-90}"

log() {
  printf '[prod-autodeploy %s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

die() {
  printf '[prod-autodeploy %s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" >&2
  exit 1
}

read_env_var() {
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
  if [[ -n "${value}" ]]; then
    printf '%s\n' "${value}"
  else
    printf '%s\n' "${default_val}"
  fi
}

[[ -f "${COMPOSE_FILE}" ]] || die "No existe ${COMPOSE_FILE}"
[[ -f "${PROD_COMPOSE_FILE}" ]] || die "No existe ${PROD_COMPOSE_FILE}"
[[ -f "${ENV_FILE}" ]] || die "No existe ENV_FILE: ${ENV_FILE}"

if [[ "${ENABLE_AUTO_DEPLOY}" != "true" ]]; then
  die "ENABLE_AUTO_DEPLOY no es 'true'. Despliegue automático bloqueado por seguridad hasta completar bootstrap, backups y verificación."
fi

mkdir -p "${STATE_DIR}" "$(dirname "${LOCK_FILE}")"
exec 200>"${LOCK_FILE}"
if ! flock -n 200; then
  log "Otra ejecución de deploy_prod_from_registry.sh está en curso; saliendo sin conflicto."
  exit 0
fi

COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-$(read_env_var COMPOSE_PROJECT_NAME lacasadeljean-prod)}"
API_CHANNEL_IMAGE="${API_IMAGE:-$(read_env_var API_IMAGE ghcr.io/kevin2523/lacasadeljean-api:prod)}"
WEB_CHANNEL_IMAGE="${WEB_IMAGE:-$(read_env_var WEB_IMAGE ghcr.io/kevin2523/lacasadeljean-web:prod)}"
MCP_CHANNEL_IMAGE="${MCP_IMAGE:-$(read_env_var MCP_IMAGE ghcr.io/kevin2523/lacasadeljean-mcp:prod)}"
PROD_PUBLIC_URL="${PROD_PUBLIC_URL:-$(read_env_var PROD_PUBLIC_URL '')}"

CURRENT_STATE_FILE="${STATE_DIR}/current_release.env"
PREVIOUS_STATE_FILE="${STATE_DIR}/previous_release.env"

if [[ "${REQUIRE_BACKUP_CHECK}" == "true" ]]; then
  PROJECT_BACKUP_DIR="${BACKUP_ROOT}/${COMPOSE_PROJECT_NAME}"
  if [[ ! -d "${PROJECT_BACKUP_DIR}" ]] || ! find "${PROJECT_BACKUP_DIR}" -mindepth 2 -maxdepth 2 -name "SHA256SUMS" | grep -q .; then
    die "No se encontró ningún backup verificado en ${PROJECT_BACKUP_DIR}. Ejecute ${BACKUP_SCRIPT} antes de habilitar autodeploy."
  fi
fi

compose_cmd() {
  "${DOCKER_BIN}" compose \
    -f "${COMPOSE_FILE}" \
    -f "${PROD_COMPOSE_FILE}" \
    -p "${COMPOSE_PROJECT_NAME}" \
    --env-file "${ENV_FILE}" \
    "$@"
}

resolve_digest() {
  local image_ref="$1"
  local digest=""
  digest="$("${DOCKER_BIN}" image inspect --format '{{index .RepoDigests 0}}' "${image_ref}" 2>/dev/null || true)"
  if [[ -z "${digest}" ]]; then
    digest="$("${DOCKER_BIN}" image inspect --format '{{.Id}}' "${image_ref}" 2>/dev/null || true)"
  fi
  [[ -n "${digest}" ]] || die "No se pudo resolver digest inmutable para ${image_ref}"
  printf '%s\n' "${digest}"
}

wait_for_api_healthy() {
  local deadline=$(( $(date +%s) + HEALTH_TIMEOUT_SECONDS ))
  while (( $(date +%s) < deadline )); do
    local cid=""
    cid="$(compose_cmd ps -q api 2>/dev/null || true)"
    if [[ -n "${cid}" ]]; then
      local status=""
      status="$("${DOCKER_BIN}" inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${cid}" 2>/dev/null || true)"
      if [[ "${status}" == "healthy" || "${status}" == "running" ]]; then
        return 0
      fi
    fi
    sleep 2
  done
  return 1
}

run_smoke_gate() {
  if [[ -n "${PROD_PUBLIC_URL}" ]]; then
    "${SMOKE_SCRIPT}" "${ENV_FILE}" "${PROD_PUBLIC_URL}"
  else
    "${SMOKE_SCRIPT}" "${ENV_FILE}"
  fi
}

log "Verificando actualizaciones de imágenes en registro para proyecto '${COMPOSE_PROJECT_NAME}'..."
"${DOCKER_BIN}" pull -q "${API_CHANNEL_IMAGE}"
"${DOCKER_BIN}" pull -q "${WEB_CHANNEL_IMAGE}"
"${DOCKER_BIN}" pull -q "${MCP_CHANNEL_IMAGE}"

NEW_API_IMAGE="$(resolve_digest "${API_CHANNEL_IMAGE}")"
NEW_WEB_IMAGE="$(resolve_digest "${WEB_CHANNEL_IMAGE}")"
NEW_MCP_IMAGE="$(resolve_digest "${MCP_CHANNEL_IMAGE}")"

if [[ -f "${CURRENT_STATE_FILE}" ]]; then
  CUR_API="$(awk -F= '$1=="API_IMAGE"{print substr($0,index($0,"=")+1)}' "${CURRENT_STATE_FILE}")"
  CUR_WEB="$(awk -F= '$1=="WEB_IMAGE"{print substr($0,index($0,"=")+1)}' "${CURRENT_STATE_FILE}")"
  CUR_MCP="$(awk -F= '$1=="MCP_IMAGE"{print substr($0,index($0,"=")+1)}' "${CURRENT_STATE_FILE}")"
  if [[ "${CUR_API}" == "${NEW_API_IMAGE}" && "${CUR_WEB}" == "${NEW_WEB_IMAGE}" && "${CUR_MCP}" == "${NEW_MCP_IMAGE}" ]]; then
    log "Sin cambios de digest (${NEW_API_IMAGE}); stack PROD al día."
    exit 0
  fi
  cp "${CURRENT_STATE_FILE}" "${PREVIOUS_STATE_FILE}"
fi

log "Desplegando digests inmutables: api=${NEW_API_IMAGE}, web=${NEW_WEB_IMAGE}, mcp=${NEW_MCP_IMAGE}"

rollback_previous() {
  if [[ ! -f "${PREVIOUS_STATE_FILE}" ]]; then
    die "Fallo en health/smoke gate y no existe previous_release.env para rollback automático."
  fi
  local prev_api prev_web prev_mcp
  prev_api="$(awk -F= '$1=="API_IMAGE"{print substr($0,index($0,"=")+1)}' "${PREVIOUS_STATE_FILE}")"
  prev_web="$(awk -F= '$1=="WEB_IMAGE"{print substr($0,index($0,"=")+1)}' "${PREVIOUS_STATE_FILE}")"
  prev_mcp="$(awk -F= '$1=="MCP_IMAGE"{print substr($0,index($0,"=")+1)}' "${PREVIOUS_STATE_FILE}")"

  log "Iniciando ROLLBACK automático a digests previos: api=${prev_api}, web=${prev_web}, mcp=${prev_mcp}"
  API_IMAGE="${prev_api}" WEB_IMAGE="${prev_web}" MCP_IMAGE="${prev_mcp}" compose_cmd up -d --remove-orphans
  wait_for_api_healthy || die "Rollback falló en healthcheck de api."
  run_smoke_gate || die "Rollback falló en smoke_prod.sh."
  cp "${PREVIOUS_STATE_FILE}" "${CURRENT_STATE_FILE}"
  die "Despliegue fallido; rollback automático completado y verificado."
}

if ! API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd up -d --remove-orphans; then
  rollback_previous
fi

if ! wait_for_api_healthy; then
  log "Healthcheck de api expiró tras ${HEALTH_TIMEOUT_SECONDS}s."
  rollback_previous
fi

if ! run_smoke_gate; then
  log "Smoke check de PROD falló."
  rollback_previous
fi

cat > "${CURRENT_STATE_FILE}.tmp" <<EOF
UPDATED_AT_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)
API_IMAGE=${NEW_API_IMAGE}
WEB_IMAGE=${NEW_WEB_IMAGE}
MCP_IMAGE=${NEW_MCP_IMAGE}
EOF
mv "${CURRENT_STATE_FILE}.tmp" "${CURRENT_STATE_FILE}"

log "Despliegue PROD completado y verificado correctamente."

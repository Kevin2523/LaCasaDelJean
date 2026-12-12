#!/usr/bin/env bash
# Script idempotente de verificación de manifest/digests + backup pre-activación +
# deploy seguro sin build + health/smoke gate + rollback automático para PROD.
# Diseñado para ejecutarse periódicamente mediante systemd timer SIN despliegues rutinarios por SSH.
#
# Uso:
#   sudo ./infra/scripts/deploy_prod_from_registry.sh [ENV_FILE]
#
# Variables de control (opcionales):
#   ENABLE_AUTO_DEPLOY=true          (obligatorio para habilitar cambios reales; default: false)
#   REQUIRE_BACKUP_CHECK=true        (exige respaldo verificado previo en BACKUP_ROOT; default: true)
#   PRE_DEPLOY_BACKUP=true           (ejecuta backup_stack.sh antes de cada activación y aborta si falla; default: true)
#   ENABLE_PUBLIC_HTTPS_SMOKE=false  (habilitar solo cuando DNS y túnel público estén listos; default: false)
#   APPROVED_PROFILES=""             (lista separada por coma/espacio de perfiles aprobados: mcp,hermes,tunnel)
#   RELEASE_DIR=""                   (directorio local con release-manifest.json, release.env y SHA256SUMS)
#   GITHUB_REPO=Kevin2523/LaCasaDelJean
#   RELEASE_TAG=""                   (tag de GitHub Release; vacío = latest release)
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
GIT_BIN="${GIT_BIN:-git}"
GH_BIN="${GH_BIN:-gh}"
CURL_BIN="${CURL_BIN:-curl}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
SMOKE_SCRIPT="${SMOKE_SCRIPT:-${SCRIPT_DIR}/smoke_prod.sh}"
BACKUP_SCRIPT="${BACKUP_SCRIPT:-${SCRIPT_DIR}/backup_stack.sh}"

ENABLE_AUTO_DEPLOY="${ENABLE_AUTO_DEPLOY:-false}"
REQUIRE_BACKUP_CHECK="${REQUIRE_BACKUP_CHECK:-true}"
PRE_DEPLOY_BACKUP="${PRE_DEPLOY_BACKUP:-true}"
SYNC_REPO_ON_DEPLOY="${SYNC_REPO_ON_DEPLOY:-true}"
APPROVED_PROFILES="${APPROVED_PROFILES:-}"
RELEASE_DIR="${RELEASE_DIR:-}"
GITHUB_REPO="${GITHUB_REPO:-Kevin2523/LaCasaDelJean}"
RELEASE_TAG="${RELEASE_TAG:-}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/lacasadeljean}"
STATE_DIR="${STATE_DIR:-/var/lib/lacasadeljean/prod}"
LOCK_FILE="${LOCK_FILE:-/var/lock/lacasadeljean-prod-deploy.lock}"
HEALTH_TIMEOUT_SECONDS="${HEALTH_TIMEOUT_SECONDS:-90}"

RELEASE_STAGE_DIR=""

cleanup() {
  if [[ -n "${RELEASE_STAGE_DIR}" && -d "${RELEASE_STAGE_DIR}" ]]; then
    rm -rf "${RELEASE_STAGE_DIR}"
  fi
}
trap cleanup EXIT

log() {
  printf '[prod-autodeploy %s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

die() {
  printf '[prod-autodeploy %s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" >&2
  exit 1
}

read_env_var_from_file() {
  local file_path="$1"
  local key="$2"
  local default_val="$3"
  local value=""
  if [[ -f "${file_path}" ]]; then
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
      ' "${file_path}"
    )"
  fi
  if [[ -n "${value}" ]]; then
    printf '%s\n' "${value}"
  else
    printf '%s\n' "${default_val}"
  fi
}

read_env_var() {
  read_env_var_from_file "${ENV_FILE}" "$1" "$2"
}

is_known_profile() {
  case "$1" in
    mcp|hermes|tunnel) return 0 ;;
    *) return 1 ;;
  esac
}

PROFILE_ARGS=()
NORMALIZED_APPROVED_PROFILES=""

has_approved_profile() {
  local target="$1"
  local p=""
  for p in ${NORMALIZED_APPROVED_PROFILES}; do
    if [[ "${p}" == "${target}" ]]; then
      return 0
    fi
  done
  return 1
}

is_profile_var_active() {
  local key="$1"
  case "${key}" in
    API_IMAGE|WEB_IMAGE|MCP_IMAGE)
      # Inyectadas desde release.env tras verificar SHA256SUMS y digests inmutables.
      return 1
      ;;
    CLOUDFLARE_TUNNEL_TOKEN)
      has_approved_profile tunnel
      return $?
      ;;
    HERMES_MCP_SHARED_SECRET|MCP_ACTOR_ASSERTION_SECRET|MCP_APPROVAL_SIGNING_SECRET|MCP_PORT)
      has_approved_profile mcp || has_approved_profile hermes
      return $?
      ;;
    HERMES_IMAGE_TAG|HERMES_MCP_URL|TELEGRAM_BOT_TOKEN|TELEGRAM_ALLOWED_USERS|TELEGRAM_HOME_CHANNEL|HERMES_PROPOSAL_TTL_SECONDS|HERMES_LLM_PROVIDER|HERMES_MODEL|OPENAI_API_KEY|NOUS_API_KEY|HERMES_STT_PROVIDER|HERMES_STT_MODEL|VOICE_TOOLS_OPENAI_KEY|GROQ_API_KEY)
      has_approved_profile hermes
      return $?
      ;;
    *)
      return 0
      ;;
  esac
}

validate_env_file() {
  local env_path="$1"
  if [[ "${env_path}" == *.example ]]; then
    die "ENV_FILE (${env_path}) no puede ser una plantilla .example."
  fi

  local perms=""
  if perms="$(stat -c '%a' "${env_path}" 2>/dev/null)"; then
    :
  elif perms="$(stat -f '%Lp' "${env_path}" 2>/dev/null)"; then
    :
  else
    die "No se pudo verificar permisos de ENV_FILE (${env_path})."
  fi

  if [[ "${perms}" != "600" && "${perms}" != "0600" ]]; then
    die "ENV_FILE (${env_path}) debe tener permisos 600 (actual: ${perms}). Ejecute: chmod 600 ${env_path}"
  fi

  local core_key=""
  for core_key in POSTGRES_PASSWORD DATABASE_URL JWT_SECRET_KEY CORS_ORIGINS; do
    local core_val=""
    core_val="$(read_env_var_from_file "${env_path}" "${core_key}" '')"
    if [[ -z "${core_val}" ]]; then
      die "ENV_FILE (${env_path}) no define la variable core obligatoria '${core_key}'."
    fi
    if [[ "${core_val}" == *CHANGE_ME_* || "${core_val}" == *REPLACE_WITH_* ]]; then
      die "ENV_FILE (${env_path}) contiene placeholder sin reemplazar en variable core '${core_key}'."
    fi
  done

  if has_approved_profile tunnel; then
    local tunnel_tok=""
    tunnel_tok="$(read_env_var_from_file "${env_path}" CLOUDFLARE_TUNNEL_TOKEN '')"
    if [[ -z "${tunnel_tok}" || "${tunnel_tok}" == *CHANGE_ME_* || "${tunnel_tok}" == *REPLACE_WITH_* ]]; then
      die "Perfil 'tunnel' activo requiere CLOUDFLARE_TUNNEL_TOKEN real en ${env_path}."
    fi
  fi

  if has_approved_profile mcp || has_approved_profile hermes; then
    local mcp_key=""
    for mcp_key in HERMES_MCP_SHARED_SECRET MCP_ACTOR_ASSERTION_SECRET MCP_APPROVAL_SIGNING_SECRET; do
      local mcp_val=""
      mcp_val="$(read_env_var_from_file "${env_path}" "${mcp_key}" '')"
      if [[ -z "${mcp_val}" || "${mcp_val}" == *CHANGE_ME_* || "${mcp_val}" == *REPLACE_WITH_* ]]; then
        die "Perfil 'mcp/hermes' activo requiere '${mcp_key}' real en ${env_path}."
      fi
    done
  fi

  if has_approved_profile hermes; then
    local tg_tok=""
    tg_tok="$(read_env_var_from_file "${env_path}" TELEGRAM_BOT_TOKEN '')"
    if [[ -z "${tg_tok}" || "${tg_tok}" == *CHANGE_ME_* || "${tg_tok}" == *REPLACE_WITH_* ]]; then
      die "Perfil 'hermes' activo requiere TELEGRAM_BOT_TOKEN real en ${env_path}."
    fi

    local tg_allowed=""
    tg_allowed="$(read_env_var_from_file "${env_path}" TELEGRAM_ALLOWED_USERS '')"
    if [[ -z "${tg_allowed}" || "${tg_allowed}" == *CHANGE_ME_* || "${tg_allowed}" == *REPLACE_WITH_* ]]; then
      die "Perfil 'hermes' activo requiere TELEGRAM_ALLOWED_USERS con al menos un ID numérico en ${env_path}."
    fi
    if [[ ! "${tg_allowed}" =~ ^[0-9]+([[:space:]]*,[[:space:]]*[0-9]+)*$ ]]; then
      die "TELEGRAM_ALLOWED_USERS debe contener únicamente IDs numéricos separados por coma en ${env_path}."
    fi
  fi

  local line=""
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ "${line}" =~ ^[[:space:]]*# ]] && continue
    [[ "${line}" =~ ^[[:space:]]*$ ]] && continue
    if [[ "${line}" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=(.*)$ ]]; then
      local key="${BASH_REMATCH[1]}"
      local val="${BASH_REMATCH[2]}"
      if [[ "${val}" == *CHANGE_ME_* || "${val}" == *REPLACE_WITH_* ]]; then
        if is_profile_var_active "${key}"; then
          die "ENV_FILE (${env_path}) contiene placeholders sin reemplazar en '${key}' (CHANGE_ME_* / REPLACE_WITH_*)."
        fi
      fi
    fi
  done < "${env_path}"
}

build_profile_args() {
  local raw_approved="${APPROVED_PROFILES//,/ }"
  local raw_requested="${COMPOSE_PROFILES:-$(read_env_var COMPOSE_PROFILES '')}"
  raw_requested="${raw_requested//,/ }"

  local approved_list=()
  local p=""
  for p in ${raw_approved}; do
    [[ -n "${p}" ]] || continue
    is_known_profile "${p}" || die "Perfil no reconocido en APPROVED_PROFILES: '${p}'"
    approved_list+=("${p}")
    PROFILE_ARGS+=(--profile "${p}")
  done

  if [[ -n "${raw_requested}" ]]; then
    for p in ${raw_requested}; do
      [[ -n "${p}" ]] || continue
      is_known_profile "${p}" || die "Perfil no reconocido en COMPOSE_PROFILES: '${p}'"
      local found="false"
      local a=""
      for a in "${approved_list[@]+"${approved_list[@]}"}"; do
        if [[ "${a}" == "${p}" ]]; then
          found="true"
          break
        fi
      done
      if [[ "${found}" != "true" ]]; then
        die "Perfil '${p}' solicitado en COMPOSE_PROFILES pero no está aprobado en APPROVED_PROFILES."
      fi
    done
  fi

  NORMALIZED_APPROVED_PROFILES="${approved_list[*]-}"
}

[[ -f "${COMPOSE_FILE}" ]] || die "No existe ${COMPOSE_FILE}"
[[ -f "${PROD_COMPOSE_FILE}" ]] || die "No existe ${PROD_COMPOSE_FILE}"
[[ -f "${ENV_FILE}" ]] || die "No existe ENV_FILE: ${ENV_FILE}"

if [[ "${ENABLE_AUTO_DEPLOY}" != "true" ]]; then
  die "ENABLE_AUTO_DEPLOY no es 'true'. Despliegue automático bloqueado por seguridad hasta completar bootstrap, backups y verificación."
fi

build_profile_args
validate_env_file "${ENV_FILE}"

mkdir -p "${STATE_DIR}" "$(dirname "${LOCK_FILE}")"
exec 200>"${LOCK_FILE}"
if ! flock -n 200; then
  log "Otra ejecución de deploy_prod_from_registry.sh está en curso; saliendo sin conflicto."
  exit 0
fi

COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-$(read_env_var COMPOSE_PROJECT_NAME lacasadeljean-prod)}"
PROD_PUBLIC_URL="${PROD_PUBLIC_URL:-$(read_env_var PROD_PUBLIC_URL '')}"
ENABLE_PUBLIC_HTTPS_SMOKE="${ENABLE_PUBLIC_HTTPS_SMOKE:-$(read_env_var ENABLE_PUBLIC_HTTPS_SMOKE false)}"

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
    "${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"}" \
    "$@"
}

fetch_and_verify_release() {
  RELEASE_STAGE_DIR="$(mktemp -d)"

  if [[ -n "${RELEASE_DIR}" ]]; then
    [[ -d "${RELEASE_DIR}" ]] || die "No existe RELEASE_DIR: ${RELEASE_DIR}"
    local f=""
    for f in release-manifest.json release.env SHA256SUMS; do
      [[ -f "${RELEASE_DIR}/${f}" ]] || die "Falta ${f} en RELEASE_DIR (${RELEASE_DIR})"
      cp "${RELEASE_DIR}/${f}" "${RELEASE_STAGE_DIR}/${f}"
    done
  elif command -v "${GH_BIN}" >/dev/null 2>&1 && { [[ -n "${GH_TOKEN:-}" ]] || "${GH_BIN}" auth status >/dev/null 2>&1; }; then
    if [[ -n "${RELEASE_TAG}" ]]; then
      "${GH_BIN}" release download "${RELEASE_TAG}" \
        -R "${GITHUB_REPO}" \
        -D "${RELEASE_STAGE_DIR}" \
        -p "release-manifest.json" \
        -p "release.env" \
        -p "SHA256SUMS" \
        --clobber
    else
      "${GH_BIN}" release download \
        -R "${GITHUB_REPO}" \
        -D "${RELEASE_STAGE_DIR}" \
        -p "release-manifest.json" \
        -p "release.env" \
        -p "SHA256SUMS" \
        --clobber
    fi
  else
    local base_url=""
    if [[ -n "${RELEASE_TAG}" ]]; then
      base_url="https://github.com/${GITHUB_REPO}/releases/download/${RELEASE_TAG}"
    else
      base_url="https://github.com/${GITHUB_REPO}/releases/latest/download"
    fi
    local f=""
    for f in release-manifest.json release.env SHA256SUMS; do
      "${CURL_BIN}" -fsSL "${base_url}/${f}" -o "${RELEASE_STAGE_DIR}/${f}"
    done
  fi

  [[ -f "${RELEASE_STAGE_DIR}/SHA256SUMS" ]] || die "Falta SHA256SUMS en release descargado."
  (
    cd "${RELEASE_STAGE_DIR}"
    sha256sum -c SHA256SUMS >/dev/null
  ) || die "Verificación SHA256SUMS del release falló."

  NEW_RELEASE_VERSION="$(read_env_var_from_file "${RELEASE_STAGE_DIR}/release.env" RELEASE_VERSION '')"
  NEW_RELEASE_SHA="$(read_env_var_from_file "${RELEASE_STAGE_DIR}/release.env" RELEASE_SHA '')"
  NEW_API_IMAGE="$(read_env_var_from_file "${RELEASE_STAGE_DIR}/release.env" API_IMAGE '')"
  NEW_WEB_IMAGE="$(read_env_var_from_file "${RELEASE_STAGE_DIR}/release.env" WEB_IMAGE '')"
  NEW_MCP_IMAGE="$(read_env_var_from_file "${RELEASE_STAGE_DIR}/release.env" MCP_IMAGE '')"

  "${PYTHON_BIN}" - "${RELEASE_STAGE_DIR}/release-manifest.json" "${NEW_API_IMAGE}" "${NEW_WEB_IMAGE}" "${NEW_MCP_IMAGE}" <<'PY' \
    || die "release-manifest.json inválido o no coincide con digests inmutables de release.env."
import json
import re
import sys
from pathlib import Path

manifest_path, api_img, web_img, mcp_img = sys.argv[1:5]
data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
if data.get("schema_version") != 1:
    sys.exit(1)

images = data.get("images") or {}
expected = {"api": api_img, "web": web_img, "mcp": mcp_img}
digest_re = re.compile(r"^ghcr\.io/[a-z0-9._-]+/lacasadeljean-(api|web|mcp)@sha256:[a-f0-9]{64}$")

for svc, ref in expected.items():
    if not ref or images.get(svc) != ref or not digest_re.match(ref):
        sys.exit(1)
PY
}

pull_and_verify_digest() {
  local image_ref="$1"
  [[ "${image_ref}" =~ ^ghcr\.io/[a-z0-9._-]+/lacasadeljean-(api|web|mcp)@sha256:[a-f0-9]{64}$ ]] \
    || die "Referencia de imagen no inmutable rechazada: ${image_ref}"

  "${DOCKER_BIN}" pull -q "${image_ref}"

  local repo_digests=""
  repo_digests="$("${DOCKER_BIN}" image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "${image_ref}" 2>/dev/null || true)"
  if ! printf '%s\n' "${repo_digests}" | grep -Fxq "${image_ref}"; then
    die "Digest local verificado no coincide con ${image_ref}"
  fi
}

wait_for_api_healthy() {
  local deadline=$(( $(date +%s) + HEALTH_TIMEOUT_SECONDS ))
  while (( $(date +%s) < deadline )); do
    local cid=""
    cid="$(API_IMAGE="${API_IMAGE:-${NEW_API_IMAGE}}" WEB_IMAGE="${WEB_IMAGE:-${NEW_WEB_IMAGE}}" MCP_IMAGE="${MCP_IMAGE:-${NEW_MCP_IMAGE}}" compose_cmd ps -q api 2>/dev/null || true)"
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

wait_for_service_running() {
  local service_name="$1"
  local timeout_secs="${2:-20}"
  local deadline=$(( $(date +%s) + timeout_secs ))
  while (( $(date +%s) < deadline )); do
    local cid=""
    cid="$(API_IMAGE="${API_IMAGE:-${NEW_API_IMAGE}}" WEB_IMAGE="${WEB_IMAGE:-${NEW_WEB_IMAGE}}" MCP_IMAGE="${MCP_IMAGE:-${NEW_MCP_IMAGE}}" compose_cmd ps -q "${service_name}" 2>/dev/null || true)"
    if [[ -n "${cid}" ]]; then
      local status=""
      status="$("${DOCKER_BIN}" inspect --format '{{.State.Status}}' "${cid}" 2>/dev/null || true)"
      if [[ "${status}" == "running" || "${status}" == "healthy" ]]; then
        return 0
      fi
    fi
    sleep 2
  done
  return 1
}

wait_for_approved_profile_services() {
  if has_approved_profile mcp || has_approved_profile hermes; then
    if ! wait_for_service_running mcp 20; then
      log "Servicio 'mcp' no alcanzó estado 'running'."
      return 1
    fi
  fi
  if has_approved_profile hermes; then
    if ! wait_for_service_running hermes 20; then
      log "Servicio 'hermes' no alcanzó estado 'running'."
      return 1
    fi
  fi
  return 0
}

run_smoke_gate() {
  if [[ "${ENABLE_PUBLIC_HTTPS_SMOKE}" == "true" && -n "${PROD_PUBLIC_URL}" ]]; then
    "${SMOKE_SCRIPT}" "${ENV_FILE}" "${PROD_PUBLIC_URL}"
  else
    log "Smoke HTTPS público omitido (ENABLE_PUBLIC_HTTPS_SMOKE=${ENABLE_PUBLIC_HTTPS_SMOKE}); validando loopback local."
    "${SMOKE_SCRIPT}" "${ENV_FILE}"
  fi
}

log "Verificando manifest y SHA256SUMS del release PROD para proyecto '${COMPOSE_PROJECT_NAME}'..."
fetch_and_verify_release

if [[ -f "${CURRENT_STATE_FILE}" ]]; then
  CUR_API="$(read_env_var_from_file "${CURRENT_STATE_FILE}" API_IMAGE '')"
  CUR_WEB="$(read_env_var_from_file "${CURRENT_STATE_FILE}" WEB_IMAGE '')"
  CUR_MCP="$(read_env_var_from_file "${CURRENT_STATE_FILE}" MCP_IMAGE '')"
  CUR_SHA="$(read_env_var_from_file "${CURRENT_STATE_FILE}" RELEASE_SHA '')"
  CUR_PROFILES="$(read_env_var_from_file "${CURRENT_STATE_FILE}" APPROVED_PROFILES '')"
  if [[ "${CUR_API}" == "${NEW_API_IMAGE}" && "${CUR_WEB}" == "${NEW_WEB_IMAGE}" && "${CUR_MCP}" == "${NEW_MCP_IMAGE}" && "${CUR_SHA}" == "${NEW_RELEASE_SHA}" && "${CUR_PROFILES}" == "${NORMALIZED_APPROVED_PROFILES}" ]]; then
    log "Sin cambios de digest, SHA ni perfiles (${NEW_API_IMAGE}); stack PROD al día."
    exit 0
  fi
fi

if [[ -z "${RELEASE_DIR}" && "${SYNC_REPO_ON_DEPLOY}" == "true" && -d "${REPO_ROOT}/.git" && -n "${NEW_RELEASE_SHA:-}" ]] && command -v "${GIT_BIN}" >/dev/null 2>&1; then
  log "Sincronizando checkout PROD (${REPO_ROOT}) al commit verificado ${NEW_RELEASE_SHA}..."
  "${GIT_BIN}" -c "safe.directory=${REPO_ROOT}" -C "${REPO_ROOT}" fetch --depth=1 origin "${NEW_RELEASE_SHA}" \
    || "${GIT_BIN}" -c "safe.directory=${REPO_ROOT}" -C "${REPO_ROOT}" fetch origin main
  "${GIT_BIN}" -c "safe.directory=${REPO_ROOT}" -C "${REPO_ROOT}" checkout --force "${NEW_RELEASE_SHA}"
fi

log "Descargando y verificando digests inmutables: api=${NEW_API_IMAGE}, web=${NEW_WEB_IMAGE}"
pull_and_verify_digest "${NEW_API_IMAGE}"
pull_and_verify_digest "${NEW_WEB_IMAGE}"
if has_approved_profile mcp || has_approved_profile hermes; then
  log "Descargando y verificando digest inmutable de perfil activo: mcp=${NEW_MCP_IMAGE}"
  pull_and_verify_digest "${NEW_MCP_IMAGE}"
fi

INITIAL_BOOTSTRAP="false"
if [[ "${PRE_DEPLOY_BACKUP}" == "true" ]]; then
  PG_CID="$(API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd ps -q postgres 2>/dev/null || true)"
  if [[ -n "${PG_CID}" ]]; then
    log "Ejecutando backup pre-activación (PostgreSQL + media)..."
    if ! COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME}" "${BACKUP_SCRIPT}" "${ENV_FILE}" "${BACKUP_ROOT}"; then
      die "Backup pre-activación falló; despliegue abortado sin modificar el stack."
    fi
  elif [[ -f "${CURRENT_STATE_FILE}" ]]; then
    die "Contenedor postgres no está en ejecución para backup pre-activación; despliegue abortado."
  else
    INITIAL_BOOTSTRAP="true"
    log "Bootstrap inicial sin contenedor postgres previo; se omite backup pre-activación en esta primera creación."
  fi
fi

if [[ -f "${CURRENT_STATE_FILE}" ]]; then
  cp "${CURRENT_STATE_FILE}" "${PREVIOUS_STATE_FILE}"
fi

rollback_previous() {
  if [[ ! -f "${PREVIOUS_STATE_FILE}" ]]; then
    die "Fallo en activación/health/smoke gate y no existe previous_release.env para rollback automático."
  fi
  local prev_api prev_web prev_mcp
  prev_api="$(read_env_var_from_file "${PREVIOUS_STATE_FILE}" API_IMAGE '')"
  prev_web="$(read_env_var_from_file "${PREVIOUS_STATE_FILE}" WEB_IMAGE '')"
  prev_mcp="$(read_env_var_from_file "${PREVIOUS_STATE_FILE}" MCP_IMAGE '')"

  log "Iniciando ROLLBACK automático a digests previos: api=${prev_api}, web=${prev_web}, mcp=${prev_mcp}"
  API_IMAGE="${prev_api}" WEB_IMAGE="${prev_web}" MCP_IMAGE="${prev_mcp}" compose_cmd up -d --no-build --remove-orphans
  wait_for_api_healthy || die "Rollback falló en healthcheck de api."
  run_smoke_gate || die "Rollback falló en smoke_prod.sh."
  cp "${PREVIOUS_STATE_FILE}" "${CURRENT_STATE_FILE}"
  die "Despliegue fallido; rollback automático completado y verificado."
}

if ! API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd up -d --no-build --remove-orphans; then
  rollback_previous
fi

if has_approved_profile hermes; then
  log "Recreando hermes_init/hermes para cargar plugin y configuración actualizados..."
  if ! API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd up -d --no-build --force-recreate hermes_init hermes; then
    rollback_previous
  fi
fi

if ! wait_for_api_healthy; then
  log "Healthcheck de api expiró tras ${HEALTH_TIMEOUT_SECONDS}s."
  rollback_previous
fi

if ! wait_for_approved_profile_services; then
  log "Servicios de perfiles aprobados no quedaron en estado running."
  rollback_previous
fi

log "Aplicando migraciones Alembic pendientes en API..."
if ! API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd exec -T api alembic upgrade head; then
  log "Migración Alembic falló."
  rollback_previous
fi

log "Asegurando permisos de escritura en /app/storage/media para appuser (100:101)..."
if ! API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd exec -T -u 0:0 api sh -c 'mkdir -p /app/storage/media/products && chown -R 100:101 /app/storage/media'; then
  log "No se pudieron asegurar permisos de /app/storage/media."
  rollback_previous
fi
if ! API_IMAGE="${NEW_API_IMAGE}" WEB_IMAGE="${NEW_WEB_IMAGE}" MCP_IMAGE="${NEW_MCP_IMAGE}" compose_cmd exec -T api test -w /app/storage/media; then
  log "/app/storage/media no es escribible por appuser tras ajustar permisos."
  rollback_previous
fi

if ! run_smoke_gate; then
  log "Smoke check de PROD falló."
  rollback_previous
fi

cat > "${CURRENT_STATE_FILE}.tmp" <<EOF
UPDATED_AT_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)
RELEASE_VERSION=${NEW_RELEASE_VERSION}
RELEASE_SHA=${NEW_RELEASE_SHA}
APPROVED_PROFILES=${NORMALIZED_APPROVED_PROFILES}
API_IMAGE=${NEW_API_IMAGE}
WEB_IMAGE=${NEW_WEB_IMAGE}
MCP_IMAGE=${NEW_MCP_IMAGE}
EOF
mv "${CURRENT_STATE_FILE}.tmp" "${CURRENT_STATE_FILE}"

if [[ "${INITIAL_BOOTSTRAP}" == "true" ]]; then
  log "Ejecutando backup inicial post-bootstrap (PostgreSQL + media)..."
  if ! COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME}" "${BACKUP_SCRIPT}" "${ENV_FILE}" "${BACKUP_ROOT}"; then
    die "Bootstrap completado pero el backup inicial post-bootstrap falló; revise antes de habilitar autodeploy."
  fi
fi

log "Despliegue PROD completado y verificado correctamente (release=${NEW_RELEASE_VERSION})."

#!/usr/bin/env bash
# Actualizador automático seguro para PROD V2 (ejecutado por systemd timer).
# Comprueba releases aprobadas (`prod-*`) en GitHub Releases, valida manifest
# e imágenes inmutables (@sha256:...), toma backup previo, actualiza el stack
# `lacasadeljean-prod` sin tocar DEV ni otros contenedores, ejecuta smoke checks
# y realiza rollback automático de imágenes si falla la activación o el smoke.
#
# Reglas estrictas:
# - NUNCA usar `source` sobre archivos `.env`.
# - NUNCA desplegar tags mutables ni releases en draft/prerelease/no-main.
# - NUNCA tocar contenedores fuera de `-p lacasadeljean-prod`.
# - NUNCA ejecutar `docker system prune -a`.

set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${REPO_DIR:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
ENV_FILE="${ENV_FILE:-${REPO_DIR}/infra/env/prod.env}"
STATE_DIR="${STATE_DIR:-/var/lib/lacasadeljean-prod}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/lacasadeljean}"
LOCK_FILE="${LOCK_FILE:-/run/lock/lacasadeljean-prod-updater.lock}"
GITHUB_REPO="${GITHUB_REPO:-Kevin2523/LaCasaDelJean}"
ALLOWED_IMAGE_OWNER="${ALLOWED_IMAGE_OWNER:-kevin2523}"
COMPOSE_PROFILES="${COMPOSE_PROFILES:-}"
SMOKE_RETRIES="${SMOKE_RETRIES:-12}"
SMOKE_INTERVAL_SECONDS="${SMOKE_INTERVAL_SECONDS:-5}"
DRY_RUN="${DRY_RUN:-false}"

log() {
  printf '[%s] [prod-updater] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

die() {
  log "ERROR: $*" >&2
  exit 1
}

read_env_value() {
  local file="$1"
  local key="$2"
  awk -F'=' -v k="${key}" '
    $0 ~ "^[[:space:]]*" k "[[:space:]]*=" {
      val = substr($0, index($0, "=") + 1)
      gsub(/\r$/, "", val)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
      gsub(/^["\047]|["\047]$/, "", val)
      last = val
    }
    END { print last }
  ' "${file}"
}

validate_env_file() {
  local file="$1"
  [[ -f "${file}" ]] || die "No existe ENV_FILE: ${file}"

  if grep -qE '^[A-Z0-9_]+=.*CHANGE_ME_' "${file}"; then
    die "ENV_FILE (${file}) aún contiene placeholders CHANGE_ME_."
  fi

  local project_name
  project_name="$(read_env_value "${file}" "COMPOSE_PROJECT_NAME")"
  [[ "${project_name}" == "lacasadeljean-prod" ]] || \
    die "COMPOSE_PROJECT_NAME debe ser 'lacasadeljean-prod' (actual: '${project_name}')."

  local app_env
  app_env="$(read_env_value "${file}" "APP_ENV")"
  [[ "${app_env}" == "production" ]] || \
    die "APP_ENV debe ser 'production' (actual: '${app_env}')."
}

build_compose_base_cmd() {
  local release_env="$1"
  COMPOSE_CMD=(
    docker compose
    -f "${REPO_DIR}/docker-compose.yml"
    -f "${REPO_DIR}/docker-compose.prod.yml"
    -p lacasadeljean-prod
    --env-file "${ENV_FILE}"
    --env-file "${release_env}"
  )
  if [[ -n "${COMPOSE_PROFILES}" ]]; then
    local IFS=','
    read -r -a profiles <<< "${COMPOSE_PROFILES}"
    for prof in "${profiles[@]}"; do
      prof="$(printf '%s' "${prof}" | tr -d '[:space:]')"
      [[ -n "${prof}" ]] && COMPOSE_CMD+=(--profile "${prof}")
    done
  fi
}

run_smoke_with_retry() {
  local public_url="$1"
  local attempt=1
  while (( attempt <= SMOKE_RETRIES )); do
    if "${REPO_DIR}/infra/scripts/smoke_prod.sh" "${ENV_FILE}" "${public_url}"; then
      return 0
    fi
    log "Smoke check intento ${attempt}/${SMOKE_RETRIES} falló; esperando ${SMOKE_INTERVAL_SECONDS}s..."
    sleep "${SMOKE_INTERVAL_SECONDS}"
    (( attempt++ ))
  done
  return 1
}

fetch_latest_approved_release_json() {
  local api_url="https://api.github.com/repos/${GITHUB_REPO}/releases?per_page=15"
  local -a curl_args=(-fsSL -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28")
  if [[ -n "${GITHUB_TOKEN_FILE:-}" && -f "${GITHUB_TOKEN_FILE}" ]]; then
    local token
    token="$(tr -d '[:space:]' < "${GITHUB_TOKEN_FILE}")"
    if [[ -n "${token}" ]]; then
      curl_args+=(-H "Authorization: Bearer ${token}")
    fi
  fi
  curl "${curl_args[@]}" "${api_url}"
}

download_release_asset() {
  local url="$1"
  local dest="$2"
  local -a curl_args=(-fsSL -H "Accept: application/octet-stream")
  if [[ -n "${GITHUB_TOKEN_FILE:-}" && -f "${GITHUB_TOKEN_FILE}" ]]; then
    local token
    token="$(tr -d '[:space:]' < "${GITHUB_TOKEN_FILE}")"
    if [[ -n "${token}" ]]; then
      curl_args+=(-H "Authorization: Bearer ${token}")
    fi
  fi
  curl "${curl_args[@]}" "${url}" -o "${dest}"
}

validate_release_bundle() {
  local work_dir="$1"
  local expected_tag="$2"
  local manifest="${work_dir}/release-manifest.json"
  local rel_env="${work_dir}/release.env"
  local sums="${work_dir}/SHA256SUMS"

  [[ -f "${manifest}" ]] || die "Falta release-manifest.json en release ${expected_tag}"
  [[ -f "${rel_env}" ]] || die "Falta release.env en release ${expected_tag}"

  if [[ -f "${sums}" ]]; then
    (cd "${work_dir}" && sha256sum -c SHA256SUMS) || die "Falló verificación SHA256SUMS en ${expected_tag}"
  fi

  python3 - "${manifest}" "${rel_env}" "${ALLOWED_IMAGE_OWNER}" "${expected_tag}" <<'PY'
import json
import re
import sys
from pathlib import Path

manifest_path, rel_env_path, owner, expected_tag = sys.argv[1:5]
data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))

if data.get("schema_version") != 1:
    raise SystemExit(f"schema_version inválido: {data.get('schema_version')}")
if data.get("git_ref") != "main":
    raise SystemExit(f"git_ref debe ser 'main', recibido: {data.get('git_ref')}")

version = str(data.get("version", ""))
git_sha = str(data.get("git_sha", ""))
if not re.fullmatch(r"sha-[a-f0-9]{7,12}", version):
    raise SystemExit(f"version inválida: {version}")
if not re.fullmatch(r"[a-f0-9]{40}", git_sha):
    raise SystemExit(f"git_sha inválido: {git_sha}")
if expected_tag != f"prod-{git_sha[:12]}":
    raise SystemExit(f"Tag {expected_tag} no coincide con git_sha {git_sha}")

images = data.get("images") or {}
digest_re = re.compile(
    rf"^ghcr\.io/{re.escape(owner.lower())}/lacasadeljean-(api|web|mcp)@sha256:[a-f0-9]{{64}}$"
)
for svc in ("api", "web", "mcp"):
    ref = str(images.get(svc, ""))
    m = digest_re.fullmatch(ref)
    if not m or m.group(1) != svc:
        raise SystemExit(f"Referencia de imagen no aprobada o mutable para {svc}: {ref}")

env_map = {}
for line in Path(rel_env_path).read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env_map[k.strip()] = v.strip()

if env_map.get("RELEASE_VERSION") != version:
    raise SystemExit("RELEASE_VERSION en release.env no coincide con release-manifest.json")
if env_map.get("RELEASE_SHA") != git_sha:
    raise SystemExit("RELEASE_SHA en release.env no coincide con release-manifest.json")
if env_map.get("API_IMAGE") != images["api"]:
    raise SystemExit("API_IMAGE en release.env no coincide con release-manifest.json")
if env_map.get("WEB_IMAGE") != images["web"]:
    raise SystemExit("WEB_IMAGE en release.env no coincide con release-manifest.json")
if env_map.get("MCP_IMAGE") != images["mcp"]:
    raise SystemExit("MCP_IMAGE en release.env no coincide con release-manifest.json")
PY
}

main() {
  if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN="true"
  fi

  mkdir -p "$(dirname "${LOCK_FILE}")" "${STATE_DIR}"
  exec 200>"${LOCK_FILE}"
  if ! flock -n 200; then
    log "Otra ejecución del actualizador ya tiene el lock (${LOCK_FILE}); saliendo."
    exit 0
  fi

  validate_env_file "${ENV_FILE}"

  for cmd in docker curl python3 flock sha256sum; do
    command -v "${cmd}" >/dev/null 2>&1 || die "Falta comando requerido: ${cmd}"
  done

  log "Consultando releases aprobadas (prod-*) en ${GITHUB_REPO}..."
  local releases_json
  releases_json="$(fetch_latest_approved_release_json)"

  local selected_info
  selected_info="$(
    python3 -c '
import json, sys
releases = json.load(sys.stdin)
for rel in releases:
    if rel.get("draft") or rel.get("prerelease"):
        continue
    tag = str(rel.get("tag_name", ""))
    if not tag.startswith("prod-"):
        continue
    assets = {a["name"]: a["url"] for a in rel.get("assets", [])}
    if "release-manifest.json" in assets and "release.env" in assets:
        print(tag)
        print(assets["release-manifest.json"])
        print(assets["release.env"])
        print(assets.get("SHA256SUMS", ""))
        sys.exit(0)
sys.exit(2)
' <<< "${releases_json}"
  )" || {
    local rc=$?
    if [[ "${rc}" -eq 2 ]]; then
      log "No hay releases PROD aprobadas (prod-*) con manifest disponibles aún."
      exit 0
    fi
    die "Error procesando respuesta de GitHub Releases."
  }

  local tag manifest_url rel_env_url sums_url
  tag="$(printf '%s\n' "${selected_info}" | sed -n '1p')"
  manifest_url="$(printf '%s\n' "${selected_info}" | sed -n '2p')"
  rel_env_url="$(printf '%s\n' "${selected_info}" | sed -n '3p')"
  sums_url="$(printf '%s\n' "${selected_info}" | sed -n '4p')"

  local current_release_file="${STATE_DIR}/current_release.env"
  local previous_release_file="${STATE_DIR}/previous_release.env"
  local work_dir
  work_dir="$(mktemp -d)"
  trap 'rm -rf "${work_dir}"' EXIT

  download_release_asset "${manifest_url}" "${work_dir}/release-manifest.json"
  download_release_asset "${rel_env_url}" "${work_dir}/release.env"
  if [[ -n "${sums_url}" ]]; then
    download_release_asset "${sums_url}" "${work_dir}/SHA256SUMS"
  fi

  validate_release_bundle "${work_dir}" "${tag}"

  local target_version target_sha
  target_version="$(read_env_value "${work_dir}/release.env" "RELEASE_VERSION")"
  target_sha="$(read_env_value "${work_dir}/release.env" "RELEASE_SHA")"

  if [[ -f "${current_release_file}" ]]; then
    local current_version current_sha
    current_version="$(read_env_value "${current_release_file}" "RELEASE_VERSION")"
    current_sha="$(read_env_value "${current_release_file}" "RELEASE_SHA")"
    if [[ "${current_version}" == "${target_version}" && "${current_sha}" == "${target_sha}" ]]; then
      log "PROD ya está en la release aprobada ${tag} (${target_version}). Sin cambios."
      exit 0
    fi
  fi

  log "Nueva release aprobada detectada: ${tag} (${target_version}, sha=${target_sha})."
  if [[ "${DRY_RUN}" == "true" ]]; then
    log "DRY_RUN=true: validación completada; no se descargan imágenes ni se modifica PROD."
    exit 0
  fi

  build_compose_base_cmd "${work_dir}/release.env"
  log "Descargando imágenes inmutables desde GHCR (sin tocar contenedores en ejecución)..."
  "${COMPOSE_CMD[@]}" pull api web mcp

  if docker ps --format '{{.Names}}' | grep -q '^lacasadeljean-prod-postgres-'; then
    log "Ejecutando backup pre-despliegue antes de activar ${tag}..."
    "${REPO_DIR}/infra/scripts/backup_stack.sh" "${ENV_FILE}" "${BACKUP_ROOT}"
  else
    log "No se detectó contenedor postgres previo en lacasadeljean-prod; omitiendo backup pre-despliegue."
  fi

  local had_previous="false"
  if [[ -f "${current_release_file}" ]]; then
    cp "${current_release_file}" "${previous_release_file}"
    chmod 600 "${previous_release_file}"
    had_previous="true"
  fi

  local prod_public_url
  prod_public_url="$(read_env_value "${ENV_FILE}" "PROD_PUBLIC_URL")"

  log "Activando release ${tag} en proyecto lacasadeljean-prod (--no-build)..."
  if ! "${COMPOSE_CMD[@]}" up -d --no-build --remove-orphans || ! run_smoke_with_retry "${prod_public_url}"; then
    log "FALLO en activación o smoke check para ${tag}."
    if [[ "${had_previous}" == "true" ]]; then
      log "Iniciando rollback automático de imágenes a release previa..."
      build_compose_base_cmd "${previous_release_file}"
      "${COMPOSE_CMD[@]}" up -d --no-build --remove-orphans
      run_smoke_with_retry "${prod_public_url}" || die "Rollback automático completado pero smoke check sigue fallando; revisar backups en ${BACKUP_ROOT}."
      die "Despliegue de ${tag} falló; rollback automático de imágenes ejecutado correctamente."
    fi
    die "Despliegue de ${tag} falló y no había release previa registrada; revisar logs y backups en ${BACKUP_ROOT}."
  fi

  cp "${work_dir}/release.env" "${current_release_file}.tmp"
  chmod 600 "${current_release_file}.tmp"
  mv "${current_release_file}.tmp" "${current_release_file}"

  cp "${work_dir}/release-manifest.json" "${STATE_DIR}/current_manifest.json"
  chmod 600 "${STATE_DIR}/current_manifest.json"

  log "Despliegue de PROD completado y verificado para ${tag} (${target_version})."
}

main "$@"

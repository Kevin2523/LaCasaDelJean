#!/usr/bin/env bash
# Backup reproducible de PostgreSQL + volumen media para un stack aislado (DEV o PROD).
# Uso:
#   sudo ./infra/scripts/backup_stack.sh [ENV_FILE] [BACKUP_ROOT]
# Por defecto:
#   ENV_FILE=infra/env/prod.env
#   BACKUP_ROOT=/var/backups/lacasadeljean
#
# Garantías de seguridad:
# - Nunca hace `source` de archivos .env ni imprime secretos.
# - Usa umask 077 para proteger dumps con permisos restrictivos.
# - Verifica integridad de postgres.dump (pg_restore -l) y media.tar.gz (tar -tzf)
#   y genera SHA256SUMS + manifest.txt sin credenciales.

set -euo pipefail

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
ENV_FILE="${1:-${ENV_FILE:-${REPO_ROOT}/infra/env/prod.env}}"
BACKUP_ROOT="${2:-${BACKUP_ROOT:-/var/backups/lacasadeljean}}"
DOCKER_BIN="${DOCKER_BIN:-docker}"

die() {
  printf 'ERROR: %s\n' "$1" >&2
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

[[ -f "${COMPOSE_FILE}" ]] || die "No se encontró Compose file: ${COMPOSE_FILE}"
[[ -f "${ENV_FILE}" ]] || die "No se encontró ENV_FILE: ${ENV_FILE}"

COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-$(read_env_var COMPOSE_PROJECT_NAME lacasadeljean-prod)}"
POSTGRES_DB="$(read_env_var POSTGRES_DB lacasadeljean_prod)"
POSTGRES_USER="$(read_env_var POSTGRES_USER lcdj_prod)"
MEDIA_VOLUME="${COMPOSE_PROJECT_NAME}_media_data"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="${BACKUP_ROOT}/${COMPOSE_PROJECT_NAME}/${TIMESTAMP}"
mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

echo "[backup] Proyecto=${COMPOSE_PROJECT_NAME} DB=${POSTGRES_DB} Destino=${BACKUP_DIR}"

echo "[1/4] Generando dump lógico PostgreSQL (custom format)..."
"${DOCKER_BIN}" compose \
  -f "${COMPOSE_FILE}" \
  -p "${COMPOSE_PROJECT_NAME}" \
  --env-file "${ENV_FILE}" \
  exec -T postgres \
  pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc --no-owner --no-privileges \
  > "${BACKUP_DIR}/postgres.dump"

echo "[2/4] Verificando catálogo de postgres.dump..."
"${DOCKER_BIN}" compose \
  -f "${COMPOSE_FILE}" \
  -p "${COMPOSE_PROJECT_NAME}" \
  --env-file "${ENV_FILE}" \
  exec -T postgres \
  pg_restore -l < "${BACKUP_DIR}/postgres.dump" > "${BACKUP_DIR}/postgres.toc"

echo "[3/4] Respaldando volumen de media (${MEDIA_VOLUME})..."
"${DOCKER_BIN}" volume inspect "${MEDIA_VOLUME}" >/dev/null 2>&1 \
  || die "No existe el volumen Docker de media: ${MEDIA_VOLUME}"

"${DOCKER_BIN}" run --rm \
  -v "${MEDIA_VOLUME}:/media:ro" \
  -v "${BACKUP_DIR}:/backup" \
  alpine:3.20 \
  tar -czf /backup/media.tar.gz -C /media .

tar -tzf "${BACKUP_DIR}/media.tar.gz" >/dev/null

echo "[4/4] Generando manifest.txt y SHA256SUMS..."
GIT_SHA="$(git -C "${REPO_ROOT}" rev-parse --short HEAD 2>/dev/null || echo 'unknown')"
cat > "${BACKUP_DIR}/manifest.txt" <<EOF
timestamp_utc=${TIMESTAMP}
compose_project=${COMPOSE_PROJECT_NAME}
postgres_db=${POSTGRES_DB}
media_volume=${MEDIA_VOLUME}
git_sha=${GIT_SHA}
EOF

(
  cd "${BACKUP_DIR}"
  sha256sum postgres.dump media.tar.gz > SHA256SUMS
)

echo "[backup] Completado correctamente en: ${BACKUP_DIR}"

#!/usr/bin/env bash
# Restore en entorno AISLADO para validar backups de PostgreSQL + media sin tocar PROD.
# Uso:
#   sudo ./infra/scripts/restore_isolated.sh <BACKUP_DIR> [TARGET_PROJECT]
# Ejemplo:
#   sudo ./infra/scripts/restore_isolated.sh /var/backups/lacasadeljean/lacasadeljean-prod/20261202T180000Z lacasadeljean-restore-verify
#
# Garantías de seguridad:
# - RECHAZA cualquier intento de apuntar a 'lacasadeljean-prod' o 'lacasadeljean_prod'.
# - Verifica SHA256SUMS antes de restaurar.
# - Levanta un PostgreSQL efímero aislado con env temporal (sin secretos de PROD).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
DOCKER_BIN="${DOCKER_BIN:-docker}"

BACKUP_DIR="${1:-}"
TARGET_PROJECT="${2:-lacasadeljean-restore-verify}"
TARGET_DB="lacasadeljean_restore_verify"
TARGET_USER="lcdj_restore_verify"

die() {
  printf 'ERROR: %s\n' "$1" >&2
  exit 1
}

[[ -n "${BACKUP_DIR}" ]] || die "Uso: $0 <BACKUP_DIR> [TARGET_PROJECT]"
[[ -d "${BACKUP_DIR}" ]] || die "No existe BACKUP_DIR: ${BACKUP_DIR}"
[[ -f "${BACKUP_DIR}/postgres.dump" ]] || die "Falta postgres.dump en ${BACKUP_DIR}"
[[ -f "${BACKUP_DIR}/media.tar.gz" ]] || die "Falta media.tar.gz en ${BACKUP_DIR}"
[[ -f "${BACKUP_DIR}/SHA256SUMS" ]] || die "Falta SHA256SUMS en ${BACKUP_DIR}"

if [[ "${TARGET_PROJECT}" == "lacasadeljean-prod" || "${TARGET_PROJECT}" == *"prod"* ]]; then
  die "TARGET_PROJECT no puede ser 'lacasadeljean-prod' ni contener 'prod'. Use un proyecto aislado."
fi

if [[ "${TARGET_DB}" == "lacasadeljean_prod" ]]; then
  die "TARGET_DB no puede ser 'lacasadeljean_prod'."
fi

echo "[1/5] Verificando integridad SHA256SUMS..."
(
  cd "${BACKUP_DIR}"
  sha256sum -c SHA256SUMS
)

TMP_ENV="$(mktemp)"
chmod 600 "${TMP_ENV}"
trap 'rm -f "${TMP_ENV}"' EXIT

EPHEMERAL_PW="restore_verify_$(date +%s)_$$"
cat > "${TMP_ENV}" <<EOF
COMPOSE_PROJECT_NAME=${TARGET_PROJECT}
POSTGRES_DB=${TARGET_DB}
POSTGRES_USER=${TARGET_USER}
POSTGRES_PASSWORD=${EPHEMERAL_PW}
DATABASE_URL=postgresql+psycopg://${TARGET_USER}:${EPHEMERAL_PW}@postgres:5432/${TARGET_DB}
WEB_PORT=4299
API_PORT=8099
EOF

echo "[2/5] Levantando PostgreSQL aislado en proyecto '${TARGET_PROJECT}'..."
"${DOCKER_BIN}" compose -f "${COMPOSE_FILE}" -p "${TARGET_PROJECT}" --env-file "${TMP_ENV}" up -d postgres

echo "[3/5] Esperando a que PostgreSQL aislado esté saludable..."
for _ in $(seq 1 30); do
  if "${DOCKER_BIN}" compose -f "${COMPOSE_FILE}" -p "${TARGET_PROJECT}" --env-file "${TMP_ENV}" \
    exec -T postgres pg_isready -U "${TARGET_USER}" -d "${TARGET_DB}" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "[4/5] Restaurando postgres.dump en '${TARGET_DB}'..."
"${DOCKER_BIN}" compose -f "${COMPOSE_FILE}" -p "${TARGET_PROJECT}" --env-file "${TMP_ENV}" \
  exec -T postgres pg_restore -U "${TARGET_USER}" -d "${TARGET_DB}" --clean --if-exists --no-owner --no-privileges \
  < "${BACKUP_DIR}/postgres.dump"

TABLE_COUNT="$(
  "${DOCKER_BIN}" compose -f "${COMPOSE_FILE}" -p "${TARGET_PROJECT}" --env-file "${TMP_ENV}" \
    exec -T postgres psql -U "${TARGET_USER}" -d "${TARGET_DB}" -tAc \
    "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';"
)"
echo "[restore-verify] Tablas públicas restauradas: ${TABLE_COUNT}"

echo "[5/5] Restaurando media.tar.gz en volumen aislado '${TARGET_PROJECT}_media_data'..."
"${DOCKER_BIN}" volume create "${TARGET_PROJECT}_media_data" >/dev/null
"${DOCKER_BIN}" run --rm \
  -v "${TARGET_PROJECT}_media_data:/media" \
  -v "${BACKUP_DIR}:/backup:ro" \
  alpine:3.20 \
  sh -c 'rm -rf /media/* && tar -xzf /backup/media.tar.gz -C /media && find /media -type f | wc -l'

echo "[restore-verify] Restore aislado completado. Para limpiar el entorno efímero:"
echo "  ${DOCKER_BIN} compose -f ${COMPOSE_FILE} -p ${TARGET_PROJECT} --env-file ${TMP_ENV} down -v"

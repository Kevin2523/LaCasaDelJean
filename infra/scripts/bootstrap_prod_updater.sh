#!/usr/bin/env bash
# Bootstrap único e idempotente del systemd timer de PROD V2 en Ubuntu.
# Instala unidades systemd, crea directorios con permisos restrictivos,
# valida `infra/env/prod.env` y configura acceso de solo lectura a GHCR
# sin almacenar secretos en Git ni en argumentos de línea de comandos.
#
# Uso (como root/sudo en el host Ubuntu, solo tras aprobar go-live de PROD):
#   sudo ./infra/scripts/bootstrap_prod_updater.sh [--enable-now] [--skip-docker-login]

set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${REPO_DIR:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
PROD_ENV_FILE="${PROD_ENV_FILE:-${REPO_DIR}/infra/env/prod.env}"
ETC_DIR="/etc/lacasadeljean-prod"
STATE_DIR="/var/lib/lacasadeljean-prod"
BACKUP_ROOT="/var/backups/lacasadeljean"
SYSTEMD_DIR="/etc/systemd/system"

ENABLE_NOW="false"
SKIP_DOCKER_LOGIN="false"

for arg in "$@"; do
  case "${arg}" in
    --enable-now) ENABLE_NOW="true" ;;
    --skip-docker-login) SKIP_DOCKER_LOGIN="true" ;;
    *)
      echo "Argumento no reconocido: ${arg}" >&2
      echo "Uso: $0 [--enable-now] [--skip-docker-login]" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: ejecutar como root (sudo)." >&2
  exit 1
fi

if [[ ! -f "${PROD_ENV_FILE}" ]]; then
  echo "ERROR: falta ${PROD_ENV_FILE}. Copiar infra/env/prod.env.example y reemplazar CHANGE_ME_*." >&2
  exit 1
fi

if grep -qE '^[A-Z0-9_]+=.*CHANGE_ME_' "${PROD_ENV_FILE}"; then
  echo "ERROR: ${PROD_ENV_FILE} todavía contiene placeholders CHANGE_ME_*." >&2
  exit 1
fi

mkdir -p "${ETC_DIR}" "${STATE_DIR}" "${BACKUP_ROOT}"
chmod 700 "${ETC_DIR}" "${STATE_DIR}" "${BACKUP_ROOT}"

if [[ ! -f "${ETC_DIR}/updater.env" ]]; then
  cp "${REPO_DIR}/infra/systemd/updater.env.example" "${ETC_DIR}/updater.env"
  chmod 600 "${ETC_DIR}/updater.env"
  echo "Creado ${ETC_DIR}/updater.env (revisar valores antes de activar)."
else
  chmod 600 "${ETC_DIR}/updater.env"
  echo "Conservando ${ETC_DIR}/updater.env existente."
fi

if [[ "${SKIP_DOCKER_LOGIN}" != "true" ]]; then
  GHCR_USER="${GHCR_USER:-Kevin2523}"
  GHCR_TOKEN_FILE="${ETC_DIR}/ghcr.token"
  if [[ -f "${GHCR_TOKEN_FILE}" ]]; then
    chmod 600 "${GHCR_TOKEN_FILE}"
    docker login ghcr.io --username "${GHCR_USER}" --password-stdin < "${GHCR_TOKEN_FILE}"
  elif [[ -t 0 ]]; then
    read -r -s -p "Token PAT read:packages para GHCR (${GHCR_USER}): " GHCR_TOKEN
    echo ""
    printf '%s' "${GHCR_TOKEN}" | docker login ghcr.io --username "${GHCR_USER}" --password-stdin
    unset GHCR_TOKEN
  else
    echo "AVISO: no hay ${GHCR_TOKEN_FILE} ni TTY; omitiendo docker login ghcr.io (necesario si el paquete es privado)."
  fi
fi

chmod +x \
  "${REPO_DIR}/infra/scripts/prod_auto_update.sh" \
  "${REPO_DIR}/infra/scripts/backup_stack.sh" \
  "${REPO_DIR}/infra/scripts/restore_isolated.sh" \
  "${REPO_DIR}/infra/scripts/smoke_prod.sh"

install -m 0644 "${REPO_DIR}/infra/systemd/lacasadeljean-prod-updater.service" "${SYSTEMD_DIR}/lacasadeljean-prod-updater.service"
install -m 0644 "${REPO_DIR}/infra/systemd/lacasadeljean-prod-updater.timer" "${SYSTEMD_DIR}/lacasadeljean-prod-updater.timer"

systemctl daemon-reload
if [[ "${ENABLE_NOW}" == "true" ]]; then
  systemctl enable --now lacasadeljean-prod-updater.timer
  echo "Timer habilitado y arrancado: lacasadeljean-prod-updater.timer"
else
  systemctl enable lacasadeljean-prod-updater.timer
  echo "Timer habilitado (sin arrancar aún). Para iniciar: sudo systemctl start lacasadeljean-prod-updater.timer"
fi

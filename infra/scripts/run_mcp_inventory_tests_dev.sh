#!/usr/bin/env bash
# Safe, reproducible Docker-based runner for services/mcp/tests/test_mcp_inventory.py on Ubuntu DEV (Issue #15).
#
# Usage (derive DATABASE_URL in memory from infra/env/dev.env without printing
# credentials or placing passwords in shell history / sudo argv):
#   (
#     set -euo pipefail
#     base_url="$(awk -F= '/^[[:space:]]*DATABASE_URL[[:space:]]*=/{val=substr($0,index($0,"=")+1); gsub(/\r$/,"",val); gsub(/^[[:space:]]+|[[:space:]]+$/,"",val); gsub(/^["'\'']|["'\'']$/,"",val); last=val} END{print last}' infra/env/dev.env)"
#     export DATABASE_URL="${base_url%/*}/lacasadeljean_dev_test"
#     sudo --preserve-env=DATABASE_URL ./infra/scripts/run_mcp_inventory_tests_dev.sh
#   )
# Do NOT type database credentials inline on the command line.
#
# Safety guarantees:
# - Rejects missing or non-test DATABASE_URL BEFORE starting Docker (fixtures run Alembic downgrade/upgrade).
# - Only allows database name 'lacasadeljean_dev_test' (never live DEV/PROD databases).
# - Never prints DATABASE_URL or credentials in stdout, stderr, or container argv.
# - Mounts the repository checkout read-only at /workspace:ro.
# - Uses a disposable API container (--rm --no-deps) and installs missing MCP
#   test deps into a disposable executable anonymous volume (/opt/mcp-test-deps)
#   because Compose tmpfs /tmp is mounted noexec (prevents .so mmap failures).
# - Runs the disposable container as root (0:0) only to write to the anonymous
#   volume; --rm cleans up both the container and anonymous volume on exit.
# - Makes zero host apt/pip/venv changes and zero changes to live DEV database.

set -euo pipefail

ALLOWED_TEST_DB="lacasadeljean_dev_test"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/infra/env/dev.env}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-lacasadeljean-dev}"
DOCKER_BIN="${DOCKER_BIN:-docker}"

die() {
  printf 'ERROR: %s\n' "$1" >&2
  exit 1
}

validate_database_url() {
  local raw_url="${DATABASE_URL:-}"
  if [[ -z "${raw_url}" ]]; then
    die "DATABASE_URL must be set and point ONLY to database '${ALLOWED_TEST_DB}'."
  fi

  # Reject whitespace or control characters without echoing the URL.
  if [[ "${raw_url}" =~ [[:space:]] ]]; then
    die "DATABASE_URL contains whitespace characters. Refusing to run."
  fi

  case "${raw_url}" in
    postgresql+psycopg://* | postgresql://*)
      ;;
    *)
      die "DATABASE_URL must use a PostgreSQL scheme (postgresql+psycopg:// or postgresql://)."
      ;;
  esac

  local without_scheme="${raw_url#*://}"
  if [[ "${without_scheme}" != */* ]]; then
    die "DATABASE_URL is missing a database name. Must target '${ALLOWED_TEST_DB}'."
  fi

  local path_part="${without_scheme#*/}"
  local db_name="${path_part%%\?*}"
  db_name="${db_name%%#*}"

  if [[ "${db_name}" != "${ALLOWED_TEST_DB}" ]]; then
    die "DATABASE_URL must target ONLY database '${ALLOWED_TEST_DB}' because test fixtures downgrade/upgrade schema. Refusing to run."
  fi
}

validate_database_url

if [[ ! -f "${COMPOSE_FILE}" ]]; then
  die "Compose file not found: ${COMPOSE_FILE}"
fi

if [[ ! -f "${ENV_FILE}" ]]; then
  die "Env file not found: ${ENV_FILE} (set ENV_FILE to override)."
fi

export COMPOSE_PROJECT_NAME

echo "[mcp-test-runner] Validated DATABASE_URL target ('${ALLOWED_TEST_DB}')."
echo "[mcp-test-runner] Launching disposable '${COMPOSE_PROJECT_NAME}' api container with read-only repo mount..."

"${DOCKER_BIN}" compose \
  -p "${COMPOSE_PROJECT_NAME}" \
  -f "${COMPOSE_FILE}" \
  --env-file "${ENV_FILE}" \
  run \
  --rm \
  --no-deps \
  -T \
  --user 0:0 \
  -v "${REPO_ROOT}:/workspace:ro" \
  -v /opt/mcp-test-deps \
  -e DATABASE_URL \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e HOME=/tmp \
  -e TMPDIR=/tmp \
  -e XDG_CACHE_HOME=/tmp/.cache \
  -e PIP_CACHE_DIR=/tmp/pip-cache \
  -e PIP_DISABLE_PIP_VERSION_CHECK=1 \
  api \
  sh -eu -c '
    python -c "
import os, sys
from urllib.parse import urlparse
url = os.environ.get(\"DATABASE_URL\", \"\")
parsed = urlparse(url)
db = parsed.path.lstrip(\"/\")
if parsed.scheme not in (\"postgresql+psycopg\", \"postgresql\") or db != \"lacasadeljean_dev_test\":
    sys.stderr.write(\"ERROR: Container DATABASE_URL guard rejected non-test database.\\n\")
    sys.exit(1)
"
    python -m pip install --no-cache-dir --quiet --target /opt/mcp-test-deps \
      "mcp>=1.9.0,<2.0.0" \
      "pytest-asyncio>=0.24.0,<2.0.0"
    PYTHONPATH=/opt/mcp-test-deps pytest \
      -c /workspace/services/mcp/pyproject.toml \
      -o cache_dir=/tmp/pytest-cache \
      -v \
      /workspace/services/mcp/tests/test_mcp_inventory.py \
      "$@"
  ' -- "$@"

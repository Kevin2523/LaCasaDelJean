"""Tests para CI/CD de imágenes inmutables, docker-compose.prod.yml, systemd y autodeploy PROD."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_prod_compose_override_validates_with_prod_env_example() -> None:
    prod_compose = REPO_ROOT / "docker-compose.prod.yml"
    assert prod_compose.is_file()
    res = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(REPO_ROOT / "docker-compose.yml"),
            "-f",
            str(prod_compose),
            "--env-file",
            str(REPO_ROOT / "infra" / "env" / "prod.env.example"),
            "config",
            "--quiet",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"docker compose prod override inválido: {res.stderr}"


def test_release_prod_images_workflow_publishes_immutable_digests_and_manifest() -> None:
    wf = (REPO_ROOT / ".github" / "workflows" / "release-prod-images.yml").read_text(
        encoding="utf-8"
    )
    assert "branches:\n      - main" in wf
    assert "uses: ./.github/workflows/ci.yml" in wf
    assert "ghcr.io" in wf
    assert "steps.build.outputs.digest" in wf
    assert "release-manifest.json" in wf
    assert "release.env" in wf
    assert "packages: write" in wf


def test_systemd_unit_and_timer_enforce_safe_defaults_and_journald() -> None:
    service = (
        REPO_ROOT / "infra" / "systemd" / "lacasadeljean-prod-deploy.service"
    ).read_text(encoding="utf-8")
    timer = (
        REPO_ROOT / "infra" / "systemd" / "lacasadeljean-prod-deploy.timer"
    ).read_text(encoding="utf-8")

    assert "Type=oneshot" in service
    assert "Environment=ENABLE_AUTO_DEPLOY=false" in service
    assert "StandardOutput=journal" in service
    assert "StandardError=journal" in service
    assert "deploy_prod_from_registry.sh" in service
    assert "OnUnitActiveSec=" in timer
    assert "Persistent=true" in timer


def test_deploy_prod_script_static_safety_and_https_config() -> None:
    script = (
        REPO_ROOT / "infra" / "scripts" / "deploy_prod_from_registry.sh"
    ).read_text(encoding="utf-8")
    assert script.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in script
    assert "flock -n 200" in script
    assert 'ENABLE_AUTO_DEPLOY="${ENABLE_AUTO_DEPLOY:-false}"' in script
    assert "rollback_previous" in script
    assert "source " not in script

    prod_env = (REPO_ROOT / "infra" / "env" / "prod.env.example").read_text(encoding="utf-8")
    assert "PROD_PUBLIC_URL=https://tienda.mena.date" in prod_env

    runbook = (REPO_ROOT / "docs" / "runbook-prod-cicd-autodeploy.md").read_text(
        encoding="utf-8"
    )
    assert "tienda.mena.date" in runbook
    assert "HTTPS" in runbook


@pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("flock") is None,
    reason="Requiere bash y flock (entorno Linux/CI)",
)
def test_deploy_prod_script_idempotency_and_auto_rollback_with_mocks(tmp_path: Path) -> None:
    """Prueba funcional en Linux/CI: gate de autodeploy, idempotencia y rollback automático."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state_dir = tmp_path / "state"
    backup_dir = tmp_path / "backups" / "lacasadeljean-prod" / "20261202T000000Z"
    backup_dir.mkdir(parents=True)
    (backup_dir / "SHA256SUMS").write_text("dummy\n", encoding="utf-8")

    digest_file = tmp_path / "remote_digest.txt"
    digest_file.write_text("sha256:1111111111111111", encoding="utf-8")
    up_log = tmp_path / "up.log"
    smoke_mode = tmp_path / "smoke_mode.txt"
    smoke_mode.write_text("ok", encoding="utf-8")

    mock_docker = bin_dir / "docker"
    mock_docker.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == "pull" ]]; then
  exit 0
elif [[ "$1" == "image" && "$2" == "inspect" ]]; then
  d="$(cat '{digest_file}')"
  echo "ghcr.io/kevin2523/mock@${{d}}"
elif [[ "$1" == "compose" ]]; then
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -f|-p|--env-file) shift 2 ;;
      *) break ;;
    esac
  done
  if [[ "$1" == "up" ]]; then
    echo "up API_IMAGE=${{API_IMAGE:-}}" >> '{up_log}'
  elif [[ "$1" == "ps" ]]; then
    echo "cid_123"
  fi
elif [[ "$1" == "inspect" ]]; then
  echo "healthy"
fi
""",
        encoding="utf-8",
    )
    mock_docker.chmod(mock_docker.stat().st_mode | stat.S_IEXEC)

    mock_smoke = bin_dir / "smoke.sh"
    mock_smoke.write_text(
        f"""#!/usr/bin/env bash
mode="$(cat '{smoke_mode}')"
if [[ "$mode" == "fail_first_then_ok" ]]; then
  echo "ok" > '{smoke_mode}'
  exit 1
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_smoke.chmod(mock_smoke.stat().st_mode | stat.S_IEXEC)

    script = REPO_ROOT / "infra" / "scripts" / "deploy_prod_from_registry.sh"
    env_file = REPO_ROOT / "infra" / "env" / "prod.env.example"
    base_env = os.environ.copy()
    base_env.update(
        {
            "DOCKER_BIN": str(mock_docker),
            "SMOKE_SCRIPT": str(mock_smoke),
            "BACKUP_ROOT": str(tmp_path / "backups"),
            "STATE_DIR": str(state_dir),
            "LOCK_FILE": str(tmp_path / "deploy.lock"),
            "HEALTH_TIMEOUT_SECONDS": "5",
        }
    )

    # 1. Bloqueado si ENABLE_AUTO_DEPLOY != true
    r_blocked = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_blocked.returncode != 0

    # 2. Primer despliegue exitoso
    base_env["ENABLE_AUTO_DEPLOY"] = "true"
    r_first = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_first.returncode == 0, r_first.stderr
    assert "sha256:1111111111111111" in (state_dir / "current_release.env").read_text(
        encoding="utf-8"
    )

    # 3. Segunda ejecución idempotente (sin nuevo `up`)
    lines_before = len(up_log.read_text(encoding="utf-8").splitlines())
    r_idem = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_idem.returncode == 0, r_idem.stderr
    lines_after = len(up_log.read_text(encoding="utf-8").splitlines())
    assert lines_after == lines_before

    # 4. Nuevo digest con fallo en smoke_prod.sh -> rollback automático a sha256:1111...
    digest_file.write_text("sha256:2222222222222222", encoding="utf-8")
    smoke_mode.write_text("fail_first_then_ok", encoding="utf-8")
    r_rb = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_rb.returncode != 0
    assert "rollback automático completado" in r_rb.stderr.lower()
    assert "sha256:1111111111111111" in (state_dir / "current_release.env").read_text(
        encoding="utf-8"
    )
    up_lines = up_log.read_text(encoding="utf-8").splitlines()
    assert "sha256:1111111111111111" in up_lines[-1]

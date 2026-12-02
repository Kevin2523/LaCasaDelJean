"""Tests para CI/CD de imágenes inmutables, docker-compose.prod.yml, systemd y autodeploy PROD."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_release_bundle(
    release_dir: Path, version: str, git_sha: str, hex_char: str
) -> dict[str, str]:
    release_dir.mkdir(parents=True, exist_ok=True)
    digest = f"sha256:{hex_char * 64}"
    images = {
        "api": f"ghcr.io/kevin2523/lacasadeljean-api@{digest}",
        "web": f"ghcr.io/kevin2523/lacasadeljean-web@{digest}",
        "mcp": f"ghcr.io/kevin2523/lacasadeljean-mcp@{digest}",
    }
    manifest = {
        "schema_version": 1,
        "version": version,
        "git_sha": git_sha,
        "git_ref": "main",
        "built_at_utc": "2026-12-02T18:00:00Z",
        "images": images,
    }
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    env_bytes = (
        f"RELEASE_VERSION={version}\n"
        f"RELEASE_SHA={git_sha}\n"
        f"API_IMAGE={images['api']}\n"
        f"WEB_IMAGE={images['web']}\n"
        f"MCP_IMAGE={images['mcp']}\n"
    ).encode("utf-8")

    (release_dir / "release-manifest.json").write_bytes(manifest_bytes)
    (release_dir / "release.env").write_bytes(env_bytes)

    sums = (
        f"{hashlib.sha256(manifest_bytes).hexdigest()}  release-manifest.json\n"
        f"{hashlib.sha256(env_bytes).hexdigest()}  release.env\n"
    )
    (release_dir / "SHA256SUMS").write_text(sums, encoding="utf-8")
    return images


def _make_prod_env(env_path: Path, mode: int = 0o600, extra: str = "") -> Path:
    env_path.write_text(
        "COMPOSE_PROJECT_NAME=lacasadeljean-prod\n"
        "WEB_PORT=4202\n"
        "API_PORT=8002\n"
        "PROD_PUBLIC_URL=https://lacasadeljean.mena.date\n"
        "ENABLE_PUBLIC_HTTPS_SMOKE=false\n"
        "POSTGRES_DB=lacasadeljean_prod\n"
        "POSTGRES_USER=lcdj_prod\n"
        "POSTGRES_PASSWORD=super_secure_prod_pw\n"
        "DATABASE_URL=postgresql+psycopg://lcdj_prod:super_secure_prod_pw@postgres:5432/lacasadeljean_prod\n"
        "JWT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n"
        "CORS_ORIGINS=https://lacasadeljean.mena.date\n"
        + extra,
        encoding="utf-8",
    )
    env_path.chmod(mode)
    return env_path


def test_prod_compose_override_validates_with_prod_env_example() -> None:
    prod_compose = REPO_ROOT / "docker-compose.prod.yml"
    assert prod_compose.is_file()
    prod_text = prod_compose.read_text(encoding="utf-8")
    assert ":prod" not in prod_text
    assert "@sha256:" in prod_text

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
    assert "sha256sum -c SHA256SUMS" in wf
    assert "packages: write" in wf
    assert ":prod\n" not in wf


def test_systemd_unit_and_timer_enforce_safe_defaults_and_journald() -> None:
    service = (
        REPO_ROOT / "infra" / "systemd" / "lacasadeljean-prod-deploy.service"
    ).read_text(encoding="utf-8")
    timer = (
        REPO_ROOT / "infra" / "systemd" / "lacasadeljean-prod-deploy.timer"
    ).read_text(encoding="utf-8")

    assert "Type=oneshot" in service
    assert "Environment=ENABLE_AUTO_DEPLOY=false" in service
    assert "Environment=REQUIRE_BACKUP_CHECK=true" in service
    assert "Environment=PRE_DEPLOY_BACKUP=true" in service
    assert "Environment=ENABLE_PUBLIC_HTTPS_SMOKE=false" in service
    assert "StandardOutput=journal" in service
    assert "StandardError=journal" in service
    assert "deploy_prod_from_registry.sh" in service
    assert "OnUnitActiveSec=" in timer
    assert "Persistent=true" in timer


def test_domain_and_hardening_docs_updated_to_lacasadeljean_mena_date() -> None:
    prod_env = (REPO_ROOT / "infra" / "env" / "prod.env.example").read_text(encoding="utf-8")
    assert "PROD_PUBLIC_URL=https://lacasadeljean.mena.date" in prod_env
    assert "CORS_ORIGINS=https://lacasadeljean.mena.date" in prod_env
    assert "ENABLE_PUBLIC_HTTPS_SMOKE=false" in prod_env
    assert "tienda.mena.date" not in prod_env

    cf_cfg = (REPO_ROOT / "infra" / "cloudflared" / "config.example.yml").read_text(
        encoding="utf-8"
    )
    assert "hostname: lacasadeljean.mena.date" in cf_cfg
    assert "tienda.mena.date" not in cf_cfg

    runbook = (REPO_ROOT / "docs" / "runbook-prod-cicd-autodeploy.md").read_text(
        encoding="utf-8"
    )
    for term in (
        "lacasadeljean.mena.date",
        "tienda.mena.date",  # verify absence below
    ):
        if term == "tienda.mena.date":
            assert term not in runbook
        else:
            assert term in runbook
    for required in (
        "read:packages",
        "restore_isolated.sh",
        "Rollback",
        "SHA256SUMS",
        "--no-build",
        "ENABLE_PUBLIC_HTTPS_SMOKE",
    ):
        assert required in runbook


def test_deploy_prod_script_static_safety() -> None:
    script = (
        REPO_ROOT / "infra" / "scripts" / "deploy_prod_from_registry.sh"
    ).read_text(encoding="utf-8")
    assert script.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in script
    assert "flock -n 200" in script
    assert 'ENABLE_AUTO_DEPLOY="${ENABLE_AUTO_DEPLOY:-false}"' in script
    assert "--no-build" in script
    assert "sha256sum -c SHA256SUMS" in script
    assert "rollback_previous" in script
    assert "source " not in script


@pytest.mark.skipif(
    shutil.which("bash") is None
    or shutil.which("flock") is None
    or shutil.which("sha256sum") is None,
    reason="Requiere bash, flock y sha256sum (entorno Linux/CI)",
)
def test_deploy_prod_linux_success_idempotency_backup_gate_and_rollback(tmp_path: Path) -> None:
    """Prueba funcional Linux/CI: éxito, idempotencia, backup pre-activación, perfiles, smoke gate y rollback."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state_dir = tmp_path / "state"
    backup_dir = tmp_path / "backups" / "lacasadeljean-prod" / "20261202T000000Z"
    backup_dir.mkdir(parents=True)
    (backup_dir / "SHA256SUMS").write_text("dummy\n", encoding="utf-8")

    events_log = tmp_path / "events.log"
    smoke_mode = tmp_path / "smoke_mode.txt"
    smoke_mode.write_text("ok", encoding="utf-8")
    backup_mode = tmp_path / "backup_mode.txt"
    backup_mode.write_text("ok", encoding="utf-8")
    pg_running_flag = tmp_path / "pg_running.txt"
    pg_running_flag.write_text("yes", encoding="utf-8")

    mock_docker = bin_dir / "docker"
    mock_docker.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == "pull" ]]; then
  exit 0
elif [[ "$1" == "image" && "$2" == "inspect" ]]; then
  echo "${{@: -1}}"
elif [[ "$1" == "compose" ]]; then
  shift
  profiles=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -f|-p|--env-file) shift 2 ;;
      --profile) profiles="${{profiles}} $2"; shift 2 ;;
      *) break ;;
    esac
  done
  if [[ "$1" == "up" ]]; then
    echo "up args=$* profiles=[${{profiles# }}] API_IMAGE=${{API_IMAGE:-}}" >> '{events_log}'
  elif [[ "$1" == "ps" ]]; then
    if [[ "${{2:-}}" == "postgres" ]]; then
      if [[ "$(cat '{pg_running_flag}')" == "yes" ]]; then
        echo "cid_pg"
      fi
    else
      echo "cid_api"
    fi
  fi
elif [[ "$1" == "inspect" ]]; then
  echo "healthy"
fi
""",
        encoding="utf-8",
    )
    mock_docker.chmod(mock_docker.stat().st_mode | stat.S_IEXEC)

    mock_backup = bin_dir / "backup.sh"
    mock_backup.write_text(
        f"""#!/usr/bin/env bash
echo "backup" >> '{events_log}'
if [[ "$(cat '{backup_mode}')" == "fail" ]]; then
  exit 1
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_backup.chmod(mock_backup.stat().st_mode | stat.S_IEXEC)

    mock_smoke = bin_dir / "smoke.sh"
    mock_smoke.write_text(
        f"""#!/usr/bin/env bash
echo "smoke args=$*" >> '{events_log}'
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

    release_v1 = tmp_path / "rel_v1"
    _make_release_bundle(release_v1, "sha-111111111111", "1" * 40, "1")
    release_v2 = tmp_path / "rel_v2"
    _make_release_bundle(release_v2, "sha-222222222222", "2" * 40, "2")

    env_file = _make_prod_env(tmp_path / "prod.env", mode=0o600)
    script = REPO_ROOT / "infra" / "scripts" / "deploy_prod_from_registry.sh"

    base_env = os.environ.copy()
    base_env.update(
        {
            "DOCKER_BIN": str(mock_docker),
            "BACKUP_SCRIPT": str(mock_backup),
            "SMOKE_SCRIPT": str(mock_smoke),
            "BACKUP_ROOT": str(tmp_path / "backups"),
            "STATE_DIR": str(state_dir),
            "LOCK_FILE": str(tmp_path / "deploy.lock"),
            "HEALTH_TIMEOUT_SECONDS": "5",
            "RELEASE_DIR": str(release_v1),
        }
    )

    # 1. Bloqueado si ENABLE_AUTO_DEPLOY != true
    r_blocked = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_blocked.returncode != 0

    # 2. Primer despliegue exitoso: backup antes de up --no-build, sin perfiles, smoke HTTPS gated
    base_env["ENABLE_AUTO_DEPLOY"] = "true"
    r_first = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_first.returncode == 0, r_first.stderr
    lines = events_log.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "backup"
    assert "--no-build" in lines[1]
    assert "profiles=[]" in lines[1]
    assert f"sha256:{'1' * 64}" in lines[1]
    assert "https://lacasadeljean.mena.date" not in lines[2]

    # 3. Segunda ejecución idempotente (sin backup ni up)
    count_before = len(lines)
    r_idem = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_idem.returncode == 0, r_idem.stderr
    assert len(events_log.read_text(encoding="utf-8").splitlines()) == count_before

    # 4. Fallo en backup pre-activación aborta antes de `up`
    base_env["RELEASE_DIR"] = str(release_v2)
    backup_mode.write_text("fail", encoding="utf-8")
    r_bk_fail = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_bk_fail.returncode != 0
    assert "backup pre-activación falló" in r_bk_fail.stderr.lower()
    assert events_log.read_text(encoding="utf-8").splitlines()[-1] == "backup"

    # 5. Nuevo digest con fallo en smoke_prod.sh -> rollback automático a digest 1111...
    backup_mode.write_text("ok", encoding="utf-8")
    smoke_mode.write_text("fail_first_then_ok", encoding="utf-8")
    r_rb = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_rb.returncode != 0
    assert "rollback automático completado" in r_rb.stderr.lower()
    assert f"sha256:{'1' * 64}" in (state_dir / "current_release.env").read_text(
        encoding="utf-8"
    )
    up_lines = [l for l in events_log.read_text(encoding="utf-8").splitlines() if l.startswith("up ")]
    assert f"sha256:{'1' * 64}" in up_lines[-1]

    # 6. Perfil aprobado + HTTPS smoke habilitado explícitamente
    smoke_mode.write_text("ok", encoding="utf-8")
    base_env["APPROVED_PROFILES"] = "tunnel"
    base_env["ENABLE_PUBLIC_HTTPS_SMOKE"] = "true"
    r_prof = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_prof.returncode == 0, r_prof.stderr
    tail = events_log.read_text(encoding="utf-8").splitlines()[-3:]
    assert tail[0] == "backup"
    assert "profiles=[tunnel]" in tail[1]
    assert "https://lacasadeljean.mena.date" in tail[2]


@pytest.mark.skipif(
    shutil.which("bash") is None
    or shutil.which("flock") is None
    or shutil.which("sha256sum") is None,
    reason="Requiere bash, flock y sha256sum (entorno Linux/CI)",
)
def test_deploy_prod_linux_rejects_bad_env_tampered_manifest_and_mutable_tag(
    tmp_path: Path,
) -> None:
    """Prueba de fallos de seguridad: permisos != 600, placeholders, SHA256SUMS roto, tag :prod y perfil no aprobado."""
    script = REPO_ROOT / "infra" / "scripts" / "deploy_prod_from_registry.sh"
    backup_dir = tmp_path / "backups" / "lacasadeljean-prod" / "20261202T000000Z"
    backup_dir.mkdir(parents=True)
    (backup_dir / "SHA256SUMS").write_text("dummy\n", encoding="utf-8")

    rel_ok = tmp_path / "rel_ok"
    _make_release_bundle(rel_ok, "sha-111111111111", "1" * 40, "1")

    base_env = os.environ.copy()
    base_env.update(
        {
            "ENABLE_AUTO_DEPLOY": "true",
            "BACKUP_ROOT": str(tmp_path / "backups"),
            "STATE_DIR": str(tmp_path / "state"),
            "LOCK_FILE": str(tmp_path / "deploy.lock"),
            "RELEASE_DIR": str(rel_ok),
        }
    )

    # A. Permisos != 600
    bad_perms_env = _make_prod_env(tmp_path / "bad_perms.env", mode=0o644)
    r_perm = subprocess.run(
        ["bash", str(script), str(bad_perms_env)], env=base_env, capture_output=True, text=True
    )
    assert r_perm.returncode != 0
    assert "permisos 600" in r_perm.stderr

    # B. Placeholders sin reemplazar
    placeholder_env = _make_prod_env(
        tmp_path / "placeholder.env",
        mode=0o600,
        extra="OPENAI_API_KEY=CHANGE_ME_PROD_OPENAI_API_KEY\n",
    )
    r_ph = subprocess.run(
        ["bash", str(script), str(placeholder_env)], env=base_env, capture_output=True, text=True
    )
    assert r_ph.returncode != 0
    assert "placeholders" in r_ph.stderr.lower()

    # C. Perfil no aprobado en COMPOSE_PROFILES
    good_env = _make_prod_env(
        tmp_path / "good.env", mode=0o600, extra="COMPOSE_PROFILES=hermes\n"
    )
    r_prof = subprocess.run(
        ["bash", str(script), str(good_env)], env=base_env, capture_output=True, text=True
    )
    assert r_prof.returncode != 0
    assert "no está aprobado" in r_prof.stderr.lower()

    # D. SHA256SUMS alterado
    clean_env = _make_prod_env(tmp_path / "clean.env", mode=0o600)
    rel_tampered = tmp_path / "rel_tampered"
    _make_release_bundle(rel_tampered, "sha-111111111111", "1" * 40, "1")
    (rel_tampered / "release.env").write_text("API_IMAGE=tampered\n", encoding="utf-8")
    env_tampered = dict(base_env, RELEASE_DIR=str(rel_tampered))
    r_tamper = subprocess.run(
        ["bash", str(script), str(clean_env)], env=env_tampered, capture_output=True, text=True
    )
    assert r_tamper.returncode != 0
    assert "sha256sums" in r_tamper.stderr.lower()

    # E. Tag mutable :prod rechazado incluso con SHA256SUMS válido
    rel_mutable = tmp_path / "rel_mutable"
    rel_mutable.mkdir()
    m_bytes = json.dumps(
        {
            "schema_version": 1,
            "images": {
                "api": "ghcr.io/kevin2523/lacasadeljean-api:prod",
                "web": "ghcr.io/kevin2523/lacasadeljean-web:prod",
                "mcp": "ghcr.io/kevin2523/lacasadeljean-mcp:prod",
            },
        }
    ).encode("utf-8")
    e_bytes = (
        "RELEASE_VERSION=prod\n"
        "RELEASE_SHA=abc\n"
        "API_IMAGE=ghcr.io/kevin2523/lacasadeljean-api:prod\n"
        "WEB_IMAGE=ghcr.io/kevin2523/lacasadeljean-web:prod\n"
        "MCP_IMAGE=ghcr.io/kevin2523/lacasadeljean-mcp:prod\n"
    ).encode("utf-8")
    (rel_mutable / "release-manifest.json").write_bytes(m_bytes)
    (rel_mutable / "release.env").write_bytes(e_bytes)
    (rel_mutable / "SHA256SUMS").write_text(
        f"{hashlib.sha256(m_bytes).hexdigest()}  release-manifest.json\n"
        f"{hashlib.sha256(e_bytes).hexdigest()}  release.env\n",
        encoding="utf-8",
    )
    env_mut = dict(base_env, RELEASE_DIR=str(rel_mutable))
    r_mut = subprocess.run(
        ["bash", str(script), str(clean_env)], env=env_mut, capture_output=True, text=True
    )
    assert r_mut.returncode != 0
    assert "inválido" in r_mut.stderr.lower() or "inmutable" in r_mut.stderr.lower()

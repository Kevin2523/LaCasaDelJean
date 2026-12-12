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
    assert 'safe.directory=${REPO_ROOT}' in script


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
  echo "pull ${{@: -1}}" >> '{events_log}'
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
  elif [[ "$1" == "exec" ]]; then
    echo "exec args=$*" >> '{events_log}'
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

    # 2. Primer despliegue exitoso: backup antes de up --no-build, sin perfiles, sin pull de mcp, alembic antes de smoke
    base_env["ENABLE_AUTO_DEPLOY"] = "true"
    r_first = subprocess.run(
        ["bash", str(script), str(env_file)], env=base_env, capture_output=True, text=True
    )
    assert r_first.returncode == 0, r_first.stderr
    lines = events_log.read_text(encoding="utf-8").splitlines()
    assert lines[0] == f"pull ghcr.io/kevin2523/lacasadeljean-api@sha256:{'1' * 64}"
    assert lines[1] == f"pull ghcr.io/kevin2523/lacasadeljean-web@sha256:{'1' * 64}"
    assert not any("lacasadeljean-mcp" in l for l in lines[:3])
    assert lines[2] == "backup"
    assert "--no-build" in lines[3]
    assert "profiles=[]" in lines[3]
    assert f"sha256:{'1' * 64}" in lines[3]
    assert lines[4] == "exec args=exec -T api alembic upgrade head"
    assert "chown -R 100:101 /app/storage/media" in lines[5]
    assert "test -w /app/storage/media" in lines[6]
    assert "https://lacasadeljean.mena.date" not in lines[7]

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
    env_file_tunnel = _make_prod_env(
        tmp_path / "prod_tunnel.env",
        mode=0o600,
        extra="CLOUDFLARE_TUNNEL_TOKEN=real_tunnel_token_value\n",
    )
    r_prof = subprocess.run(
        ["bash", str(script), str(env_file_tunnel)], env=base_env, capture_output=True, text=True
    )
    assert r_prof.returncode == 0, r_prof.stderr
    tail = events_log.read_text(encoding="utf-8").splitlines()[-6:]
    assert tail[0] == "backup"
    assert "profiles=[tunnel]" in tail[1]
    assert tail[2] == "exec args=exec -T api alembic upgrade head"
    assert "chown -R 100:101 /app/storage/media" in tail[3]
    assert "test -w /app/storage/media" in tail[4]
    assert "https://lacasadeljean.mena.date" in tail[5]

    # 7. Perfil mcp aprobado sí descarga imagen mcp
    events_before_mcp = len(events_log.read_text(encoding="utf-8").splitlines())
    base_env["APPROVED_PROFILES"] = "mcp"
    base_env["ENABLE_PUBLIC_HTTPS_SMOKE"] = "false"
    env_file_mcp = _make_prod_env(
        tmp_path / "prod_mcp.env",
        mode=0o600,
        extra=(
            "HERMES_MCP_SHARED_SECRET=real_shared_secret\n"
            "MCP_ACTOR_ASSERTION_SECRET=real_actor_secret\n"
            "MCP_APPROVAL_SIGNING_SECRET=real_signing_secret\n"
        ),
    )
    r_mcp = subprocess.run(
        ["bash", str(script), str(env_file_mcp)], env=base_env, capture_output=True, text=True
    )
    assert r_mcp.returncode == 0, r_mcp.stderr
    new_lines = events_log.read_text(encoding="utf-8").splitlines()[events_before_mcp:]
    assert any(f"pull ghcr.io/kevin2523/lacasadeljean-mcp@sha256:{'2' * 64}" == l for l in new_lines)

    # 8. Full-profile mcp,hermes (SIN tunnel) con credenciales mínimas OAuth openai-codex
    events_before_full = len(events_log.read_text(encoding="utf-8").splitlines())
    base_env["APPROVED_PROFILES"] = "mcp,hermes"
    base_env["ENABLE_PUBLIC_HTTPS_SMOKE"] = "false"
    env_file_full = _make_prod_env(
        tmp_path / "prod_full_oauth.env",
        mode=0o600,
        extra=(
            "HERMES_MCP_SHARED_SECRET=real_shared_secret\n"
            "MCP_ACTOR_ASSERTION_SECRET=real_actor_secret\n"
            "MCP_APPROVAL_SIGNING_SECRET=real_signing_secret\n"
            "TELEGRAM_BOT_TOKEN=123456:real_telegram_token\n"
            "TELEGRAM_ALLOWED_USERS=5934098780\n"
            "HERMES_LLM_PROVIDER=openai-codex\n"
            "HERMES_MODEL=gpt-6.2-sol\n"
            "OPENAI_API_KEY=\n"
            "NOUS_API_KEY=\n"
            "VOICE_TOOLS_OPENAI_KEY=\n"
            "GROQ_API_KEY=\n"
            "CLOUDFLARE_TUNNEL_TOKEN=CHANGE_ME_PROD_CLOUDFLARE_TUNNEL_TOKEN\n"
        ),
    )
    r_full = subprocess.run(
        ["bash", str(script), str(env_file_full)], env=base_env, capture_output=True, text=True
    )
    assert r_full.returncode == 0, r_full.stderr
    full_lines = events_log.read_text(encoding="utf-8").splitlines()[events_before_full:]
    assert any("profiles=[mcp hermes]" in l for l in full_lines)
    assert not any("tunnel" in l for l in full_lines)
    assert "APPROVED_PROFILES=mcp hermes" in (state_dir / "current_release.env").read_text(
        encoding="utf-8"
    )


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

    # B. Placeholders sin reemplazar en variables core
    placeholder_env = _make_prod_env(
        tmp_path / "placeholder.env",
        mode=0o600,
        extra="EXTRA_CORE_SECRET=CHANGE_ME_CORE_SECRET\n",
    )
    r_ph = subprocess.run(
        ["bash", str(script), str(placeholder_env)], env=base_env, capture_output=True, text=True
    )
    assert r_ph.returncode != 0
    assert "placeholder" in r_ph.stderr.lower()

    # B2. Placeholders en perfiles inactivos NO bloquean salida core-only
    core_with_inactive_placeholders = _make_prod_env(
        tmp_path / "core_inactive_placeholders.env",
        mode=0o600,
        extra=(
            "API_IMAGE=ghcr.io/kevin2523/lacasadeljean-api@sha256:REPLACE_WITH_API_DIGEST\n"
            "TELEGRAM_BOT_TOKEN=CHANGE_ME_PROD_TELEGRAM_BOT_TOKEN\n"
            "OPENAI_API_KEY=CHANGE_ME_PROD_OPENAI_API_KEY\n"
            "NOUS_API_KEY=CHANGE_ME_PROD_NOUS_API_KEY\n"
            "VOICE_TOOLS_OPENAI_KEY=CHANGE_ME_PROD_VOICE_TOOLS_OPENAI_KEY\n"
            "GROQ_API_KEY=CHANGE_ME_PROD_GROQ_API_KEY\n"
            "CLOUDFLARE_TUNNEL_TOKEN=CHANGE_ME_PROD_CLOUDFLARE_TUNNEL_TOKEN\n"
        ),
    )
    bin_dir = tmp_path / "bin_core_ok"
    bin_dir.mkdir()
    core_events = tmp_path / "core_events.log"
    mock_docker_ok = bin_dir / "docker"
    mock_docker_ok.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == "pull" ]]; then
  exit 0
elif [[ "$1" == "image" && "$2" == "inspect" ]]; then
  echo "${{@: -1}}"
elif [[ "$1" == "compose" ]]; then
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -f|-p|--env-file) shift 2 ;;
      --profile) shift 2 ;;
      *) break ;;
    esac
  done
  if [[ "$1" == "up" || "$1" == "exec" ]]; then
    echo "$*" >> '{core_events}'
  elif [[ "$1" == "ps" ]]; then
    if [[ "$*" == *"postgres"* ]]; then
      :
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
    mock_docker_ok.chmod(mock_docker_ok.stat().st_mode | stat.S_IEXEC)
    mock_backup_ok = bin_dir / "backup.sh"
    mock_backup_ok.write_text(
        f"""#!/usr/bin/env bash
echo "post_bootstrap_backup" >> '{core_events}'
""",
        encoding="utf-8",
    )
    mock_backup_ok.chmod(mock_backup_ok.stat().st_mode | stat.S_IEXEC)
    mock_smoke_ok = bin_dir / "smoke.sh"
    mock_smoke_ok.write_text(
        f"""#!/usr/bin/env bash
echo "smoke" >> '{core_events}'
""",
        encoding="utf-8",
    )
    mock_smoke_ok.chmod(mock_smoke_ok.stat().st_mode | stat.S_IEXEC)

    bootstrap_env = dict(
        base_env,
        DOCKER_BIN=str(mock_docker_ok),
        BACKUP_SCRIPT=str(mock_backup_ok),
        SMOKE_SCRIPT=str(mock_smoke_ok),
        REQUIRE_BACKUP_CHECK="false",
        STATE_DIR=str(tmp_path / "state_bootstrap"),
        HEALTH_TIMEOUT_SECONDS="5",
    )
    r_core_ok = subprocess.run(
        ["bash", str(script), str(core_with_inactive_placeholders)],
        env=bootstrap_env,
        capture_output=True,
        text=True,
    )
    assert r_core_ok.returncode == 0, r_core_ok.stderr
    core_log_lines = core_events.read_text(encoding="utf-8").splitlines()
    assert core_log_lines == [
        "up -d --no-build --remove-orphans",
        "exec -T api alembic upgrade head",
        "exec -T -u 0:0 api sh -c mkdir -p /app/storage/media/products && chown -R 100:101 /app/storage/media",
        "exec -T api test -w /app/storage/media",
        "smoke",
        "post_bootstrap_backup",
    ]

    # B3. Perfil activo con placeholder sí es rechazado
    hermes_env = dict(base_env, APPROVED_PROFILES="hermes")
    r_hermes_ph = subprocess.run(
        ["bash", str(script), str(core_with_inactive_placeholders)],
        env=hermes_env,
        capture_output=True,
        text=True,
    )
    assert r_hermes_ph.returncode != 0
    assert "hermes" in r_hermes_ph.stderr.lower() or "mcp" in r_hermes_ph.stderr.lower()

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

    # F. Perfil hermes exige TELEGRAM_ALLOWED_USERS numérico no vacío
    empty_allowlist_env = _make_prod_env(
        tmp_path / "empty_allowlist.env",
        mode=0o600,
        extra=(
            "HERMES_MCP_SHARED_SECRET=real_shared_secret\n"
            "MCP_ACTOR_ASSERTION_SECRET=real_actor_secret\n"
            "MCP_APPROVAL_SIGNING_SECRET=real_signing_secret\n"
            "TELEGRAM_BOT_TOKEN=123456:real_telegram_token\n"
            "TELEGRAM_ALLOWED_USERS=\n"
        ),
    )
    r_empty_tg = subprocess.run(
        ["bash", str(script), str(empty_allowlist_env)],
        env=dict(base_env, APPROVED_PROFILES="mcp,hermes"),
        capture_output=True,
        text=True,
    )
    assert r_empty_tg.returncode != 0
    assert "telegram_allowed_users" in r_empty_tg.stderr.lower()

    bad_allowlist_env = _make_prod_env(
        tmp_path / "bad_allowlist.env",
        mode=0o600,
        extra=(
            "HERMES_MCP_SHARED_SECRET=real_shared_secret\n"
            "MCP_ACTOR_ASSERTION_SECRET=real_actor_secret\n"
            "MCP_APPROVAL_SIGNING_SECRET=real_signing_secret\n"
            "TELEGRAM_BOT_TOKEN=123456:real_telegram_token\n"
            "TELEGRAM_ALLOWED_USERS=@operador\n"
        ),
    )
    r_bad_tg = subprocess.run(
        ["bash", str(script), str(bad_allowlist_env)],
        env=dict(base_env, APPROVED_PROFILES="mcp,hermes"),
        capture_output=True,
        text=True,
    )
    assert r_bad_tg.returncode != 0
    assert "telegram_allowed_users" in r_bad_tg.stderr.lower()

    # G. Si gh existe pero no está autenticado, hace fallback a curl sin fallar en auth
    unauth_bin = tmp_path / "unauth_bin"
    unauth_bin.mkdir()
    fake_gh = unauth_bin / "gh"
    fake_gh.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    fake_gh.chmod(fake_gh.stat().st_mode | stat.S_IEXEC)
    curl_log = tmp_path / "curl.log"
    fake_curl = unauth_bin / "curl"
    fake_curl.write_text(
        f"""#!/usr/bin/env bash
echo "$*" >> '{curl_log}'
exit 1
""",
        encoding="utf-8",
    )
    fake_curl.chmod(fake_curl.stat().st_mode | stat.S_IEXEC)
    env_fallback = dict(
        base_env,
        RELEASE_DIR="",
        GH_BIN=str(fake_gh),
        CURL_BIN=str(fake_curl),
    )
    env_fallback.pop("GH_TOKEN", None)
    subprocess.run(
        ["bash", str(script), str(clean_env)],
        env=env_fallback,
        capture_output=True,
        text=True,
    )
    assert curl_log.is_file() and "releases/latest/download" in curl_log.read_text(encoding="utf-8")


def test_deploy_prod_recreates_hermes_when_hermes_profile_approved(tmp_path: Path) -> None:
    """Cuando APPROVED_PROFILES incluye hermes, deploy_prod_from_registry.sh fuerza recreación de hermes_init/hermes."""
    script = REPO_ROOT / "infra" / "scripts" / "deploy_prod_from_registry.sh"
    backup_dir = tmp_path / "backups" / "lacasadeljean-prod" / "20261202T000000Z"
    backup_dir.mkdir(parents=True)
    (backup_dir / "SHA256SUMS").write_text("dummy\n", encoding="utf-8")

    rel_ok = tmp_path / "rel_ok"
    _make_release_bundle(rel_ok, "sha-222222222222", "2" * 40, "2")

    hermes_env = _make_prod_env(
        tmp_path / "hermes.env",
        mode=0o600,
        extra=(
            "HERMES_MCP_SHARED_SECRET=super_secret_mcp_token_value\n"
            "MCP_ACTOR_ASSERTION_SECRET=super_secret_actor_assertion_value\n"
            "MCP_APPROVAL_SIGNING_SECRET=super_secret_approval_signing_value\n"
            "TELEGRAM_BOT_TOKEN=123456789:ABCDEFGH_test_bot_token_value\n"
            "TELEGRAM_ALLOWED_USERS=5934098780\n"
        ),
    )

    bin_dir = tmp_path / "bin_hermes"
    bin_dir.mkdir()
    compose_events = tmp_path / "hermes_events.log"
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
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -f|-p|--env-file) shift 2 ;;
      --profile) shift 2 ;;
      *) break ;;
    esac
  done
  if [[ "$1" == "up" || "$1" == "exec" ]]; then
    echo "$*" >> '{compose_events}'
  elif [[ "$1" == "ps" ]]; then
    echo "cid_mock"
  fi
elif [[ "$1" == "inspect" ]]; then
  echo "healthy"
fi
""",
        encoding="utf-8",
    )
    mock_docker.chmod(mock_docker.stat().st_mode | stat.S_IEXEC)

    mock_smoke = tmp_path / "smoke_ok.sh"
    mock_smoke.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    mock_smoke.chmod(mock_smoke.stat().st_mode | stat.S_IEXEC)

    mock_backup = tmp_path / "backup_ok.sh"
    mock_backup.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    mock_backup.chmod(mock_backup.stat().st_mode | stat.S_IEXEC)

    env = os.environ.copy()
    env.update(
        {
            "ENABLE_AUTO_DEPLOY": "true",
            "APPROVED_PROFILES": "mcp,hermes",
            "BACKUP_ROOT": str(tmp_path / "backups"),
            "STATE_DIR": str(tmp_path / "state"),
            "LOCK_FILE": str(tmp_path / "deploy.lock"),
            "RELEASE_DIR": str(rel_ok),
            "DOCKER_BIN": str(mock_docker),
            "SMOKE_SCRIPT": str(mock_smoke),
            "BACKUP_SCRIPT": str(mock_backup),
        }
    )

    res = subprocess.run(["bash", str(script), str(hermes_env)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, f"stderr: {res.stderr}\nstdout: {res.stdout}"
    events_text = compose_events.read_text(encoding="utf-8")
    assert "up -d --no-build --force-recreate hermes_init hermes" in events_text
    assert "chown -R 100:101 /app/storage/media" in events_text
    assert "test -w /app/storage/media" in events_text

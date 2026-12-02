"""Tests de contrato y seguridad para CD inmutable PROD, systemd updater y bootstrap."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "infra" / "scripts"
SYSTEMD_DIR = REPO_ROOT / "infra" / "systemd"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def test_prod_compose_override_validates_and_preserves_isolation() -> None:
    cmd = [
        "docker",
        "compose",
        "-f",
        str(REPO_ROOT / "docker-compose.yml"),
        "-f",
        str(REPO_ROOT / "docker-compose.prod.yml"),
        "--env-file",
        str(REPO_ROOT / "infra" / "env" / "prod.env.example"),
        "--profile",
        "hermes",
        "--profile",
        "tunnel",
        "config",
        "--format",
        "json",
    ]
    result = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"STDERR:\n{result.stderr}"
    cfg = json.loads(result.stdout)
    assert cfg["name"] == "lacasadeljean-prod"
    for svc in ("api", "web", "mcp"):
        assert cfg["services"][svc]["image"].startswith("ghcr.io/kevin2523/lacasadeljean-")


def test_release_prod_images_workflow_contract() -> None:
    wf = WORKFLOWS_DIR / "release-prod-images.yml"
    assert wf.is_file()
    content = wf.read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/ci.yml" in content
    assert "needs: verify" in content
    assert "sha256:" in content
    assert "release-manifest.json" in content
    assert "release.env" in content
    assert "SHA256SUMS" in content
    assert "github.ref == 'refs/heads/main'" in content


def test_updater_and_bootstrap_scripts_security_and_isolation() -> None:
    for name in ("prod_auto_update.sh", "bootstrap_prod_updater.sh"):
        script = SCRIPTS_DIR / name
        assert script.is_file(), f"Falta {script}"
        content = script.read_text(encoding="utf-8")
        assert content.startswith("#!/usr/bin/env bash")
        assert "set -euo pipefail" in content
        assert "umask 077" in content
        assert "source " not in content
        assert "docker system prune" not in content

    updater = (SCRIPTS_DIR / "prod_auto_update.sh").read_text(encoding="utf-8")
    assert "flock -n" in updater
    assert "lacasadeljean-prod" in updater
    assert "backup_stack.sh" in updater
    assert "smoke_prod.sh" in updater
    assert "--no-build" in updater
    assert "previous_release_file" in updater
    assert "sha256:[a-f0-9]{64}" in updater

    bootstrap = (SCRIPTS_DIR / "bootstrap_prod_updater.sh").read_text(encoding="utf-8")
    assert "docker login ghcr.io" in bootstrap
    assert "--password-stdin" in bootstrap
    assert "systemctl daemon-reload" in bootstrap
    assert "--enable-now" in bootstrap


def test_systemd_units_and_env_example_exist_without_secrets() -> None:
    service = SYSTEMD_DIR / "lacasadeljean-prod-updater.service"
    timer = SYSTEMD_DIR / "lacasadeljean-prod-updater.timer"
    env_example = SYSTEMD_DIR / "updater.env.example"
    assert service.is_file()
    assert timer.is_file()
    assert env_example.is_file()

    service_text = service.read_text(encoding="utf-8")
    assert "EnvironmentFile=/etc/lacasadeljean-prod/updater.env" in service_text
    assert "prod_auto_update.sh" in service_text

    timer_text = timer.read_text(encoding="utf-8")
    assert "OnUnitActiveSec=" in timer_text
    assert "Unit=lacasadeljean-prod-updater.service" in timer_text

    env_text = env_example.read_text(encoding="utf-8")
    assert "GITHUB_REPO=Kevin2523/LaCasaDelJean" in env_text
    assert "ghp_" not in env_text and "gho_" not in env_text


def test_https_candidate_tienda_mena_date_and_runbook_updated() -> None:
    prod_env = (REPO_ROOT / "infra" / "env" / "prod.env.example").read_text(encoding="utf-8")
    assert "PROD_PUBLIC_URL=https://tienda.mena.date" in prod_env
    assert "CORS_ORIGINS=https://tienda.mena.date" in prod_env

    cf_cfg = (REPO_ROOT / "infra" / "cloudflared" / "config.example.yml").read_text(encoding="utf-8")
    assert "tienda.mena.date" in cf_cfg

    runbook = (REPO_ROOT / "docs" / "runbook-backup-restore-rollback-prod.md").read_text(encoding="utf-8")
    for term in ("prod_auto_update.sh", "bootstrap_prod_updater.sh", "tienda.mena.date", "cloudflared"):
        assert term in runbook

"""Tests estáticos de seguridad y contratos para scripts operativos y runbook de PROD."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "infra" / "scripts"


def test_ops_scripts_exist_and_avoid_unsafe_env_source() -> None:
    for name in ("backup_stack.sh", "restore_isolated.sh", "smoke_prod.sh"):
        script = SCRIPTS_DIR / name
        assert script.is_file(), f"Falta script operativo: {script}"
        content = script.read_text(encoding="utf-8")
        assert content.startswith("#!/usr/bin/env bash"), f"{name} debe usar #!/usr/bin/env bash"
        assert "set -euo pipefail" in content, f"{name} debe activar set -euo pipefail"
        assert "source " not in content, f"{name} no debe usar 'source' sobre archivos .env"


def test_restore_isolated_refuses_prod_target() -> None:
    content = (SCRIPTS_DIR / "restore_isolated.sh").read_text(encoding="utf-8")
    assert "lacasadeljean-prod" in content
    assert "lacasadeljean_prod" in content
    assert "sha256sum -c SHA256SUMS" in content
    assert "pg_restore" in content


def test_backup_stack_verifies_dump_and_media_checksums() -> None:
    content = (SCRIPTS_DIR / "backup_stack.sh").read_text(encoding="utf-8")
    assert "umask 077" in content
    assert "pg_dump" in content
    assert "pg_restore -l" in content
    assert "media.tar.gz" in content
    assert "sha256sum" in content
    assert "manifest.txt" in content


def test_smoke_prod_checks_local_loopback_and_optional_https() -> None:
    content = (SCRIPTS_DIR / "smoke_prod.sh").read_text(encoding="utf-8")
    assert 'ENV_FILE="${1:-infra/env/prod.env}"' in content
    assert "8002" in content
    assert "4202" in content
    assert "/health" in content
    assert "/api/v1/products" in content
    assert "PROD_PUBLIC_URL" in content


def test_prod_backup_restore_rollback_runbook_exists() -> None:
    runbook = REPO_ROOT / "docs" / "runbook-backup-restore-rollback-prod.md"
    assert runbook.is_file()
    text = runbook.read_text(encoding="utf-8")
    for required_term in (
        "backup_stack.sh",
        "restore_isolated.sh",
        "smoke_prod.sh",
        "Rollback",
        "SHA256SUMS",
    ):
        assert required_term in text

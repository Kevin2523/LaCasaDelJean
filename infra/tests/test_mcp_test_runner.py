"""Focused validation tests for infra/scripts/run_mcp_inventory_tests_dev.sh (Issue #15)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER_SCRIPT = REPO_ROOT / "infra" / "scripts" / "run_mcp_inventory_tests_dev.sh"
DEV_ENV_EXAMPLE = REPO_ROOT / "infra" / "env" / "dev.env.example"

FAKE_SECRET = "SuperSecretTestPassword_987654321!"


def _find_bash() -> str:
    bash = shutil.which("bash")
    if bash:
        return bash
    pytest.skip("bash is not available in PATH")


def _run_runner(
    *,
    database_url: str | None,
    docker_bin: Path,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    if database_url is not None:
        env["DATABASE_URL"] = database_url
    env["ENV_FILE"] = str(DEV_ENV_EXAMPLE)
    env["DOCKER_BIN"] = str(docker_bin)

    cmd = [_find_bash(), str(RUNNER_SCRIPT), *(extra_args or [])]
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _create_fake_docker(tmp_path: Path) -> tuple[Path, Path]:
    log_file = tmp_path / "docker_argv.log"
    fake_docker = tmp_path / "fake_docker.sh"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' \"$@\" > '{log_file.as_posix()}'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IEXEC)
    return fake_docker, log_file


@pytest.mark.parametrize(
    "bad_url",
    [
        None,
        "",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/lacasadeljean_dev",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/lacasadeljean_prod",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/lacasadeljean_v2",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/lacasadeljean_dev_test_extra",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/lacasadeljean_dev_test/extra",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/",
        f"sqlite:///{FAKE_SECRET}/lacasadeljean_dev_test",
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/lacasadeljean_dev_test withspace",
    ],
)
def test_rejects_non_test_or_invalid_database_url_without_leaking_secrets(
    tmp_path: Path, bad_url: str | None
) -> None:
    fake_docker, log_file = _create_fake_docker(tmp_path)
    result = _run_runner(database_url=bad_url, docker_bin=fake_docker)

    assert result.returncode != 0
    assert not log_file.exists(), "Docker must NOT be invoked when DATABASE_URL is rejected"
    assert FAKE_SECRET not in result.stdout
    assert FAKE_SECRET not in result.stderr


def test_accepts_only_dev_test_db_and_uses_safe_docker_args(tmp_path: Path) -> None:
    fake_docker, log_file = _create_fake_docker(tmp_path)
    valid_url = (
        f"postgresql+psycopg://lcdj_dev:{FAKE_SECRET}@postgres:5432/"
        "lacasadeljean_dev_test?sslmode=disable"
    )
    result = _run_runner(
        database_url=valid_url,
        docker_bin=fake_docker,
        extra_args=["-k", "test_mcp"],
    )

    assert result.returncode == 0, f"STDERR:\n{result.stderr}\nSTDOUT:\n{result.stdout}"
    assert FAKE_SECRET not in result.stdout
    assert FAKE_SECRET not in result.stderr

    argv_lines = log_file.read_text(encoding="utf-8").splitlines()
    argv_joined = "\n".join(argv_lines)
    assert FAKE_SECRET not in argv_joined, "Secret must never appear in docker argv"
    assert "--rm" in argv_lines
    assert "--no-deps" in argv_lines
    assert "--user" in argv_lines
    assert "0:0" in argv_lines
    assert "-e" in argv_lines
    assert "DATABASE_URL" in argv_lines
    assert any(arg.endswith(":/workspace:ro") for arg in argv_lines)
    assert "/opt/mcp-test-deps" in argv_lines
    assert "--target /opt/mcp-test-deps" in argv_joined
    assert "PYTHONPATH=/opt/mcp-test-deps" in argv_joined
    assert "/tmp/mcp-test-deps" not in argv_joined
    assert "-k" in argv_lines
    assert "test_mcp" in argv_lines

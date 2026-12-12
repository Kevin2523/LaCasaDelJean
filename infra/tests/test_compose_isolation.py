"""Tests de validación de Docker Compose y aislamiento entre stacks DEV y PROD (Issue #17)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
DEV_ENV = REPO_ROOT / "infra" / "env" / "dev.env.example"
PROD_ENV = REPO_ROOT / "infra" / "env" / "prod.env.example"
DEFAULT_ENV = REPO_ROOT / ".env.example"

# Puertos ya ocupados en el host Ubuntu (inventario del coordinador)
HOST_OCCUPIED_PORTS = {22, 80, 2283, 3080, 5678, 8080, 8081, 8082, 9443}

# Presupuesto máximo conservador para el host (2.7 GiB disponibles)
MAX_CORE_MEMORY_BYTES = 1024 * 1024 * 1024  # 1.0 GiB
MAX_FULL_STACK_MEMORY_BYTES = int(1.7 * 1024 * 1024 * 1024)  # 1.7 GiB


def _run_compose_config(env_file: Path, profiles: tuple[str, ...] = ()) -> dict:
    cmd = [
        "docker",
        "compose",
        "-f",
        str(COMPOSE_FILE),
        "--env-file",
        str(env_file),
    ]
    for profile in profiles:
        cmd.extend(["--profile", profile])
    cmd.extend(["config", "--format", "json"])
    result = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"docker compose config falló para {env_file.name}:\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def _memory_bytes(service_cfg: dict) -> int:
    raw = service_cfg["deploy"]["resources"]["limits"]["memory"]
    if isinstance(raw, int):
        return raw
    return int(str(raw))


@pytest.fixture(scope="module")
def dev_config() -> dict:
    return _run_compose_config(DEV_ENV, profiles=("hermes", "tunnel"))


@pytest.fixture(scope="module")
def prod_config() -> dict:
    return _run_compose_config(PROD_ENV, profiles=("hermes", "tunnel"))


def test_default_env_example_validates() -> None:
    cfg = _run_compose_config(DEFAULT_ENV, profiles=("hermes", "tunnel"))
    assert cfg["name"] == "lacasadeljean-v2"


def test_distinct_project_names_and_no_fixed_container_names(
    dev_config: dict, prod_config: dict
) -> None:
    assert dev_config["name"] == "lacasadeljean-dev"
    assert prod_config["name"] == "lacasadeljean-prod"
    assert dev_config["name"] != prod_config["name"]

    for label, cfg in (("dev", dev_config), ("prod", prod_config)):
        for svc_name, svc in cfg["services"].items():
            assert "container_name" not in svc, (
                f"{label}.{svc_name} no debe definir container_name fijo"
            )


def test_isolated_loopback_ports_and_no_host_collision(
    dev_config: dict, prod_config: dict
) -> None:
    def extract_ports(cfg: dict) -> dict[str, tuple[str, int]]:
        ports: dict[str, tuple[str, int]] = {}
        for svc_name, svc in cfg["services"].items():
            for entry in svc.get("ports", []):
                host_ip = entry.get("host_ip")
                published = int(entry["published"])
                ports[svc_name] = (host_ip, published)
        return ports

    dev_ports = extract_ports(dev_config)
    prod_ports = extract_ports(prod_config)

    assert dev_ports == {"web": ("127.0.0.1", 4201), "api": ("127.0.0.1", 8001)}
    assert prod_ports == {"web": ("127.0.0.1", 4202), "api": ("127.0.0.1", 8002)}

    all_published = {p for _, p in dev_ports.values()} | {p for _, p in prod_ports.values()}
    assert len(all_published) == 4
    assert all_published.isdisjoint(HOST_OCCUPIED_PORTS)


def test_isolated_volumes_and_no_shared_media_bind_mount(
    dev_config: dict, prod_config: dict
) -> None:
    dev_volumes = {v["name"] for v in dev_config["volumes"].values()}
    prod_volumes = {v["name"] for v in prod_config["volumes"].values()}

    assert dev_volumes == {
        "lacasadeljean-dev_postgres_data",
        "lacasadeljean-dev_media_data",
        "lacasadeljean-dev_hermes_data",
    }
    assert prod_volumes == {
        "lacasadeljean-prod_postgres_data",
        "lacasadeljean-prod_media_data",
        "lacasadeljean-prod_hermes_data",
    }
    assert dev_volumes.isdisjoint(prod_volumes)

    for label, cfg in (("dev", dev_config), ("prod", prod_config)):
        api_mounts = cfg["services"]["api"]["volumes"]
        media_mounts = [m for m in api_mounts if m["target"] == "/app/storage/media"]
        assert len(media_mounts) == 1, f"{label}.api debe montar /app/storage/media"
        assert media_mounts[0]["type"] == "volume", (
            f"{label}.api debe usar volumen nombrado aislado para media, no bind mount compartido"
        )
        assert media_mounts[0]["source"] == "media_data"


def test_isolated_networks(dev_config: dict, prod_config: dict) -> None:
    dev_nets = {k: v["name"] for k, v in dev_config["networks"].items()}
    prod_nets = {k: v["name"] for k, v in prod_config["networks"].items()}

    assert dev_nets["db_internal"] == "lacasadeljean-dev_db_internal"
    assert dev_nets["app_edge"] == "lacasadeljean-dev_app_edge"
    assert prod_nets["db_internal"] == "lacasadeljean-prod_db_internal"
    assert prod_nets["app_edge"] == "lacasadeljean-prod_app_edge"
    assert set(dev_nets.values()).isdisjoint(set(prod_nets.values()))
    assert dev_config["networks"]["db_internal"].get("internal") is True
    assert prod_config["networks"]["db_internal"].get("internal") is True


def test_isolated_credentials_and_no_real_secrets(
    dev_config: dict, prod_config: dict
) -> None:
    dev_pg = dev_config["services"]["postgres"]["environment"]
    prod_pg = prod_config["services"]["postgres"]["environment"]
    assert dev_pg["POSTGRES_DB"] != prod_pg["POSTGRES_DB"]
    assert dev_pg["POSTGRES_USER"] != prod_pg["POSTGRES_USER"]
    assert dev_pg["POSTGRES_PASSWORD"] != prod_pg["POSTGRES_PASSWORD"]

    dev_hermes = dev_config["services"]["hermes"]["environment"]
    prod_hermes = prod_config["services"]["hermes"]["environment"]
    for key in (
        "TELEGRAM_BOT_TOKEN",
        "HERMES_MCP_SHARED_SECRET",
        "MCP_ACTOR_ASSERTION_SECRET",
        "MCP_APPROVAL_SIGNING_SECRET",
    ):
        assert dev_hermes[key] != prod_hermes[key], f"{key} debe diferir entre DEV y PROD"
        assert dev_hermes[key].startswith("CHANGE_ME_DEV_")
        assert prod_hermes[key].startswith("CHANGE_ME_PROD_")

    assert dev_config["services"]["api"]["environment"]["APP_ENV"] == "development"
    assert prod_config["services"]["api"]["environment"]["APP_ENV"] == "production"


def test_conservative_memory_limits_fit_host_budget(
    dev_config: dict, prod_config: dict
) -> None:
    core_services = ("postgres", "api", "web")
    persistent_services = ("postgres", "api", "web", "mcp", "hermes", "cloudflared")

    for label, cfg in (("dev", dev_config), ("prod", prod_config)):
        for svc_name, svc in cfg["services"].items():
            mem = _memory_bytes(svc)
            assert mem > 0, f"{label}.{svc_name} debe definir límite de memoria"

        core_total = sum(_memory_bytes(cfg["services"][s]) for s in core_services)
        full_total = sum(_memory_bytes(cfg["services"][s]) for s in persistent_services)

        assert core_total <= MAX_CORE_MEMORY_BYTES, (
            f"{label} core RAM {core_total} excede {MAX_CORE_MEMORY_BYTES}"
        )
        assert full_total <= MAX_FULL_STACK_MEMORY_BYTES, (
            f"{label} full RAM {full_total} excede {MAX_FULL_STACK_MEMORY_BYTES}"
        )


def test_web_non_root_read_only_tmpfs_writable_by_nginx(
    dev_config: dict, prod_config: dict
) -> None:
    """Regresión #15: tmpfs de web debe ser escribible por uid/gid nginx (101:101)."""
    web_dockerfile = (REPO_ROOT / "apps" / "web" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM nginx:1.27-alpine" in web_dockerfile
    assert "USER nginx" in web_dockerfile

    for label, cfg in (("dev", dev_config), ("prod", prod_config)):
        web = cfg["services"]["web"]
        assert web.get("read_only") is True, f"{label}.web debe mantener read_only: true"
        assert "no-new-privileges:true" in web.get("security_opt", [])

        tmpfs_entries: dict[str, set[str]] = {}
        for raw_entry in web.get("tmpfs", []):
            path, _, raw_opts = str(raw_entry).partition(":")
            opts = {opt.strip() for opt in raw_opts.split(",") if opt.strip()}
            tmpfs_entries[path] = opts

        for required_path in ("/var/cache/nginx", "/var/run"):
            assert required_path in tmpfs_entries, (
                f"{label}.web debe montar tmpfs en {required_path}"
            )
            opts = tmpfs_entries[required_path]
            assert "uid=101" in opts and "gid=101" in opts, (
                f"{label}.web tmpfs {required_path} debe asignar uid=101,gid=101 "
                f"para USER nginx (actual: {sorted(opts)})"
            )
            assert any(opt.startswith("mode=07") or opt == "mode=1777" for opt in opts), (
                f"{label}.web tmpfs {required_path} debe permitir escritura al propietario "
                f"(actual: {sorted(opts)})"
            )


def test_smoke_dev_script_uses_public_products_endpoint_and_safe_env_read() -> None:
    smoke_script = (REPO_ROOT / "infra" / "scripts" / "smoke_dev.sh").read_text(encoding="utf-8")
    assert 'ENV_FILE="${1:-infra/env/dev.env}"' in smoke_script
    assert "/api/v1/products" in smoke_script
    assert "/api/v1/catalog/products" not in smoke_script
    assert "source " not in smoke_script


def test_hermes_config_restricts_telegram_to_inventory_toolset() -> None:
    cfg_text = (REPO_ROOT / "services" / "hermes" / "config" / "config.yaml").read_text(
        encoding="utf-8"
    )
    assert "platform_toolsets:" in cfg_text
    assert '    - "lacasadeljean_inventory"' in cfg_text
    soul_text = (REPO_ROOT / "services" / "hermes" / "config" / "SOUL.md").read_text(
        encoding="utf-8"
    )
    assert "propose_inventory_write" in soul_text
    assert "Sí, hazlo" in soul_text
    assert "Vale, hazlo" in soul_text
    assert "prop_" not in soul_text
    assert "No muestres códigos internos" in soul_text


def test_hermes_openai_codex_uses_compatible_model_default(
    dev_config: dict, prod_config: dict
) -> None:
    incompatible_api_only_models = {"gpt-4.1-mini", "gpt-4.1", "gpt-4o", "gpt-4o-mini"}
    for label, cfg in (("dev", dev_config), ("prod", prod_config)):
        env = cfg["services"]["hermes"]["environment"]
        provider = env.get("HERMES_LLM_PROVIDER")
        model = env.get("HERMES_MODEL")
        assert provider == "openai-codex", f"{label}.hermes debe usar proveedor openai-codex"
        assert model and model not in incompatible_api_only_models, (
            f"{label}.hermes usa modelo incompatible con openai-codex: {model}"
        )


def test_nginx_and_env_upload_limits_match_fastapi_limit() -> None:
    """Nginx client_max_body_size y MAX_UPLOAD_MB deben ser coherentes con FastAPI (5 MiB)."""
    catalog_py = (
        REPO_ROOT / "apps" / "api" / "app" / "services" / "catalog.py"
    ).read_text(encoding="utf-8")
    assert "MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024" in catalog_py

    nginx_conf = (REPO_ROOT / "apps" / "web" / "nginx.conf").read_text(encoding="utf-8")
    match = re.search(r"^\s*client_max_body_size\s+(\d+)\s*([mMkK])\s*;", nginx_conf, re.MULTILINE)
    assert match is not None, "apps/web/nginx.conf debe definir client_max_body_size explícito"
    size_val = int(match.group(1))
    unit = match.group(2).lower()
    size_bytes = size_val * (1024 * 1024 if unit == "m" else 1024)
    assert size_bytes > 5 * 1024 * 1024, (
        "client_max_body_size en Nginx debe superar 5 MiB para permitir overhead multipart/form-data"
    )

    for rel_path in (".env.example", "infra/env/dev.env.example", "infra/env/prod.env.example"):
        env_text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert re.search(r"^MAX_UPLOAD_MB=5\s*$", env_text, re.MULTILINE), (
            f"{rel_path} debe declarar MAX_UPLOAD_MB=5 coherente con FastAPI (sin contradicción)"
        )

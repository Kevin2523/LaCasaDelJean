"""Automated tests for Hermes v0.23.4 plugin API, cross-session identity, anti-spoofing, and real MCP read."""

from __future__ import annotations

import base64
import json
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import yaml
from PIL import Image

from services.hermes.plugins.lacasadeljean_mcp_bridge import (
    TOOL_SCHEMAS,
    build_hooks_and_handlers,
    register,
)
from services.hermes.plugins.lacasadeljean_mcp_bridge.bridge import (
    BridgeConfig,
    SessionActorRegistry,
    TrustedApprovalStore,
    TrustedMCPBridgeClient,
)
from services.hermes.plugins.lacasadeljean_mcp_bridge.security import (
    ACTOR_ISSUER,
    MCP_AUDIENCE,
    sign_human_approval_proof,
)
from services.hermes.plugins.lacasadeljean_mcp_bridge.media import StagedPhotoRegistry
from services.hermes.plugins.lacasadeljean_mcp_bridge.workflows import ProposalWorkflowManager

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED_SECRET = "test-shared-mcp-secret-0123456789abcdef"
ACTOR_SECRET = "test-actor-assertion-secret-0123456789ab"
APPROVAL_SECRET = "test-approval-signing-secret-0123456789a"
ALLOWED_USER_A = 111222333
ALLOWED_USER_B = 444555666
UNLISTED_USER = 999888777


def _make_config(**overrides: Any) -> BridgeConfig:
    defaults: dict[str, Any] = {
        "mcp_url": "http://mcp:8010/mcp",
        "shared_secret": SHARED_SECRET,
        "actor_assertion_secret": ACTOR_SECRET,
        "approval_signing_secret": APPROVAL_SECRET,
        "allowed_telegram_users": frozenset({ALLOWED_USER_A, ALLOWED_USER_B}),
        "timeout_seconds": 5.0,
    }
    defaults.update(overrides)
    return BridgeConfig(**defaults)


def test_natural_confirmation_normalizes_numeric_price_without_exposing_internals() -> None:
    """The reported $50 + 'Vale hazlo' flow reaches MCP once with its strict string price."""
    captured: list[dict[str, Any]] = []

    def fake_mcp(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": {"ok": True}}},
        )

    registry = SessionActorRegistry()
    post, pre_llm, _, _, handlers = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=registry,
        approval_store=TrustedApprovalStore(),
        transport=httpx.MockTransport(fake_mcp),
    )
    assert pre_llm(session_id="owner-session", platform="telegram", sender_id=ALLOWED_USER_A) is None
    proposal = json.loads(handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "arguments": {
                "category_id": "tenis", "name": "New Balance 530", "amount_pab": 50,
                "variants": [{"size": "43", "color": "Blanco y plateado", "initial_stock": 1}],
                "publication_status": "published",
            },
        },
        session_id="owner-session",
    ))
    assert proposal["ok"] is True
    assert "B/. 50.00" in proposal["preview"]
    assert "prop_" not in proposal["preview"]
    assert "sku" not in proposal["preview"].lower()
    assert "idempotencia" not in proposal["preview"].lower()

    source = {"user_id": ALLOWED_USER_A, "chat_id": ALLOWED_USER_A, "chat_type": "dm"}
    other_source = {"user_id": ALLOWED_USER_B, "chat_id": ALLOWED_USER_B, "chat_type": "dm"}
    other_reply = post(platform="telegram", source=other_source, text="Vale hazlo")
    assert other_reply["action"] == "handled"
    assert len(captured) == 0
    group_reply = post(
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_id": -100123, "chat_type": "group"},
        text="Vale hazlo",
    )
    assert group_reply["action"] == "handled"
    assert len(captured) == 0
    confirmed = post(platform="telegram", source=source, text="Vale hazlo")
    assert confirmed["action"] == "handled"
    assert "✅" in confirmed["reply"]
    assert len(captured) == 1
    assert captured[0]["params"]["arguments"]["amount_pab"] == "50.00"
    assert isinstance(captured[0]["params"]["arguments"]["amount_pab"], str)

    repeated = post(platform="telegram", source=source, text="Vale hazlo")
    assert repeated["action"] == "handled"
    assert len(captured) == 1


# ---------------------------------------------------------------------------
# 1. Official Hermes v0.23.4 plugin API: register(ctx), hooks, cross-session
# ---------------------------------------------------------------------------


def test_plugin_manifest_and_register_ctx_official_v0234() -> None:
    manifest = yaml.safe_load(
        (REPO_ROOT / "services/hermes/plugins/lacasadeljean_mcp_bridge/plugin.yaml").read_text(encoding="utf-8")
    )
    assert set(manifest["provides_tools"]) == set(TOOL_SCHEMAS.keys())
    assert set(manifest["provides_hooks"]) == {
        "post_gateway_admission",
        "pre_llm_call",
        "pre_tool_call",
        "on_session_end",
    }

    registered_hooks: dict[str, Any] = {}
    registered_tools: dict[str, dict[str, Any]] = {}

    class DummyHermesCtx:
        def register_hook(self, name: str, fn: Any) -> None:
            registered_hooks[name] = fn

        def register_tool(self, *, name: str, schema: dict[str, Any], handler: Any, toolset: str = "") -> None:
            registered_tools[name] = {"schema": schema, "handler": handler, "toolset": toolset}

    register(DummyHermesCtx())
    assert set(registered_hooks.keys()) == {
        "post_gateway_admission",
        "pre_llm_call",
        "pre_tool_call",
        "on_session_end",
        "transform_llm_output",
    }
    assert set(registered_tools.keys()) == set(TOOL_SCHEMAS.keys())


def test_pre_llm_call_cross_session_isolation_and_restart_fail_closed() -> None:
    captured_actors: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        claims = jwt.decode(
            request.headers["x-actor-assertion"],
            ACTOR_SECRET,
            algorithms=["HS256"],
            audience=MCP_AUDIENCE,
            issuer=ACTOR_ISSUER,
        )
        captured_actors.append(claims["telegram_user_id"])
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "1", "result": {"ok": True}})

    registry = SessionActorRegistry()
    _, pre_llm, pre_tool, on_end, handlers = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=registry,
        transport=httpx.MockTransport(handler),
    )

    # Bind two distinct Telegram users to two distinct sessions
    assert pre_llm(session_id="sess-A", platform="telegram", sender_id=ALLOWED_USER_A) is None
    assert pre_llm(session_id="sess-B", platform="telegram", sender_id=ALLOWED_USER_B) is None

    assert pre_tool("search_products", {"search": "jean"}, task_id="sess-A") is None
    assert pre_tool("search_products", {"search": "jean"}, task_id="sess-B") is None

    res_a = json.loads(handlers["search_products"]({"search": "jean"}, task_id="sess-A"))
    res_b = json.loads(handlers["search_products"]({"search": "jean"}, task_id="sess-B"))
    assert res_a["ok"] is True
    assert res_b["ok"] is True
    assert captured_actors == [ALLOWED_USER_A, ALLOWED_USER_B]

    # Simulate restart (empty registry) -> fail closed
    registry.clear()
    blocked_after_restart = pre_tool("search_products", {"search": "jean"}, task_id="sess-A")
    assert blocked_after_restart is not None
    assert blocked_after_restart["action"] == "block"
    assert "SESSION_NOT_VERIFIED" in blocked_after_restart["message"]

    # Unlisted user blocked in pre_llm_call
    blocked_llm = pre_llm(session_id="sess-C", platform="telegram", sender_id=UNLISTED_USER)
    assert blocked_llm is not None
    assert blocked_llm["action"] == "block"

    # Session end unbinds
    assert pre_llm(session_id="sess-D", platform="telegram", sender_id=ALLOWED_USER_A) is None
    on_end(session_id="sess-D")
    assert registry.resolve("sess-D") is None


def test_pre_tool_call_blocks_disallowed_tools_and_spoofing() -> None:
    registry = SessionActorRegistry()
    _, pre_llm, pre_tool, _, _ = build_hooks_and_handlers(config=_make_config(), session_registry=registry)
    assert pre_llm(session_id="sess-A", platform="telegram", sender_id=ALLOWED_USER_A) is None

    for bad_tool in ("terminal", "browser_navigate", "sql_query", "execute_code"):
        decision = pre_tool(bad_tool, {}, task_id="sess-A")
        assert decision is not None and decision["action"] == "block"

    for spoof_key in ("telegram_user_id", "user_id", "role", "X-Actor-Assertion"):
        decision = pre_tool("search_products", {spoof_key: ALLOWED_USER_B}, task_id="sess-A")
        assert decision is not None and decision["action"] == "block"
        assert "IDENTITY_SPOOFING_BLOCKED" in decision["message"]


# ---------------------------------------------------------------------------
# 2. Issue #12 seam: server-side TrustedApprovalStore (no secrets to LLM)
# ---------------------------------------------------------------------------


def test_trusted_approval_store_seam_for_issue_12() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "1", "result": {"ok": True, "price": "49.95"}})

    approvals = TrustedApprovalStore()
    client = TrustedMCPBridgeClient(
        _make_config(),
        sync_transport=httpx.MockTransport(handler),
        approval_store=approvals,
    )

    write_args = {"product_id": "prod-1", "amount_pab": "49.95", "idempotency_key": "idem-p1"}

    # Without human confirmation -> blocked
    unconfirmed = client.call_tool_sync(
        tool_name="set_product_price",
        arguments=write_args,
        telegram_user_id=ALLOWED_USER_A,
    )
    assert unconfirmed["ok"] is False
    assert unconfirmed["error"]["code"] == "APPROVAL_REQUIRED"

    # #12 Telegram confirmation records proof server-side (LLM never sees secret or JWT)
    approvals.record_human_confirmation(
        telegram_user_id=ALLOWED_USER_A,
        action="set_product_price",
        arguments=write_args,
        idempotency_key="idem-p1",
        signing_secret=APPROVAL_SECRET,
    )
    confirmed = client.call_tool_sync(
        tool_name="set_product_price",
        arguments=write_args,
        telegram_user_id=ALLOWED_USER_A,
    )
    assert confirmed["ok"] is True
    assert confirmed["result"]["price"] == "49.95"

    # Proof is one-use in store -> replay blocked
    replay = client.call_tool_sync(
        tool_name="set_product_price",
        arguments=write_args,
        telegram_user_id=ALLOWED_USER_A,
    )
    assert replay["ok"] is False
    assert replay["error"]["code"] == "APPROVAL_REQUIRED"


# ---------------------------------------------------------------------------
# 3. Cross-user / tampered approval_proof & MCP failure modes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cross_user_and_tampered_approval_proof_rejected() -> None:
    args = {
        "product_id": "prod-1",
        "publication_status": "published",
        "idempotency_key": "idem-pub-1",
    }
    proof_for_a = sign_human_approval_proof(
        telegram_user_id=ALLOWED_USER_A,
        action="set_product_publication_status",
        arguments=args,
        secret=APPROVAL_SECRET,
    )
    client = TrustedMCPBridgeClient(_make_config())

    res_cross = await client.call_tool(
        tool_name="set_product_publication_status",
        arguments={**args, "approval_proof": proof_for_a},
        telegram_user_id=ALLOWED_USER_B,
    )
    assert res_cross["ok"] is False
    assert res_cross["error"]["code"] == "APPROVAL_ACTOR_MISMATCH"

    res_tampered = await client.call_tool(
        tool_name="set_product_publication_status",
        arguments={**args, "product_id": "prod-OTHER", "approval_proof": proof_for_a},
        telegram_user_id=ALLOWED_USER_A,
    )
    assert res_tampered["ok"] is False
    assert res_tampered["error"]["code"] == "APPROVAL_SCOPE_MISMATCH"


@pytest.mark.asyncio
async def test_mcp_timeout_unreachable_and_http_errors() -> None:
    def timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    def conn_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    def err500(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    r1 = await TrustedMCPBridgeClient(_make_config(), transport=httpx.MockTransport(timeout_handler)).call_tool(
        tool_name="search_products", arguments={}, telegram_user_id=ALLOWED_USER_A
    )
    assert r1["ok"] is False and r1["error"]["code"] == "MCP_TIMEOUT"

    r2 = await TrustedMCPBridgeClient(_make_config(), transport=httpx.MockTransport(conn_handler)).call_tool(
        tool_name="search_products", arguments={}, telegram_user_id=ALLOWED_USER_A
    )
    assert r2["ok"] is False and r2["error"]["code"] == "MCP_UNREACHABLE"

    r3 = await TrustedMCPBridgeClient(_make_config(), transport=httpx.MockTransport(err500)).call_tool(
        tool_name="search_products", arguments={}, telegram_user_id=ALLOWED_USER_A
    )
    assert r3["ok"] is False and r3["error"]["code"] == "MCP_HTTP_500"


# ---------------------------------------------------------------------------
# 4. Real end-to-end MCP read against services/mcp/app/server.py (FastMCP)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_real_mcp_server_end_to_end_read_via_bridge() -> None:
    mcp_dir = str(REPO_ROOT / "services" / "mcp")
    if mcp_dir not in sys.path:
        sys.path.insert(0, mcp_dir)

    from app.config import MCPSettings  # type: ignore[import-not-found]
    from app.server import create_mcp_app  # type: ignore[import-not-found]

    def fake_fastapi(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/internal/mcp/exchange":
            return httpx.Response(
                200,
                json={"access_token": "jwt-from-api", "user": {"id": "user-uuid-1", "role": "viewer"}},
            )
        if request.url.path == "/api/v1/admin/products":
            return httpx.Response(
                200,
                json={"items": [{"id": "p-1", "sku": "JEAN-001", "name": "Jean Slim Azul"}], "total": 1},
            )
        return httpx.Response(404, json={"detail": "not found"})

    mcp_settings = MCPSettings(
        api_internal_url="http://api:8000",
        hermes_mcp_shared_secret=SHARED_SECRET,
        mcp_actor_assertion_secret=ACTOR_SECRET,
        mcp_approval_signing_secret=APPROVAL_SECRET,
    )
    mcp_app = create_mcp_app(mcp_settings, api_transport=httpx.MockTransport(fake_fastapi))

    async with mcp_app.router.lifespan_context(mcp_app):
        client = TrustedMCPBridgeClient(
            _make_config(mcp_url="http://mcp:8010/mcp"),
            transport=httpx.ASGITransport(app=mcp_app),
        )
        res = await client.call_tool(
            tool_name="search_products",
            arguments={"search": "Slim"},
            telegram_user_id=ALLOWED_USER_A,
            request_id="e2e-read-1",
        )

    assert res["ok"] is True
    structured = res["result"]["structuredContent"]
    assert structured["ok"] is True
    assert structured["data"]["items"][0]["sku"] == "JEAN-001"


# ---------------------------------------------------------------------------
# 5. Upstream v0.23.4 tools/registry.py dispatch contract inside active event loop
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registry_dispatch_contract_inside_running_event_loop() -> None:
    """Reproduce NousResearch/hermes-agent v0.23.4 tools/registry.py dispatch() inside an active asyncio loop.

    Verifies:
    - `pre_llm_call(session_id, platform, sender_id)` binds the exact `session_id` passed to `handler`.
    - Signature-inspected context kwargs (`task_id`, `session_id`, `conversation_id`, `user_task`) work.
    - Handler executes synchronously via `httpx.Client` without calling `asyncio.run()` inside the loop.
    """
    import inspect

    captured: dict[str, Any] = {}

    def sync_mcp_handler(request: httpx.Request) -> httpx.Response:
        claims = jwt.decode(
            request.headers["x-actor-assertion"],
            ACTOR_SECRET,
            algorithms=["HS256"],
            audience=MCP_AUDIENCE,
            issuer=ACTOR_ISSUER,
        )
        captured["telegram_user_id"] = claims["telegram_user_id"]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "loop-1", "result": {"ok": True}})

    registry = SessionActorRegistry()
    _, pre_llm, pre_tool, _, handlers = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=registry,
        transport=httpx.MockTransport(sync_mcp_handler),
    )

    # 1. Gateway fires pre_llm_call with session_id + sender_id
    assert pre_llm(session_id="tg-sess-99", conversation_id="tg-conv-99", platform="telegram", sender_id=ALLOWED_USER_A) is None

    # 2. Policy hook pre_tool_call runs before dispatch
    assert pre_tool("search_products", {"search": "cargo"}, task_id="tg-sess-99", session_id="tg-sess-99") is None

    # 3. tools/registry.py dispatches with signature-inspected context kwargs inside an active event loop
    handler = handlers["search_products"]
    sig = inspect.signature(handler)
    injected_kwargs = {
        "task_id": "tg-sess-99",
        "session_id": "tg-sess-99",
        "conversation_id": "tg-conv-99",
        "user_task": "busca jeans cargo",
    }
    accepted = (
        injected_kwargs
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        else {k: v for k, v in injected_kwargs.items() if k in sig.parameters}
    )
    raw_result = handler({"search": "cargo"}, **accepted)
    parsed = json.loads(raw_result)

    assert parsed["ok"] is True
    assert captured["telegram_user_id"] == ALLOWED_USER_A


# ---------------------------------------------------------------------------
# 6. Official config.yaml invariants (no static mcp_servers bypass, official stt:)
# ---------------------------------------------------------------------------


def test_hermes_config_yaml_has_no_static_mcp_bypass() -> None:
    cfg = yaml.safe_load((REPO_ROOT / "services/hermes/config/config.yaml").read_text(encoding="utf-8"))
    assert "mcp_servers" not in cfg
    assert "voice_mode" not in cfg
    assert cfg["_config_version"] == 54
    assert cfg["stt"]["enabled"] is True
    assert "lacasadeljean-mcp-bridge" in cfg["plugins"]["enabled"]


def test_compose_has_hermes_init_bootstrap_and_completed_dependency() -> None:
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]

    assert "hermes" in services["mcp"]["profiles"]
    assert "hermes_init" in services
    init_svc = services["hermes_init"]
    assert init_svc["profiles"] == ["hermes"]
    assert init_svc["restart"] == "no"
    assert any("config.template.yaml:ro" in v for v in init_svc["volumes"])
    assert any("init-hermes-config.sh:ro" in v for v in init_svc["volumes"])

    hermes_svc = services["hermes"]
    assert hermes_svc["depends_on"]["hermes_init"]["condition"] == "service_completed_successfully"
    assert "ports" not in hermes_svc

    script = (REPO_ROOT / "services/hermes/scripts/init-hermes-config.sh").read_text(encoding="utf-8")
    assert "HERMES_FORCE_CONFIG_RESET" in script
    assert "0666" not in script
    assert "0600" in script
    assert "10000" in script


def test_init_hermes_config_script_execution(tmp_path: Path) -> None:
    """Execute init-hermes-config.sh against a temp dir: first copy, preserve, and explicit reset."""
    import os
    import shutil
    import subprocess

    # Prefer Git Bash on Windows (avoids WSL path translation issues), else sh/bash on POSIX
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    shell = str(git_bash) if git_bash.exists() else (shutil.which("sh") or shutil.which("bash"))
    assert shell is not None, "Se requiere sh o bash para ejecutar la prueba de bootstrap"

    script_path = REPO_ROOT / "services/hermes/scripts/init-hermes-config.sh"
    data_dir = tmp_path / "opt_data"
    data_dir.mkdir()
    template = data_dir / "config.template.yaml"
    template.write_text("_config_version: 54\nagent:\n  max_turns: 12\n", encoding="utf-8")
    target = data_dir / "config.yaml"

    env = os.environ.copy()
    env["HERMES_DATA_DIR"] = data_dir.as_posix()
    env["HERMES_FORCE_CONFIG_RESET"] = "false"

    # 1. First run: copies template -> config.yaml
    r1 = subprocess.run([shell, script_path.as_posix()], env=env, capture_output=True, text=True, check=False)
    assert r1.returncode == 0, f"stdout={r1.stdout} stderr={r1.stderr}"
    assert target.exists()
    assert target.read_text(encoding="utf-8") == template.read_text(encoding="utf-8")

    # 2. Second run: preserves user-modified config.yaml
    target.write_text("_config_version: 54\nagent:\n  max_turns: 20\n", encoding="utf-8")
    r2 = subprocess.run([shell, script_path.as_posix()], env=env, capture_output=True, text=True, check=False)
    assert r2.returncode == 0, f"stdout={r2.stdout} stderr={r2.stderr}"
    assert "max_turns: 20" in target.read_text(encoding="utf-8")

    # 3. Explicit reset: overwrites config.yaml with template
    env["HERMES_FORCE_CONFIG_RESET"] = "true"
    r3 = subprocess.run([shell, script_path.as_posix()], env=env, capture_output=True, text=True, check=False)
    assert r3.returncode == 0, f"stdout={r3.stdout} stderr={r3.stderr}"
    assert target.read_text(encoding="utf-8") == template.read_text(encoding="utf-8")


def test_pre_tool_call_supports_v0234_deferred_meta_tools_fail_closed() -> None:
    """Reproduce Hermes v0.23.4 deferred tool discovery/dispatch (tool_describe/tool_search/tool_call)."""
    _, on_pre_llm_call, on_pre_tool_call, _, _ = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=SessionActorRegistry(),
    )

    # Unverified session must STILL fail closed even for meta-tools
    blocked_unverified = on_pre_tool_call(
        "tool_search", {"queries": ["search_products"]}, session_id="sess-unverified"
    )
    assert blocked_unverified is not None
    assert "SESSION_NOT_VERIFIED" in blocked_unverified["message"]

    # Bind verified Telegram operator
    assert on_pre_llm_call(
        session_id="sess-v0234",
        user_message="Busca los productos en DEV",
        is_first_turn=True,
        model="gpt-6.2-sol",
        platform="telegram",
        sender_id=ALLOWED_USER_A,
    ) is None

    # Read-only deferred discovery allowed
    assert on_pre_tool_call("tool_describe", {"names": ["search_products"]}, session_id="sess-v0234") is None
    assert on_pre_tool_call("tool_search", {"queries": ["search_products"]}, session_id="sess-v0234") is None

    # tool_call dispatching to prefixed read-only tool allowed
    assert on_pre_tool_call(
        "tool_call",
        {"calls": [{"name": "lacasadeljean_inventory__search_products", "arguments": {}}]},
        session_id="sess-v0234",
    ) is None

    # tool_call dispatching to direct write tool or built-in tool MUST be blocked
    blocked_write = on_pre_tool_call(
        "tool_call",
        {"calls": [{"name": "create_product_draft", "arguments": {"name": "X"}}]},
        session_id="sess-v0234",
    )
    assert blocked_write is not None and "TOOL_NOT_ALLOWED" in blocked_write["message"]

    blocked_builtin = on_pre_tool_call(
        "tool_call",
        {"calls": [{"name": "terminal", "arguments": {"command": "ls"}}]},
        session_id="sess-v0234",
    )
    assert blocked_builtin is not None and "TOOL_NOT_ALLOWED" in blocked_builtin["message"]

    # Spoofed arguments inside tool_call MUST be blocked
    blocked_spoof = on_pre_tool_call(
        "tool_call",
        {"calls": [{"name": "lacasadeljean_inventory__search_products", "arguments": {"telegram_user_id": 999}}]},
        session_id="sess-v0234",
    )
    assert blocked_spoof is not None and "IDENTITY_SPOOFING_BLOCKED" in blocked_spoof["message"]


def test_deterministic_propose_borrador_and_cancel_in_gateway() -> None:
    """Deterministic PROPONER BORRADOR in post_gateway_admission mints a real prop_id without mutating inventory."""
    import re

    mcp_calls: list[httpx.Request] = []

    def fake_mcp(request: httpx.Request) -> httpx.Response:
        mcp_calls.append(request)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "1", "result": {"structuredContent": {"ok": True}}})

    on_post_admission, _, _, _, _ = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=SessionActorRegistry(),
        transport=httpx.MockTransport(fake_mcp),
    )

    # Unauthorized user -> blocked fail-closed, 0 MCP calls
    denied = on_post_admission(
        platform="telegram",
        source={"user_id": 999999, "chat_type": "dm", "chat_id": 999999},
        text="PROPONER BORRADOR cat-1 | TEST-DEV-001 | jean-prueba-dev | Jean Prueba DEV",
    )
    assert denied is not None and denied["action"] == "handled"
    assert "USER_NOT_ALLOWED" in denied["reply"]
    assert len(mcp_calls) == 0

    # Authorized user -> a conversational preview, with no internal ID exposed.
    proposed = on_post_admission(
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_type": "dm", "chat_id": ALLOWED_USER_A},
        text="PROPONER BORRADOR cat-1 | TEST-DEV-001 | jean-prueba-dev | Jean Prueba DEV",
    )
    assert proposed is not None and proposed["action"] == "handled"
    assert "borrador" in proposed["reply"]
    assert "prop_" not in proposed["reply"]
    assert "Sí, hazlo" in proposed["reply"]
    assert len(mcp_calls) == 0

    # Cancel -> 0 MCP calls
    cancelled = on_post_admission(
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_type": "dm", "chat_id": ALLOWED_USER_A},
        text="No, cancela",
    )
    assert cancelled is not None and cancelled["action"] == "handled"
    assert "no hice ningún cambio" in cancelled["reply"]
    assert len(mcp_calls) == 0

    # Ambiguous commands still cannot trigger a write.
    for bad_confirm in ("confirmar", "CONFIRMAR prop_invalido_xyz", "cancelar algo"):
        bare = on_post_admission(
            platform="telegram",
            source={"user_id": ALLOWED_USER_A, "chat_type": "dm", "chat_id": ALLOWED_USER_A},
            text=bad_confirm,
        )
        assert bare is not None and bare["action"] == "handled"
        assert "No" in bare["reply"]
    assert len(mcp_calls) == 0

    # Bracketed [prop_id] in lowercase -> accepted cleanly without falling through to LLM
    prop2 = on_post_admission(
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_type": "dm", "chat_id": ALLOWED_USER_A},
        text="PROPONER BORRADOR cat-1 | TEST-DEV-BRACKET | jean-bracket | Jean Bracket",
    )
    assert prop2 is not None and prop2["action"] == "handled"
    assert "prop_" not in prop2["reply"]
    cancelled_bracket = on_post_admission(
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_type": "dm", "chat_id": ALLOWED_USER_A},
        text="no, cancela",
    )
    assert cancelled_bracket is not None and cancelled_bracket["action"] == "handled"
    assert "no hice ningún cambio" in cancelled_bracket["reply"]
    assert len(mcp_calls) == 0


def test_deterministic_variant_price_stock_photo_status_in_gateway() -> None:
    """All remaining deterministic PROPONER commands mint real prop_ids fail-closed without mutating inventory."""
    import re

    mcp_calls: list[dict[str, Any]] = []

    def fake_mcp(request: httpx.Request) -> httpx.Response:
        mcp_calls.append({"url": str(request.url)})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "1", "result": {"ok": True}})

    on_post_admission, _, _, _, _ = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=SessionActorRegistry(),
        transport=httpx.MockTransport(fake_mcp),
    )

    src = {"user_id": ALLOWED_USER_A, "chat_type": "dm", "chat_id": ALLOWED_USER_A}
    commands = [
        ("PROPONER VARIANTE prod-1 | SKU-32-AZ | 32 | Azul", "create_variant"),
        ("PROPONER PRECIO prod-1 | 39.99 | 49.99", "set_product_price"),
        ("PROPONER PRECIO prod-1 | 25.00.", "set_product_price"),
        ("PROPONER PRECIO prod-1 | B/.25.00", "set_product_price"),
        ("PROPONER PRECIO prod-1 | 25,00", "set_product_price"),
        ("PROPONER STOCK var-1 | in | initial_stock | 10", "record_stock_movement"),
        ("PROPONER ESTADO prod-1 | published", "set_product_publication_status"),
        ("PROPONER ESTADO prod-1 | archived", "set_product_publication_status"),
    ]
    for cmd, expected_op in commands:
        res = on_post_admission(platform="telegram", source=src, text=cmd)
        assert res is not None and res["action"] == "handled", f"Not handled: {cmd}"
        assert "Responde de forma natural" in res["reply"]
        assert "prop_" not in res["reply"]

    # PROPONER FOTO without a staged Telegram photo MUST fail closed
    photo_fail = on_post_admission(
        platform="telegram",
        source=src,
        text="PROPONER FOTO prod-1 | original | latest | true",
    )
    assert photo_fail is not None and photo_fail["action"] == "handled"
    assert "⛔" in photo_fail["reply"]
    assert len(mcp_calls) == 0


def test_consolidated_create_complete_product_proposal_single_confirmation() -> None:
    """One propose_inventory_write(action='create_complete_product') mints ONE prop_id covering product+variant+price+stock+publish."""
    registry = SessionActorRegistry()
    _, pre_llm, _, _, handlers = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=registry,
    )
    assert pre_llm(session_id="sess-one-step", conversation_id="conv-1", platform="telegram", sender_id=ALLOWED_USER_A) is None

    raw = handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "arguments": {
                "category_id": "cat-bermudas",
                "sku": "BERMUDA-ONE-01",
                "name": "Bermuda Consolidada",
                "slug": "bermuda-consolidada",
                "amount_pab": "25.00",
                "variants": [{"sku": "BERMUDA-ONE-01-56", "size": "5/6", "color": "Azul", "initial_stock": 1}],
                "publication_status": "published",
            },
            "source_modality": "photo",
        },
        session_id="sess-one-step",
    )
    parsed = json.loads(raw)
    assert parsed["ok"] is True
    assert "proposal_id" not in parsed
    assert "Bermuda Consolidada" in parsed["preview"]
    assert "B/. 25.00" in parsed["preview"]
    assert "prop_" not in parsed["preview"]


def test_native_vision_image_url_without_marker_stages_cached_file_by_hash(tmp_path) -> None:
    """Native vision routing (image_url without [Image attached at: ...]) stages matching cached image by SHA-256."""
    import base64 as _b64
    from io import BytesIO
    from PIL import Image
    from services.hermes.plugins.lacasadeljean_mcp_bridge.media import StagedPhotoRegistry

    cache_dir = tmp_path / "cache" / "images"
    cache_dir.mkdir(parents=True)
    buf = BytesIO()
    Image.new("RGB", (64, 64), color=(30, 80, 160)).save(buf, format="JPEG")
    jpeg_bytes = buf.getvalue()
    cached_img = cache_dir / "img_native_test.jpg"
    cached_img.write_bytes(jpeg_bytes)

    staged = StagedPhotoRegistry(allowed_roots=(cache_dir,))
    registry = SessionActorRegistry()
    _, pre_llm, _, _, handlers = build_hooks_and_handlers(
        config=_make_config(),
        session_registry=registry,
        staged_photos=staged,
    )
    data_url = "data:image/jpeg;base64," + _b64.b64encode(jpeg_bytes).decode("ascii")
    user_msg = [
        {"type": "text", "text": "Crea un jean azul talla 30 precio 35 stock 2 borrador"},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]
    assert (
        pre_llm(
            session_id="sess-native-img",
            conversation_id="conv-native-img",
            platform="telegram",
            sender_id=ALLOWED_USER_A,
            user_message=user_msg,
        )
        is None
    )

    raw = handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "arguments": {
                "category_id": "cat-jeans",
                "name": "Jean Azul Nativo",
                "amount_pab": "35.00",
                "variants": [{"size": "30", "color": "Azul", "initial_stock": 2}],
                "publication_status": "draft",
            },
            "staged_attachment_id": "latest",
            "photo_choice": "original",
            "source_modality": "photo",
        },
        session_id="sess-native-img",
    )
    parsed = json.loads(raw)
    assert parsed["ok"] is True, parsed
    assert "proposal_id" not in parsed
    assert "Jean Azul Nativo" in parsed["preview"]
    assert "LDJ-JEANAZULNA-" not in parsed["preview"]
    assert "jean-azul-nativo-" not in parsed["preview"]
    assert "Foto: incluida" in parsed["preview"]


def test_post_gateway_admission_activar_superadmin_dm_and_fail_closed() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
                "actor": request.headers.get("X-Actor-Assertion"),
            }
        )
        return httpx.Response(
            201,
            json={
                "activation_url": "https://lacasadeljean.mena.date/superadmin/activar?token=abc123tokenvalue",
                "expires_at": "2026-12-07T23:45:00Z",
                "email": "kjmg2325@gmail.com",
            },
        )

    transport = httpx.MockTransport(handler)
    post_gw, _, _, _, _ = build_hooks_and_handlers(config=_make_config(), transport=transport)

    # Unauthorized Telegram user fails closed
    denied = post_gw(
        session_key="telegram:dm:999999999",
        platform="telegram",
        source={"user_id": 999999999, "chat_type": "private", "chat_id": 999999999},
        text="ACTIVAR SUPERADMIN",
    )
    assert denied is not None and denied["action"] == "handled"
    assert "USER_NOT_ALLOWED" in denied["reply"]
    assert len(captured) == 0

    # Group chat fails closed
    group_denied = post_gw(
        session_key="telegram:group:-100123",
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_type": "group", "chat_id": -100123},
        text="ACTIVAR SUPERADMIN",
    )
    assert group_denied is not None and group_denied["action"] == "handled"
    assert "GROUP_CHAT_NOT_ALLOWED" in group_denied["reply"]
    assert len(captured) == 0

    # Allowed DM user receives one-time activation link outside LLM
    ok = post_gw(
        session_key=f"telegram:dm:{ALLOWED_USER_A}",
        platform="telegram",
        source={"user_id": ALLOWED_USER_A, "chat_type": "private", "chat_id": ALLOWED_USER_A},
        text="ACTIVAR SUPERADMIN.",
    )
    assert ok is not None and ok["action"] == "handled"
    assert "https://lacasadeljean.mena.date/superadmin/activar?token=abc123tokenvalue" in ok["reply"]
    assert "kjmg2325@gmail.com" in ok["reply"]
    assert len(captured) == 1
    assert captured[0]["url"].endswith("/internal/superadmin-activation/request")
    assert captured[0]["actor"] is not None


def test_new_proposal_supersedes_previous_and_repeated_assent_never_approves_old(tmp_path: Path) -> None:
    """Creating a second proposal supersedes the first so repeating 'Vale hazlo' never approves a stale item."""
    captured: list[dict[str, Any]] = []

    def fake_mcp(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": {"ok": True}}},
        )

    cfg = _make_config()
    approvals = TrustedApprovalStore()
    wf = ProposalWorkflowManager(config=cfg, approval_store=approvals, default_ttl_seconds=120)
    registry = SessionActorRegistry()
    staged = StagedPhotoRegistry(allowed_roots=(tmp_path,))
    post, pre_llm, _, _, handlers = build_hooks_and_handlers(
        config=cfg,
        session_registry=registry,
        approval_store=approvals,
        workflow_manager=wf,
        staged_photos=staged,
        transport=httpx.MockTransport(fake_mcp),
    )

    # Stage a real photo in the allowed cache dir (New Balance 530 blanca/plateada)
    buf = BytesIO()
    Image.new("RGB", (600, 600), color=(240, 240, 245)).save(buf, format="JPEG")
    raw_jpeg = buf.getvalue()
    img_path = tmp_path / "nb530.jpg"
    img_path.write_bytes(raw_jpeg)
    data_url = f"data:image/jpeg;base64,{base64.b64encode(raw_jpeg).decode('ascii')}"
    multimodal_msg = [
        {"type": "text", "text": f"New Balance 530 blanca/plateada talla 43 stock 1 precio $50\n[Image attached at: {img_path}]"},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]
    assert pre_llm(session_id="owner-session", platform="telegram", sender_id=ALLOWED_USER_A, user_message=multimodal_msg) is None

    # Proposal 1 (old item)
    p1 = json.loads(handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "arguments": {
                "category_id": "tenis",
                "name": "Nike Dunk Old",
                "amount_pab": 40,
                "variants": [{"size": "42", "color": "Negro", "initial_stock": 2}],
                "publication_status": "draft",
            },
        },
        session_id="owner-session",
    ))
    assert p1["ok"] is True

    # Proposal 2 (exact New Balance 530 scenario with int price 50 + staged photo)
    p2 = json.loads(handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "source_modality": "photo",
            "photo_choice": "pillow_optimize",
            "staged_attachment_id": "latest",
            "arguments": {
                "category_id": "tenis",
                "name": "New Balance 530",
                "amount_pab": 50,
                "variants": [{"size": "43", "color": "blanca/plateada", "initial_stock": 1}],
                "publication_status": "published",
            },
        },
        session_id="owner-session",
    ))
    assert p2["ok"] is True
    assert "New Balance 530" in p2["preview"]
    assert "B/. 50.00" in p2["preview"]
    assert "Talla 43 · blanca/plateada · 1 en stock" in p2["preview"]
    assert "Foto: incluida" in p2["preview"]
    assert "Se publicará en el catálogo." in p2["preview"]
    for leaked in ("prop_", "sku", "slug", "idempotency", "image_base64", "att_"):
        assert leaked not in p2["preview"].lower()

    # Proposal 1 must now be superseded
    dm_session = f"telegram:dm:{ALLOWED_USER_A}"
    pending = wf.list_pending_for_session(telegram_user_id=ALLOWED_USER_A, session_id=dm_session)
    assert len(pending) == 1
    assert pending[0].arguments["name"] == "New Balance 530"
    superseded = [p for p in wf._proposals.values() if p.arguments["name"] == "Nike Dunk Old"][0]
    assert superseded.status == "superseded"

    source = {"user_id": ALLOWED_USER_A, "chat_id": ALLOWED_USER_A, "chat_type": "dm"}
    first_confirm = post(platform="telegram", source=source, text="Vale hazlo")
    assert first_confirm["action"] == "handled"
    assert "✅" in first_confirm["reply"]
    assert len(captured) == 1
    sent_args = captured[0]["params"]["arguments"]
    assert sent_args["name"] == "New Balance 530"
    assert sent_args["amount_pab"] == "50.00"
    assert sent_args["publication_status"] == "published"
    assert sent_args["variants"][0]["size"] == "43"
    assert sent_args["variants"][0]["initial_stock"] == 1
    assert sent_args["content_type"] == "image/webp"
    assert sent_args["image_base64"]

    # Repeating "Vale hazlo" must NOT fall back to Proposal 1
    repeat_confirm = post(platform="telegram", source=source, text="Vale hazlo")
    assert repeat_confirm["action"] == "handled"
    assert "No hay ningún cambio pendiente" in repeat_confirm["reply"]
    assert len(captured) == 1

    # Explicit confirmation of superseded Proposal 1 also fails closed
    explicit_old = post(platform="telegram", source=source, text=f"CONFIRMAR {superseded.proposal_id}")
    assert explicit_old["action"] == "handled"
    assert "PROPOSAL_SUPERSEDED" in explicit_old["reply"]
    assert len(captured) == 1


def test_mcp_error_result_marks_failed_and_does_not_retry_blindly() -> None:
    """When MCP returns isError=True or structuredContent ok=False, status becomes failed and reply is natural."""
    captured: list[dict[str, Any]] = []

    def mcp_error_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "isError": True,
                    "structuredContent": {"ok": False, "error": "VALIDATION_ERROR"},
                },
            },
        )

    cfg = _make_config()
    approvals = TrustedApprovalStore()
    wf = ProposalWorkflowManager(config=cfg, approval_store=approvals, default_ttl_seconds=120)
    registry = SessionActorRegistry()
    post, pre_llm, _, _, handlers = build_hooks_and_handlers(
        config=cfg,
        session_registry=registry,
        approval_store=approvals,
        workflow_manager=wf,
        transport=httpx.MockTransport(mcp_error_handler),
    )
    assert pre_llm(session_id="owner-session", platform="telegram", sender_id=ALLOWED_USER_A) is None
    prop = json.loads(handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "arguments": {
                "category_id": "tenis",
                "name": "New Balance 530",
                "amount_pab": 50,
                "variants": [{"size": "43", "color": "blanca/plateada", "initial_stock": 1}],
                "publication_status": "published",
            },
        },
        session_id="owner-session",
    ))
    assert prop["ok"] is True

    source = {"user_id": ALLOWED_USER_A, "chat_id": ALLOWED_USER_A, "chat_type": "dm"}
    reply1 = post(platform="telegram", source=source, text="Vale hazlo")
    assert reply1["action"] == "handled"
    assert "No pude completar el cambio" in reply1["reply"]
    assert "VALIDATION_ERROR" not in reply1["reply"]
    assert len(captured) == 1

    latest = list(wf._proposals.values())[0]
    assert latest.status == "failed"

    # Repeating "Vale hazlo" does NOT retry blindly
    reply2 = post(platform="telegram", source=source, text="Vale hazlo")
    assert reply2["action"] == "handled"
    assert "No hay ningún cambio pendiente" in reply2["reply"]
    assert len(captured) == 1


def test_ambiguous_replies_do_not_confirm_and_expired_proposal_reports_expiry() -> None:
    """Ambiguous replies pass through without mutating; expired proposals report expiry cleanly."""
    captured: list[dict[str, Any]] = []
    now_box = [1000.0]

    def mcp_ok_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"ok": True}})

    cfg = _make_config()
    approvals = TrustedApprovalStore()
    wf = ProposalWorkflowManager(config=cfg, approval_store=approvals, default_ttl_seconds=120)
    registry = SessionActorRegistry()
    post, pre_llm, _, _, handlers = build_hooks_and_handlers(
        config=cfg,
        session_registry=registry,
        approval_store=approvals,
        workflow_manager=wf,
        transport=httpx.MockTransport(mcp_ok_handler),
        clock=lambda: now_box[0],
    )
    assert pre_llm(session_id="owner-session", platform="telegram", sender_id=ALLOWED_USER_A) is None
    prop = json.loads(handlers["propose_inventory_write"](
        {
            "action": "create_complete_product",
            "arguments": {
                "category_id": "tenis",
                "name": "New Balance 530",
                "amount_pab": 50,
                "variants": [{"size": "42", "color": "Blanco y plateado", "initial_stock": 1}],
                "publication_status": "published",
            },
        },
        session_id="owner-session",
    ))
    assert prop["ok"] is True

    source = {"user_id": ALLOWED_USER_A, "chat_id": ALLOWED_USER_A, "chat_type": "dm"}
    for ambiguous in ("tal vez", "creo que sí", "sí, pero cambia el precio a 45"):
        assert post(platform="telegram", source=source, text=ambiguous) is None
    assert len(captured) == 0

    # Advance clock past TTL (120s) -> "Sí, hazlo" must report expiry and NOT execute
    now_box[0] += 121.0
    expired_reply = post(platform="telegram", source=source, text="Sí, hazlo")
    assert expired_reply is not None
    assert expired_reply["action"] == "handled"
    assert "expiró" in expired_reply["reply"]
    assert len(captured) == 0



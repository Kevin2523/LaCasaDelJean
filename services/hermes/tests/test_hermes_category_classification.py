"""Unit tests for Hermes natural-language category prompt and automatic classification."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[3]
HERMES_PLUGIN_ROOT = REPO_ROOT / "services" / "hermes" / "plugins"
if str(HERMES_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(HERMES_PLUGIN_ROOT))

from lacasadeljean_mcp_bridge import (  # type: ignore[import-not-found]
    PROPOSAL_TOOL_NAME,
    BridgeConfig,
    ProposalWorkflowManager,
    SessionActorRegistry,
    TrustedApprovalStore,
    build_hooks_and_handlers,
)


def _make_handlers():
    config = BridgeConfig(
        mcp_url="http://mcp.local/mcp",
        shared_secret="test-shared-secret",
        actor_assertion_secret="test-actor-secret",
        approval_signing_secret="test-approval-secret",
        allowed_telegram_users=frozenset({1001}),
        timeout_seconds=5.0,
    )
    reg = SessionActorRegistry()
    approvals = TrustedApprovalStore()
    wf = ProposalWorkflowManager(config=config, approval_store=approvals, default_ttl_seconds=120)
    _, pre_hook, _, _, handlers = build_hooks_and_handlers(
        config=config,
        session_registry=reg,
        approval_store=approvals,
        workflow_manager=wf,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
    )
    pre_hook(session_id="sess-cat-test", user_message="hola", platform="telegram", sender_id="1001")
    return handlers, wf


def test_hermes_asks_category_in_natural_spanish_for_ambiguous_product() -> None:
    handlers, wf = _make_handlers()
    raw = handlers[PROPOSAL_TOOL_NAME](
        {
            "action": "create_complete_product",
            "arguments": {
                "name": "Edición Especial 2026",
                "amount_pab": 35,
                "variants": [{"size": "U", "color": "Negro", "initial_stock": 2}],
                "publication_status": "published",
            },
        },
        task_id="sess-cat-test",
    )
    res = json.loads(raw)
    assert res["status"] == "needs_category"
    assert "Zapatillas" in res["message"]
    assert "Suéter" in res["message"]
    assert "Medias" in res["message"]
    assert wf.list_pending_for_session(telegram_user_id=1001, session_id="sess-cat-test") == []


def test_hermes_infers_zapatillas_for_nb530_and_normalizes_explicit_sueter() -> None:
    handlers, wf = _make_handlers()
    raw_nb = handlers[PROPOSAL_TOOL_NAME](
        {
            "action": "create_complete_product",
            "arguments": {
                "name": "New Balance 530",
                "amount_pab": 50,
                "variants": [{"size": "42", "color": "Blanco", "initial_stock": 1}],
                "publication_status": "published",
            },
        },
        task_id="sess-cat-test",
    )
    res_nb = json.loads(raw_nb)
    assert res_nb["ok"] is True
    pending_nb = wf.list_pending_for_session(telegram_user_id=1001, session_id="telegram:dm:1001")
    assert len(pending_nb) == 1
    assert pending_nb[0].arguments["category_slug"] == "zapatillas"

    raw_sueter = handlers[PROPOSAL_TOOL_NAME](
        {
            "action": "create_complete_product",
            "arguments": {
                "name": "Edición Especial 2026",
                "category_name": "Suéter",
                "amount_pab": 35,
                "variants": [{"size": "M", "color": "Negro", "initial_stock": 2}],
                "publication_status": "published",
            },
        },
        task_id="sess-cat-test",
    )
    res_sueter = json.loads(raw_sueter)
    assert res_sueter["ok"] is True
    pending_sueter = wf.list_pending_for_session(telegram_user_id=1001, session_id="telegram:dm:1001")
    assert len(pending_sueter) == 1
    assert pending_sueter[0].arguments["category_slug"] == "sueter"

"""Tests for Super Admin RBAC, secure cookies/CSRF, soft-delete, and redacted Hermes/MCP logs."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.redaction import REDACTED_VALUE, redact_data, redact_text
from app.core.security import hash_password
from app.db.bootstrap_admin import ensure_default_roles
from app.db.session import build_session_factory
from app.main import create_app
from app.models.audit import AuditEvent
from app.models.auth import User
from app.models.catalog import Category

TEST_JWT_SECRET = "test-only-super-secret-jwt-key-with-at-least-48-chars-123456"
TEST_MCP_SECRET = "test-internal-mcp-shared-secret-32-chars-min"


def _make_client(engine: Engine, *, base_url: str = "http://testserver") -> TestClient:
    settings = Settings(
        app_env="test",
        jwt_secret_key=TEST_JWT_SECRET,
        hermes_mcp_shared_secret=TEST_MCP_SECRET,
        access_token_ttl_minutes=60,
    )
    app = create_app(session_factory=build_session_factory(engine), settings=settings)
    return TestClient(app, base_url=base_url)


def _create_user(
    session: Session,
    *,
    role_name: str,
    email: str,
    password: str = "StrongSecret#2026!",
    full_name: str = "Test User",
) -> User:
    roles = ensure_default_roles(session)
    user = User(
        role_id=roles[role_name].id,
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        is_active=True,
    )
    session.add(user)
    session.flush()
    return user


def _login_bearer(client: TestClient, email: str, password: str = "StrongSecret#2026!") -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_redaction_masks_tokens_passwords_base64_and_keys() -> None:
    raw_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signaturepart12345"
    raw_b64_img = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA=="
    raw_tg = "123456789:ABCdefGHIjklMNOpqrsTUVwxyz0123456789"
    raw_text = (
        f"Authorization: Bearer my-secret-token-xyz jwt={raw_jwt} "
        f"bot={raw_tg} img={raw_b64_img} db=postgresql://user:superpass@host:5432/db"
    )
    cleaned = redact_text(raw_text)
    assert "my-secret-token-xyz" not in cleaned
    assert raw_jwt not in cleaned
    assert raw_tg not in cleaned
    assert "/9j/4AAQ" not in cleaned
    assert "superpass" not in cleaned
    assert "Bearer [REDACTED]" in cleaned
    assert "[REDACTED_JWT]" in cleaned
    assert "[REDACTED_BOT_TOKEN]" in cleaned
    assert "[REDACTED_BASE64_IMAGE]" in cleaned

    nested = redact_data(
        {
            "password": "MyPassword123!",
            "image_base64": "A" * 200,
            "approval_proof": "secret-proof",
            "safe_field": "jean-slim",
            "nested": {"token": "abc", "count": 3},
        }
    )
    assert nested["password"] == REDACTED_VALUE
    assert nested["image_base64"] == REDACTED_VALUE
    assert nested["approval_proof"] == REDACTED_VALUE
    assert nested["safe_field"] == "jean-slim"
    assert nested["nested"]["token"] == REDACTED_VALUE
    assert nested["nested"]["count"] == 3


def test_superadmin_rbac_negative_and_no_public_exposure(
    migrated_db: Engine, db_session: Session
) -> None:
    _create_user(db_session, role_name="viewer", email="viewer@lcdj.test")
    _create_user(db_session, role_name="operator", email="operator@lcdj.test")
    _create_user(db_session, role_name="admin", email="admin@lcdj.test")
    _create_user(db_session, role_name="super_admin", email="super@lcdj.test")
    db_session.commit()

    client = _make_client(migrated_db)

    # Anonymous access must fail closed with 401
    for path in (
        "/api/v1/superadmin/overview",
        "/api/v1/superadmin/logs",
        "/api/v1/superadmin/audit-events",
    ):
        anon_resp = client.get(path)
        assert anon_resp.status_code == 401, f"{path} leaked without auth"

    # viewer, operator, and admin must all get 403 on superadmin routes
    for email in ("viewer@lcdj.test", "operator@lcdj.test", "admin@lcdj.test"):
        token = _login_bearer(client, email)
        for path in (
            "/api/v1/superadmin/overview",
            "/api/v1/superadmin/logs",
            "/api/v1/superadmin/audit-events",
        ):
            resp = client.get(path, headers={"Authorization": f"Bearer {token}"})
            assert resp.status_code == 403, f"{email} unexpectedly accessed {path}: {resp.text}"

    # super_admin succeeds with 200
    super_token = _login_bearer(client, "super@lcdj.test")
    ov = client.get("/api/v1/superadmin/overview", headers={"Authorization": f"Bearer {super_token}"})
    assert ov.status_code == 200, ov.text
    assert "retention" in ov.json()


def test_cookie_session_and_csrf_protection(
    migrated_db: Engine, db_session: Session
) -> None:
    _create_user(db_session, role_name="super_admin", email="super@lcdj.test")
    cat = Category(name="Jeans", slug="jeans", display_order=1, is_active=True)
    db_session.add(cat)
    db_session.commit()

    client = _make_client(migrated_db, base_url="https://testserver")
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "super@lcdj.test", "password": "StrongSecret#2026!"},
    )
    assert login_resp.status_code == 200, login_resp.text
    set_cookie_headers = login_resp.headers.get_list("set-cookie")
    joined_cookies = "\n".join(set_cookie_headers).lower()
    assert "lcdj_session=" in joined_cookies
    assert "httponly" in joined_cookies
    assert "secure" in joined_cookies
    assert "lcdj_csrf_token=" in joined_cookies

    csrf_token = client.cookies.get("lcdj_csrf_token")
    assert csrf_token

    # Cookie-authenticated GET works without CSRF header
    me_resp = client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["role"] == "super_admin"

    # Cookie-authenticated POST without X-CSRF-Token must fail with 403
    no_csrf_resp = client.post(
        "/api/v1/admin/products",
        json={
            "category_id": str(cat.id),
            "sku": "LCDJ-CSRF-001",
            "name": "Jean CSRF",
            "slug": "jean-csrf",
            "publication_status": "draft",
        },
    )
    assert no_csrf_resp.status_code == 403

    # Cookie-authenticated POST with matching X-CSRF-Token succeeds
    with_csrf_resp = client.post(
        "/api/v1/admin/products",
        json={
            "category_id": str(cat.id),
            "sku": "LCDJ-CSRF-001",
            "name": "Jean CSRF",
            "slug": "jean-csrf",
            "publication_status": "draft",
        },
        headers={"X-CSRF-Token": csrf_token},
    )
    assert with_csrf_resp.status_code == 201, with_csrf_resp.text

    # Logout with CSRF revokes session
    logout_resp = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert logout_resp.status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_product_soft_delete_archive_preserves_audit_and_hides_from_public(
    migrated_db: Engine, db_session: Session
) -> None:
    _create_user(db_session, role_name="super_admin", email="super@lcdj.test")
    cat = Category(name="Jeans", slug="jeans", display_order=1, is_active=True)
    db_session.add(cat)
    db_session.commit()

    client = _make_client(migrated_db)
    token = _login_bearer(client, "super@lcdj.test")
    headers = {"Authorization": f"Bearer {token}"}

    created = client.post(
        "/api/v1/admin/products/complete",
        headers=headers,
        json={
            "category_id": str(cat.id),
            "sku": "LCDJ-ARCH-001",
            "name": "Jean Archivable",
            "slug": "jean-archivable",
            "amount_pab": "49.90",
            "publication_status": "published",
            "idempotency_key": "idem-arch-1",
            "variants": [
                {"sku": "LCDJ-ARCH-001-32", "size": "32", "color": "Azul", "initial_stock": 5}
            ],
        },
    )
    assert created.status_code == 201, created.text
    prod_id = created.json()["id"]

    # Visible in public catalog before archive
    pub_before = client.get("/api/v1/products")
    assert pub_before.status_code == 200
    assert any(item["id"] == prod_id for item in pub_before.json()["items"])

    # Soft delete via DELETE /api/v1/admin/products/{id}
    archived = client.delete(f"/api/v1/admin/products/{prod_id}", headers=headers)
    assert archived.status_code == 200, archived.text
    assert archived.json()["publication_status"] == "archived"
    assert archived.json()["variants"][0]["publication_status"] == "archived"

    # Hidden from public catalog after archive
    pub_after = client.get("/api/v1/products")
    assert pub_after.status_code == 200
    assert all(item["id"] != prod_id for item in pub_after.json()["items"])

    # Audit event recorded with soft_delete metadata
    audit = db_session.scalar(
        select(AuditEvent).where(
            AuditEvent.entity_id == uuid.UUID(prod_id),
            AuditEvent.entity_type == "product",
            AuditEvent.action == "archived",
        )
    )
    assert audit is not None
    assert audit.event_metadata.get("soft_delete") is True


def test_internal_log_ingestion_redaction_filters_and_pagination(
    migrated_db: Engine, db_session: Session
) -> None:
    _create_user(db_session, role_name="super_admin", email="super@lcdj.test")
    db_session.commit()

    client = _make_client(migrated_db)

    # Internal ingestion must fail closed without X-Internal-MCP-Token
    unauth = client.post(
        "/api/v1/internal/mcp/logs",
        json={"source": "hermes", "level": "INFO", "event_type": "test", "message": "hello"},
    )
    assert unauth.status_code == 401

    # Ingest Hermes & MCP logs containing sensitive tokens and base64
    resp1 = client.post(
        "/api/v1/internal/mcp/logs",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET},
        json={
            "source": "hermes",
            "level": "INFO",
            "event_type": "hermes_mcp_request",
            "message": "Bearer super-secret-jwt-token data:image/png;base64,AAAA1234",
            "actor_telegram_id": 5934098780,
            "request_id": "req-hermes-1",
            "details": {"password": "raw-password", "image_base64": "B" * 160, "tool": "search"},
        },
    )
    assert resp1.status_code == 201, resp1.text

    resp2 = client.post(
        "/api/v1/internal/mcp/logs",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET},
        json={
            "source": "mcp",
            "level": "ERROR",
            "event_type": "mcp_auth_rejected",
            "message": "Rejected invalid token",
            "request_id": "req-mcp-2",
            "details": {"code": "UNAUTHORIZED"},
        },
    )
    assert resp2.status_code == 201, resp2.text

    super_token = _login_bearer(client, "super@lcdj.test")
    logs_resp = client.get(
        "/api/v1/superadmin/logs?source=hermes&page=1&page_size=10",
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert logs_resp.status_code == 200, logs_resp.text
    body = logs_resp.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert "super-secret-jwt-token" not in item["message"]
    assert "AAAA1234" not in item["message"]
    assert item["details"]["password"] == REDACTED_VALUE
    assert item["details"]["image_base64"] == REDACTED_VALUE
    assert item["details"]["tool"] == "search"
    assert body["retention"]["storage_backend"] == "postgresql"


def test_mcp_actor_exchange_automatically_populates_service_logs(
    migrated_db: Engine, db_session: Session
) -> None:
    from datetime import datetime, timedelta, timezone

    roles = ensure_default_roles(db_session)
    super_user = User(
        role_id=roles["super_admin"].id,
        email="super-mcp@lcdj.test",
        full_name="Super MCP",
        password_hash=hash_password("StrongSecret#2026!"),
        is_active=True,
        telegram_user_id=5934098780,
    )
    db_session.add(super_user)
    db_session.commit()

    client = _make_client(migrated_db)
    ex_resp = client.post(
        "/api/v1/internal/mcp/exchange",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET, "X-Request-ID": "req-ex-1"},
        json={
            "telegram_user_id": 5934098780,
            "actor_jti": f"jti-{uuid.uuid4().hex}",
            "actor_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
        },
    )
    assert ex_resp.status_code == 200, ex_resp.text

    super_token = _login_bearer(client, "super-mcp@lcdj.test")
    logs_resp = client.get(
        "/api/v1/superadmin/logs?source=mcp&event_type=mcp_actor_exchange",
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert logs_resp.status_code == 200, logs_resp.text
    data = logs_resp.json()
    assert data["total"] >= 1
    assert data["items"][0]["request_id"] == "req-ex-1"
    assert data["items"][0]["actor_telegram_id"] == 5934098780


def test_owner_superadmin_activation_flow_ttl_replay_rate_limit_and_rbac(
    migrated_db: Engine, db_session: Session
) -> None:
    from datetime import datetime, timedelta, timezone
    from urllib.parse import parse_qs, urlparse
    from app.core.redaction import redact_text
    from app.models.auth import SuperAdminActivationToken
    from app.services.auth import reset_activation_rate_limiter

    reset_activation_rate_limiter()
    roles = ensure_default_roles(db_session)
    # Create an unrelated admin@lacasadeljean.com to verify it is NOT promoted
    placeholder_admin = User(
        role_id=roles["admin"].id,
        email="admin@lacasadeljean.com",
        full_name="Placeholder Admin",
        password_hash=hash_password("OtherStrongPass#2026!"),
        is_active=True,
    )
    db_session.add(placeholder_admin)
    db_session.commit()

    client = _make_client(migrated_db)

    # 1. Non-owner Telegram ID is rejected (403)
    non_owner_resp = client.post(
        "/api/v1/internal/mcp/superadmin-activation/request",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET},
        json={
            "telegram_user_id": 999999999,
            "actor_jti": f"jti-{uuid.uuid4().hex}",
            "actor_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
        },
    )
    assert non_owner_resp.status_code == 403

    # 2. Owner Telegram ID (5934098780) receives a one-time activation URL
    jti_once = f"jti-{uuid.uuid4().hex}"
    req_payload = {
        "telegram_user_id": 5934098780,
        "actor_jti": jti_once,
        "actor_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
    }
    issue_resp = client.post(
        "/api/v1/internal/mcp/superadmin-activation/request",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET, "X-Request-ID": "req-act-1"},
        json=req_payload,
    )
    assert issue_resp.status_code == 201, issue_resp.text
    issued = issue_resp.json()
    assert issued["email"] == "kjmg2325@gmail.com"
    assert "/superadmin/activar?token=" in issued["activation_url"]
    assert "[REDACTED]" in redact_text(issued["activation_url"])

    # 3. Replay of same actor_jti is rejected (401)
    replay_jti_resp = client.post(
        "/api/v1/internal/mcp/superadmin-activation/request",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET},
        json=req_payload,
    )
    assert replay_jti_resp.status_code == 401

    # 4. Cooldown rate limit rejects immediate second request (429)
    cooldown_resp = client.post(
        "/api/v1/internal/mcp/superadmin-activation/request",
        headers={"X-Internal-MCP-Token": TEST_MCP_SECRET},
        json={
            "telegram_user_id": 5934098780,
            "actor_jti": f"jti-{uuid.uuid4().hex}",
            "actor_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
        },
    )
    assert cooldown_resp.status_code == 429

    raw_token = parse_qs(urlparse(issued["activation_url"]).query)["token"][0]

    # 5. Weak password rejected (422)
    weak_resp = client.post(
        "/api/v1/auth/superadmin/activate",
        json={"token": raw_token, "password": "short"},
    )
    assert weak_resp.status_code == 422

    # 6. Owner sets password and activates kjmg2325@gmail.com as super_admin
    owner_password = "OwnerRealSecret#2026!"
    act_resp = client.post(
        "/api/v1/auth/superadmin/activate",
        json={"token": raw_token, "password": owner_password},
    )
    assert act_resp.status_code == 200, act_resp.text
    assert act_resp.json() == {"ok": True, "email": "kjmg2325@gmail.com", "role": "super_admin"}

    # 7. Token replay is rejected (401)
    replay_tok_resp = client.post(
        "/api/v1/auth/superadmin/activate",
        json={"token": raw_token, "password": owner_password},
    )
    assert replay_tok_resp.status_code == 401

    # 8. Expired token is rejected (401)
    expired_raw = "expired_token_value_1234567890"
    import hashlib
    db_session.add(
        SuperAdminActivationToken(
            email="kjmg2325@gmail.com",
            telegram_user_id=5934098780,
            token_hash=hashlib.sha256(expired_raw.encode("utf-8")).hexdigest(),
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=16),
        )
    )
    db_session.commit()
    exp_resp = client.post(
        "/api/v1/auth/superadmin/activate",
        json={"token": expired_raw, "password": owner_password},
    )
    assert exp_resp.status_code == 401

    # 9. Placeholder admin@lacasadeljean.com remains 'admin' and cannot access /superadmin/*
    placeholder_token = _login_bearer(client, "admin@lacasadeljean.com", "OtherStrongPass#2026!")
    assert (
        client.get(
            "/api/v1/superadmin/overview",
            headers={"Authorization": f"Bearer {placeholder_token}"},
        ).status_code
        == 403
    )

    # 10. Owner kjmg2325@gmail.com logs in with cookie/CSRF and accesses /superadmin/*
    https_client = _make_client(migrated_db, base_url="https://testserver")
    login_resp = https_client.post(
        "/api/v1/auth/login",
        json={"email": "kjmg2325@gmail.com", "password": owner_password},
    )
    assert login_resp.status_code == 200, login_resp.text
    assert login_resp.json()["user"]["role"] == "super_admin"
    assert https_client.get("/api/v1/superadmin/overview").status_code == 200
    logs_res = https_client.get("/api/v1/superadmin/logs")
    assert logs_res.status_code == 200
    # Raw token must NEVER appear in service_logs
    assert raw_token not in logs_res.text
    # Cookie-based unsafe method requires X-CSRF-Token
    assert https_client.post("/api/v1/auth/logout").status_code == 403
    csrf_token = https_client.cookies.get("lcdj_csrf_token")
    assert csrf_token
    assert (
        https_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token}).status_code
        == 204
    )

    # 11. Consume rate limit triggers 429 after max attempts
    reset_activation_rate_limiter()
    for _ in range(10):
        client.post(
            "/api/v1/auth/superadmin/activate",
            json={"token": "invalid_token_1234567890", "password": owner_password},
        )
    rate_resp = client.post(
        "/api/v1/auth/superadmin/activate",
        json={"token": "invalid_token_1234567890", "password": owner_password},
    )
    assert rate_resp.status_code == 429


def test_public_telegram_dispatch_sends_only_to_owner_and_never_leaks_token(
    migrated_db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from urllib.parse import parse_qs, urlparse
    from app.services import auth as auth_service

    auth_service.reset_activation_rate_limiter()

    # 1. Missing TELEGRAM_BOT_TOKEN returns 503 cleanly
    client_no_tg = _make_client(migrated_db)
    resp_503 = client_no_tg.post("/api/v1/auth/superadmin/request-telegram-link")
    assert resp_503.status_code == 503

    # 2. Configured TELEGRAM_BOT_TOKEN sends to owner chat_id 5934098780 only
    sent_messages: list[dict[str, object]] = []

    def fake_send(*, bot_token: str, chat_id: int, text: str) -> None:
        sent_messages.append({"bot_token": bot_token, "chat_id": chat_id, "text": text})

    monkeypatch.setattr(auth_service, "_send_telegram_bot_message", fake_send)

    settings = Settings(
        app_env="test",
        jwt_secret_key=TEST_JWT_SECRET,
        hermes_mcp_shared_secret=TEST_MCP_SECRET,
        access_token_ttl_minutes=60,
        telegram_bot_token="123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
        telegram_allowed_users="5934098780",
    )
    app = create_app(session_factory=build_session_factory(migrated_db), settings=settings)
    client = TestClient(app)

    auth_service.reset_activation_rate_limiter()
    resp = client.post("/api/v1/auth/superadmin/request-telegram-link")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    # HTTP response must NEVER contain the activation URL or raw token
    assert "token=" not in resp.text
    assert "/superadmin/activar" not in resp.text

    assert len(sent_messages) == 1
    assert sent_messages[0]["chat_id"] == 5934098780
    dm_text = str(sent_messages[0]["text"])
    assert "https://lacasadeljean.mena.date/superadmin/activar?token=" in dm_text

    # 3. Cooldown rejects immediate second dispatch (429)
    cooldown_resp = client.post("/api/v1/auth/superadmin/request-telegram-link")
    assert cooldown_resp.status_code == 429

    # 4. Extract token from Telegram DM and activate kjmg2325@gmail.com as super_admin
    url_line = next(line for line in dm_text.splitlines() if "token=" in line)
    raw_token = parse_qs(urlparse(url_line.strip()).query)["token"][0]
    owner_password = "TelegramDeliveredPass#2026!"

    act_resp = client.post(
        "/api/v1/auth/superadmin/activate",
        json={"token": raw_token, "password": owner_password},
    )
    assert act_resp.status_code == 200, act_resp.text
    assert act_resp.json() == {"ok": True, "email": "kjmg2325@gmail.com", "role": "super_admin"}

    # 5. Token cannot be replayed
    assert (
        client.post(
            "/api/v1/auth/superadmin/activate",
            json={"token": raw_token, "password": owner_password},
        ).status_code
        == 401
    )

    # 6. Owner logs in and verifies logs do not contain raw token or bot token
    jwt_token = _login_bearer(client, "kjmg2325@gmail.com", owner_password)
    logs_resp = client.get(
        "/api/v1/superadmin/logs",
        headers={"Authorization": f"Bearer {jwt_token}"},
    )
    assert logs_resp.status_code == 200
    assert raw_token not in logs_resp.text
    assert "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890" not in logs_resp.text

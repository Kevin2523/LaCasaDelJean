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

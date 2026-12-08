"""Authentication, session lifecycle, RBAC resolution, and audit query services."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta

import httpx
import jwt
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings, get_settings
from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.db.base import utcnow
from app.db.bootstrap_admin import ensure_default_roles, validate_bootstrap_credentials
from app.models.audit import AuditEvent
from app.models.auth import AuthSession, SuperAdminActivationToken, User
from app.schemas.auth import (
    AuditEventOut,
    AuthUserOut,
    LoginResponse,
    SuperAdminActivationConsumeResponse,
    SuperAdminTelegramDispatchResponse,
)
from app.schemas.common import PaginatedResponse
from app.schemas.logs import ServiceLogCreate
from app.services import logs as log_service
from app.services.errors import (
    DomainValidationError,
    ForbiddenError,
    RateLimitError,
    ServiceUnavailableError,
    UnauthorizedError,
)

_INSECURE_SECRET_PREFIXES = ("CHANGE_ME", "dev-only")


def _validated_jwt_secret(settings: Settings) -> str:
    secret = (settings.jwt_secret_key or "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET_KEY must be configured.")
    if settings.app_env.strip().lower() == "production" and (
        len(secret) < 32 or secret.startswith(_INSECURE_SECRET_PREFIXES)
    ):
        raise RuntimeError(
            "JWT_SECRET_KEY must be a high-entropy secret (>=32 chars) in production."
        )
    return secret


def _to_user_out(user: User) -> AuthUserOut:
    return AuthUserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.name,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
    )


def authenticate_user(
    db: Session,
    *,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> LoginResponse:
    """Authenticate credentials, create an expiring session, and audit the login."""
    cfg = settings or get_settings()
    secret = _validated_jwt_secret(cfg)
    normalized_email = email.strip().lower()

    user = db.scalar(
        select(User)
        .options(joinedload(User.role))
        .where(func.lower(User.email) == normalized_email)
    )
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        raise UnauthorizedError("Credenciales inválidas o usuario inactivo.")

    now = utcnow()
    expires_at = now + timedelta(minutes=cfg.access_token_ttl_minutes)
    auth_session = AuthSession(
        user_id=user.id,
        expires_at=expires_at,
        ip_address=ip_address[:64] if ip_address else None,
        user_agent=user_agent[:255] if user_agent else None,
        created_at=now,
    )
    db.add(auth_session)
    user.last_login_at = now
    db.flush()

    db.add(
        AuditEvent(
            actor_user_id=user.id,
            entity_type="auth_session",
            entity_id=auth_session.id,
            action="login",
            before_state=None,
            after_state={
                "user_id": str(user.id),
                "role": user.role.name,
                "expires_at": expires_at.isoformat(),
            },
            event_metadata={"ip_address": auth_session.ip_address},
            request_id=request_id,
            created_at=now,
        )
    )
    db.flush()

    token = create_access_token(
        user_id=user.id,
        session_id=auth_session.id,
        role=user.role.name,
        expires_at=expires_at,
        secret_key=secret,
        algorithm=cfg.jwt_algorithm,
    )
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_at=expires_at,
        user=_to_user_out(user),
    )


def exchange_telegram_user_for_session(
    db: Session,
    *,
    telegram_user_id: int,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> LoginResponse:
    """Map a verified Telegram numeric ID to an active User and issue a short-lived JWT session."""
    if telegram_user_id <= 0:
        raise ForbiddenError("Identificador de operador Telegram inválido.")

    cfg = settings or get_settings()
    secret = _validated_jwt_secret(cfg)

    user = db.scalar(
        select(User)
        .options(joinedload(User.role))
        .where(User.telegram_user_id == telegram_user_id)
    )
    if user is None or not user.is_active:
        raise ForbiddenError("Operador Telegram no autorizado o inactivo.")

    now = utcnow()
    expires_at = now + timedelta(minutes=cfg.mcp_session_ttl_minutes)
    auth_session = AuthSession(
        user_id=user.id,
        expires_at=expires_at,
        ip_address=None,
        user_agent="mcp-inventory-service",
        created_at=now,
    )
    db.add(auth_session)
    db.flush()

    db.add(
        AuditEvent(
            actor_user_id=user.id,
            entity_type="auth_session",
            entity_id=auth_session.id,
            action="mcp_exchange",
            before_state=None,
            after_state={
                "user_id": str(user.id),
                "role": user.role.name,
                "telegram_user_id": telegram_user_id,
                "expires_at": expires_at.isoformat(),
            },
            event_metadata={"source": "mcp-inventory-service"},
            request_id=request_id,
            created_at=now,
        )
    )
    db.flush()

    token = create_access_token(
        user_id=user.id,
        session_id=auth_session.id,
        role=user.role.name,
        expires_at=expires_at,
        secret_key=secret,
        algorithm=cfg.jwt_algorithm,
    )
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_at=expires_at,
        user=_to_user_out(user),
    )


def resolve_session_and_user(
    db: Session,
    token: str,
    *,
    settings: Settings | None = None,
) -> tuple[AuthSession, User]:
    """Validate Bearer JWT and verify the backing DB session and active user."""
    cfg = settings or get_settings()
    secret = _validated_jwt_secret(cfg)

    try:
        claims = decode_access_token(token, secret_key=secret, algorithm=cfg.jwt_algorithm)
        user_id = uuid.UUID(str(claims["sub"]))
        session_id = uuid.UUID(str(claims["sid"]))
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise UnauthorizedError("Token inválido o expirado.") from exc

    auth_session = db.scalar(
        select(AuthSession)
        .options(joinedload(AuthSession.user).joinedload(User.role))
        .where(AuthSession.id == session_id, AuthSession.user_id == user_id)
    )
    if auth_session is None:
        raise UnauthorizedError("Sesión no encontrada.")

    now = utcnow()
    if auth_session.revoked_at is not None:
        raise UnauthorizedError("La sesión fue cerrada.")
    if auth_session.expires_at <= now:
        raise UnauthorizedError("La sesión ha expirado.")

    user = auth_session.user
    if user is None or not user.is_active:
        raise UnauthorizedError("Usuario inactivo o no autorizado.")

    return auth_session, user


def logout_session(
    db: Session,
    *,
    session_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    request_id: str | None = None,
) -> None:
    """Revoke an active auth session and record an immutable logout audit event."""
    auth_session = db.scalar(
        select(AuthSession).where(
            AuthSession.id == session_id,
            AuthSession.user_id == actor_user_id,
        )
    )
    if auth_session is None or auth_session.revoked_at is not None:
        raise UnauthorizedError("Sesión inválida o ya cerrada.")

    now = utcnow()
    auth_session.revoked_at = now
    db.add(
        AuditEvent(
            actor_user_id=actor_user_id,
            entity_type="auth_session",
            entity_id=auth_session.id,
            action="logout",
            before_state={"revoked_at": None},
            after_state={"revoked_at": now.isoformat()},
            event_metadata={},
            request_id=request_id,
            created_at=now,
        )
    )
    db.flush()


def get_user_profile(db: Session, user_id: uuid.UUID) -> AuthUserOut:
    """Return current user profile for /api/v1/auth/me."""
    user = db.scalar(select(User).options(joinedload(User.role)).where(User.id == user_id))
    if user is None or not user.is_active:
        raise UnauthorizedError("Usuario no encontrado o inactivo.")
    return _to_user_out(user)


def list_audit_events(
    db: Session,
    *,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    action: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[AuditEventOut]:
    """Return paginated immutable audit events ordered newest first."""
    stmt = select(AuditEvent)
    count_stmt = select(func.count(AuditEvent.id))

    if entity_type:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
        count_stmt = count_stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
        count_stmt = count_stmt.where(AuditEvent.entity_id == entity_id)
    if actor_user_id:
        stmt = stmt.where(AuditEvent.actor_user_id == actor_user_id)
        count_stmt = count_stmt.where(AuditEvent.actor_user_id == actor_user_id)
    if action:
        stmt = stmt.where(AuditEvent.action == action)
        count_stmt = count_stmt.where(AuditEvent.action == action)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = [
        AuditEventOut(
            id=row.id,
            actor_user_id=row.actor_user_id,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            action=row.action,
            before_state=row.before_state,
            after_state=row.after_state,
            metadata=row.event_metadata,
            request_id=row.request_id,
            created_at=row.created_at,
        )
        for row in rows
    ]
    total_pages = (total + page_size - 1) // page_size if total else 0
    return PaginatedResponse[AuditEventOut](
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


_CONSUME_RATE_LOCK = threading.Lock()
_CONSUME_ATTEMPTS: dict[str, deque[float]] = defaultdict(deque)


def reset_activation_rate_limiter() -> None:
    """Clear in-memory activation consume rate-limit buckets (for isolated tests)."""
    with _CONSUME_RATE_LOCK:
        _CONSUME_ATTEMPTS.clear()


def _enforce_consume_rate_limit(key: str, *, max_attempts: int, window_seconds: int) -> None:
    now_mono = time.monotonic()
    cutoff = now_mono - max(window_seconds, 1)
    with _CONSUME_RATE_LOCK:
        bucket = _CONSUME_ATTEMPTS[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= max_attempts:
            raise RateLimitError(
                "Demasiados intentos de activación. Espera unos minutos antes de reintentar."
            )
        bucket.append(now_mono)


def _hash_activation_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def request_superadmin_activation(
    db: Session,
    *,
    telegram_user_id: int,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> tuple[str, datetime, str]:
    """Issue a single-use, short-lived activation link strictly for the configured Telegram owner."""
    cfg = settings or get_settings()
    if telegram_user_id <= 0 or telegram_user_id != cfg.superadmin_owner_telegram_id:
        raise ForbiddenError(
            "Solo el propietario autorizado por Telegram puede solicitar activación de superadministrador."
        )

    owner_email = (cfg.superadmin_owner_email or "").strip().lower()
    if not owner_email or "@" not in owner_email:
        raise DomainValidationError("SUPERADMIN_OWNER_EMAIL inválido en configuración.")

    now = utcnow()
    cooldown_cutoff = now - timedelta(seconds=max(cfg.activation_request_cooldown_seconds, 0))
    latest = db.scalar(
        select(SuperAdminActivationToken)
        .where(SuperAdminActivationToken.telegram_user_id == telegram_user_id)
        .order_by(SuperAdminActivationToken.created_at.desc())
        .limit(1)
    )
    if latest is not None and latest.created_at > cooldown_cutoff:
        raise RateLimitError(
            f"Espera {cfg.activation_request_cooldown_seconds}s antes de solicitar otro enlace de activación."
        )

    hour_cutoff = now - timedelta(hours=1)
    hourly_count = int(
        db.scalar(
            select(func.count(SuperAdminActivationToken.id)).where(
                SuperAdminActivationToken.telegram_user_id == telegram_user_id,
                SuperAdminActivationToken.created_at >= hour_cutoff,
            )
        )
        or 0
    )
    if hourly_count >= max(cfg.activation_request_max_per_hour, 1):
        raise RateLimitError(
            "Límite horario de solicitudes de activación alcanzado. Intenta más tarde."
        )

    # Invalidate any previous unconsumed activation tokens for this owner
    db.execute(
        update(SuperAdminActivationToken)
        .where(
            SuperAdminActivationToken.telegram_user_id == telegram_user_id,
            SuperAdminActivationToken.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )

    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_activation_token(raw_token)
    expires_at = now + timedelta(minutes=max(cfg.activation_token_ttl_minutes, 1))

    record = SuperAdminActivationToken(
        email=owner_email,
        telegram_user_id=telegram_user_id,
        token_hash=token_hash,
        expires_at=expires_at,
        consumed_at=None,
        created_at=now,
        request_id=request_id,
    )
    db.add(record)
    db.flush()

    log_service.record_service_log(
        db,
        ServiceLogCreate(
            source="mcp",
            level="INFO",
            event_type="superadmin_activation_requested",
            message=f"Enlace de activación super_admin emitido para propietario Telegram {telegram_user_id}.",
            actor_telegram_id=telegram_user_id,
            request_id=request_id,
            details={"email": owner_email, "expires_at": expires_at.isoformat()},
        ),
    )
    db.flush()

    base_url = (cfg.public_web_base_url or "https://lacasadeljean.mena.date").strip().rstrip("/")
    activation_url = f"{base_url}/superadmin/activar?token={raw_token}"
    return activation_url, expires_at, owner_email


def consume_superadmin_activation(
    db: Session,
    *,
    token: str,
    password: str,
    ip_address: str | None = None,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> SuperAdminActivationConsumeResponse:
    """Validate single-use activation token, set owner password, and assign super_admin role."""
    cfg = settings or get_settings()
    rate_key = f"ip:{ip_address or 'unknown'}"
    _enforce_consume_rate_limit(
        rate_key,
        max_attempts=cfg.activation_consume_max_attempts_per_window,
        window_seconds=cfg.activation_consume_window_seconds,
    )

    owner_email = (cfg.superadmin_owner_email or "").strip().lower()
    try:
        clean_email, clean_password = validate_bootstrap_credentials(owner_email, password)
    except ValueError as exc:
        raise DomainValidationError(str(exc)) from exc

    token_hash = _hash_activation_token(token)
    now = utcnow()

    consumed_row = db.execute(
        update(SuperAdminActivationToken)
        .where(
            SuperAdminActivationToken.token_hash == token_hash,
            SuperAdminActivationToken.consumed_at.is_(None),
            SuperAdminActivationToken.expires_at > now,
        )
        .values(consumed_at=now)
        .returning(
            SuperAdminActivationToken.id,
            SuperAdminActivationToken.email,
            SuperAdminActivationToken.telegram_user_id,
        )
    ).first()

    if consumed_row is None:
        existing = db.scalar(
            select(SuperAdminActivationToken).where(
                SuperAdminActivationToken.token_hash == token_hash
            )
        )
        log_service.record_service_log(
            db,
            ServiceLogCreate(
                source="api",
                level="WARNING",
                event_type="superadmin_activation_rejected",
                message="Intento fallido de activación super_admin (token inválido, expirado o reutilizado).",
                request_id=request_id,
                details={
                    "reason": (
                        "already_consumed"
                        if existing is not None and existing.consumed_at is not None
                        else "expired"
                        if existing is not None and existing.expires_at <= now
                        else "not_found"
                    )
                },
            ),
        )
        db.commit()
        if existing is not None and existing.consumed_at is not None:
            raise UnauthorizedError("El enlace de activación ya fue utilizado.")
        if existing is not None and existing.expires_at <= now:
            raise UnauthorizedError("El enlace de activación ha expirado. Solicita uno nuevo por Telegram.")
        raise UnauthorizedError("Enlace de activación inválido.")

    if (
        consumed_row.telegram_user_id != cfg.superadmin_owner_telegram_id
        or consumed_row.email.strip().lower() != clean_email
    ):
        raise ForbiddenError("El token de activación no corresponde al propietario autorizado.")

    roles = ensure_default_roles(db)
    super_role = roles["super_admin"]

    # Clear telegram_user_id from any unrelated row so unique constraint stays satisfied
    other_tg_user = db.scalar(
        select(User).where(
            User.telegram_user_id == cfg.superadmin_owner_telegram_id,
            func.lower(User.email) != clean_email,
        )
    )
    if other_tg_user is not None:
        other_tg_user.telegram_user_id = None
        other_tg_user.updated_at = now
        db.flush()

    owner_user = db.scalar(select(User).where(func.lower(User.email) == clean_email))
    previous_role_name: str | None = None
    if owner_user is None:
        owner_user = User(
            role_id=super_role.id,
            email=clean_email,
            full_name="Propietario Superadministrador",
            password_hash=hash_password(clean_password),
            telegram_user_id=cfg.superadmin_owner_telegram_id,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        db.add(owner_user)
        db.flush()
    else:
        if owner_user.role_id != super_role.id:
            old_role = db.get(type(super_role), owner_user.role_id)
            previous_role_name = old_role.name if old_role else None
        owner_user.role_id = super_role.id
        owner_user.password_hash = hash_password(clean_password)
        owner_user.telegram_user_id = cfg.superadmin_owner_telegram_id
        owner_user.is_active = True
        owner_user.updated_at = now
        db.flush()

    db.add(
        AuditEvent(
            actor_user_id=owner_user.id,
            entity_type="user",
            entity_id=owner_user.id,
            action="superadmin_owner_activated",
            before_state={"role": previous_role_name} if previous_role_name else None,
            after_state={
                "email": owner_user.email,
                "role": "super_admin",
                "telegram_user_id": cfg.superadmin_owner_telegram_id,
                "is_active": True,
            },
            event_metadata={"source": "telegram_dm_activation", "activation_id": str(consumed_row.id)},
            request_id=request_id,
            created_at=now,
        )
    )
    log_service.record_service_log(
        db,
        ServiceLogCreate(
            source="api",
            level="INFO",
            event_type="superadmin_owner_activated",
            message=f"Cuenta super_admin activada para {owner_user.email}.",
            actor_telegram_id=cfg.superadmin_owner_telegram_id,
            actor_user_id=owner_user.id,
            request_id=request_id,
            details={"email": owner_user.email, "role": "super_admin"},
        ),
    )
    db.flush()

    return SuperAdminActivationConsumeResponse(
        ok=True,
        email=owner_user.email,
        role="super_admin",
    )


def _parse_allowed_telegram_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in (raw or "").split(","):
        cleaned = part.strip()
        if cleaned.isdigit() and int(cleaned) > 0:
            ids.add(int(cleaned))
    return ids


def _send_telegram_bot_message(
    *,
    bot_token: str,
    chat_id: int,
    text: str,
) -> None:
    """Deliver a direct message via Telegram Bot API without exposing token in exceptions."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "disable_web_page_preview": True,
                },
            )
    except httpx.HTTPError as exc:
        raise ServiceUnavailableError(
            "No fue posible conectar con Telegram Bot API."
        ) from exc

    if resp.status_code != 200:
        raise ServiceUnavailableError(
            f"Telegram Bot API rechazó el envío (HTTP {resp.status_code})."
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise ServiceUnavailableError("Respuesta inválida de Telegram Bot API.") from exc
    if not isinstance(payload, dict) or not payload.get("ok"):
        raise ServiceUnavailableError("Telegram Bot API no confirmó la entrega del mensaje.")


def dispatch_superadmin_activation_via_telegram(
    db: Session,
    *,
    ip_address: str | None = None,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> SuperAdminTelegramDispatchResponse:
    """Issue a one-time activation link and deliver it exclusively to the owner's Telegram ID."""
    cfg = settings or get_settings()
    _enforce_consume_rate_limit(
        f"tg-dispatch:{ip_address or 'unknown'}",
        max_attempts=5,
        window_seconds=cfg.activation_consume_window_seconds,
    )

    bot_token = (cfg.telegram_bot_token or "").strip()
    if not bot_token or bot_token.startswith(_INSECURE_SECRET_PREFIXES):
        raise ServiceUnavailableError(
            "El envío directo por Telegram no está configurado en el servidor."
        )

    owner_tg_id = cfg.superadmin_owner_telegram_id
    allowed_ids = _parse_allowed_telegram_ids(cfg.telegram_allowed_users)
    if allowed_ids and owner_tg_id not in allowed_ids:
        raise ForbiddenError(
            "El Telegram ID del propietario no está habilitado en TELEGRAM_ALLOWED_USERS."
        )

    activation_url, _expires_at, owner_email = request_superadmin_activation(
        db,
        telegram_user_id=owner_tg_id,
        request_id=request_id,
        settings=cfg,
    )

    message_text = (
        "🔐 Activación de Superadministrador — La Casa del Jean\n\n"
        f"Cuenta: {owner_email}\n"
        f"Enlace de un solo uso (expira en {cfg.activation_token_ttl_minutes} min):\n"
        f"{activation_url}\n\n"
        "Abre este enlace en tu navegador para definir tu contraseña e iniciar sesión en /superadmin/login."
    )

    try:
        _send_telegram_bot_message(
            bot_token=bot_token,
            chat_id=owner_tg_id,
            text=message_text,
        )
    except ServiceUnavailableError:
        db.rollback()
        log_service.record_service_log(
            db,
            ServiceLogCreate(
                source="api",
                level="ERROR",
                event_type="superadmin_activation_delivery_failed",
                message="Fallo al entregar enlace de activación super_admin vía Telegram Bot API.",
                actor_telegram_id=owner_tg_id,
                request_id=request_id,
                details={"email": owner_email},
            ),
        )
        db.commit()
        raise

    db.commit()
    return SuperAdminTelegramDispatchResponse(
        ok=True,
        message=(
            "Se envió un enlace de activación de un solo uso al Telegram del propietario "
            f"autorizado (válido por {cfg.activation_token_ttl_minutes} minutos)."
        ),
    )

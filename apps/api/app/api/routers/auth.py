"""Authentication routes: login, logout, and current user profile."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    AuthenticatedActor,
    get_app_settings,
    get_current_active_user,
    get_db,
    get_request_id,
)
from app.core.config import Settings
from app.schemas.auth import (
    AuthUserOut,
    LoginRequest,
    LoginResponse,
    SuperAdminActivationConsumeRequest,
    SuperAdminActivationConsumeResponse,
    SuperAdminTelegramDispatchResponse,
)
from app.services import auth as auth_service
from app.services.errors import UnauthorizedError

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


def _is_secure_cookie(request: Request, settings: Settings) -> bool:
    if settings.cookie_secure is not None:
        return settings.cookie_secure
    forwarded_proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    return (
        request.url.scheme == "https"
        or forwarded_proto == "https"
        or settings.app_env.strip().lower() == "production"
    )


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    request_id: str | None = Depends(get_request_id),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Authenticate with email/password and issue an expiring revocable session (JWT + HttpOnly cookie + CSRF)."""
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("User-Agent")
    result = auth_service.authenticate_user(
        db,
        email=payload.email,
        password=payload.password,
        ip_address=ip_address,
        user_agent=user_agent,
        request_id=request_id,
        settings=settings,
    )
    db.commit()

    max_age = max(int(settings.access_token_ttl_minutes * 60), 60)
    secure_cookie = _is_secure_cookie(request, settings)
    response.set_cookie(
        key=settings.session_cookie_name,
        value=result.access_token,
        max_age=max_age,
        httponly=True,
        secure=secure_cookie,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=secrets.token_urlsafe(32),
        max_age=max_age,
        httponly=False,
        secure=secure_cookie,
        samesite="lax",
        path="/",
    )
    return result


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    actor: AuthenticatedActor = Depends(get_current_active_user),
    request_id: str | None = Depends(get_request_id),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> Response:
    """Revoke the current authentication session and clear session/CSRF cookies."""
    if actor.session_id is None or actor.user_id is None:
        raise UnauthorizedError("Sesión inválida.")
    auth_service.logout_session(
        db,
        session_id=actor.session_id,
        actor_user_id=actor.user_id,
        request_id=request_id,
    )
    db.commit()
    resp = Response(status_code=status.HTTP_204_NO_CONTENT)
    secure_cookie = _is_secure_cookie(request, settings)
    resp.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=secure_cookie,
        samesite="lax",
    )
    resp.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        secure=secure_cookie,
        samesite="lax",
    )
    return resp


@router.get("/me", response_model=AuthUserOut)
def me(
    actor: AuthenticatedActor = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> AuthUserOut:
    """Return the authenticated user's profile and role."""
    if actor.user_id is None:
        raise UnauthorizedError("Usuario no autenticado.")
    return auth_service.get_user_profile(db, actor.user_id)


@router.post("/superadmin/request-telegram-link", response_model=SuperAdminTelegramDispatchResponse)
def request_superadmin_telegram_link(
    request: Request,
    request_id: str | None = Depends(get_request_id),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> SuperAdminTelegramDispatchResponse:
    """Issue a one-time activation link and deliver it strictly to the configured owner Telegram ID."""
    forwarded_for = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    ip_address = forwarded_for or (request.client.host if request.client else None)
    return auth_service.dispatch_superadmin_activation_via_telegram(
        db,
        ip_address=ip_address,
        request_id=request_id,
        settings=settings,
    )


@router.post("/superadmin/activate", response_model=SuperAdminActivationConsumeResponse)
def activate_superadmin_owner(
    payload: SuperAdminActivationConsumeRequest,
    request: Request,
    request_id: str | None = Depends(get_request_id),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> SuperAdminActivationConsumeResponse:
    """Activate the super_admin owner account using a Telegram-DM-issued one-time token."""
    forwarded_for = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    ip_address = forwarded_for or (request.client.host if request.client else None)
    result = auth_service.consume_superadmin_activation(
        db,
        token=payload.token,
        password=payload.password,
        ip_address=ip_address,
        request_id=request_id,
        settings=settings,
    )
    db.commit()
    return result

"""Superadmin-only routes for Hermes/MCP observability and platform overview."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies import (
    AuthenticatedActor,
    get_app_settings,
    get_db,
    require_super_admin_access,
)
from app.core.config import Settings
from app.schemas.auth import AuditEventOut
from app.schemas.common import PaginatedResponse
from app.schemas.logs import LogLevel, LogSource, ServiceLogPage, SuperAdminOverviewOut
from app.services import logs as log_service

router = APIRouter(prefix="/api/v1/superadmin", tags=["SuperAdmin"])


@router.get("/overview", response_model=SuperAdminOverviewOut)
def get_overview(
    _actor: AuthenticatedActor = Depends(require_super_admin_access),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> SuperAdminOverviewOut:
    """Return catalog & observability summary strictly for super_admin."""
    return log_service.get_superadmin_overview(db, settings=settings)


@router.get("/logs", response_model=ServiceLogPage)
def list_service_logs(
    source: LogSource | None = Query(default=None),
    level: LogLevel | None = Query(default=None),
    event_type: str | None = Query(default=None, max_length=64),
    request_id: str | None = Query(default=None, max_length=128),
    search: str | None = Query(default=None, max_length=120),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    _actor: AuthenticatedActor = Depends(require_super_admin_access),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> ServiceLogPage:
    """Return paginated, filtered, and redacted Hermes/MCP/API service logs (super_admin only)."""
    return log_service.list_service_logs(
        db,
        source=source,
        level=level,
        event_type=event_type,
        request_id=request_id,
        search=search,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
        settings=settings,
    )


@router.get("/audit-events", response_model=PaginatedResponse[AuditEventOut])
def list_superadmin_audit_events(
    entity_type: str | None = Query(default=None, max_length=64),
    entity_id: uuid.UUID | None = Query(default=None),
    actor_user_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _actor: AuthenticatedActor = Depends(require_super_admin_access),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AuditEventOut]:
    """Return paginated redacted audit events (super_admin only)."""
    return log_service.list_redacted_audit_events(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_user_id=actor_user_id,
        action=action,
        page=page,
        page_size=page_size,
    )

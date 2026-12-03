"""Service layer for redacted Hermes/MCP service logs and superadmin overview."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.redaction import redact_data, redact_text
from app.db.base import utcnow
from app.models.audit import AuditEvent, ServiceLog
from app.models.catalog import Product
from app.models.enums import PublicationStatus
from app.schemas.auth import AuditEventOut
from app.schemas.common import PaginatedResponse
from app.schemas.logs import (
    ServiceLogCreate,
    ServiceLogOut,
    ServiceLogPage,
    ServiceLogRetentionInfo,
    SuperAdminOverviewOut,
)


def _retention_info(settings: Settings | None = None) -> ServiceLogRetentionInfo:
    cfg = settings or get_settings()
    return ServiceLogRetentionInfo(
        retention_days=cfg.service_log_retention_days,
        storage_backend="postgresql",
        historical_scope_note=(
            "Persistencia estructurada en PostgreSQL (service_logs y audit_events) desde el "
            "despliegue de esta funcionalidad. Los logs previos de stdout de contenedores no se "
            "retro-importan porque el socket de Docker no se monta por seguridad."
        ),
    )


def record_service_log(
    db: Session,
    payload: ServiceLogCreate,
) -> ServiceLog:
    """Persist a service log entry after redacting sensitive values."""
    clean_message = redact_text(payload.message)[:2000]
    clean_details = redact_data(payload.details)
    if not isinstance(clean_details, dict):
        clean_details = {}

    entry = ServiceLog(
        source=payload.source,
        level=payload.level,
        event_type=payload.event_type.strip()[:64],
        message=clean_message,
        actor_telegram_id=payload.actor_telegram_id,
        actor_user_id=payload.actor_user_id,
        request_id=payload.request_id.strip()[:128] if payload.request_id else None,
        details=clean_details,
        created_at=utcnow(),
    )
    db.add(entry)
    db.flush()
    return entry


def list_service_logs(
    db: Session,
    *,
    source: str | None = None,
    level: str | None = None,
    event_type: str | None = None,
    request_id: str | None = None,
    search: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 30,
    settings: Settings | None = None,
) -> ServiceLogPage:
    """Return paginated, filtered, and defense-in-depth redacted service logs."""
    stmt = select(ServiceLog)
    count_stmt = select(func.count(ServiceLog.id))

    if source:
        stmt = stmt.where(ServiceLog.source == source)
        count_stmt = count_stmt.where(ServiceLog.source == source)
    if level:
        stmt = stmt.where(ServiceLog.level == level.upper())
        count_stmt = count_stmt.where(ServiceLog.level == level.upper())
    if event_type:
        stmt = stmt.where(ServiceLog.event_type == event_type)
        count_stmt = count_stmt.where(ServiceLog.event_type == event_type)
    if request_id:
        stmt = stmt.where(ServiceLog.request_id == request_id)
        count_stmt = count_stmt.where(ServiceLog.request_id == request_id)
    if date_from:
        stmt = stmt.where(ServiceLog.created_at >= date_from)
        count_stmt = count_stmt.where(ServiceLog.created_at >= date_from)
    if date_to:
        stmt = stmt.where(ServiceLog.created_at <= date_to)
        count_stmt = count_stmt.where(ServiceLog.created_at <= date_to)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        cond = or_(
            ServiceLog.message.ilike(pattern),
            ServiceLog.event_type.ilike(pattern),
            ServiceLog.request_id.ilike(pattern),
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(ServiceLog.created_at.desc(), ServiceLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items: list[ServiceLogOut] = []
    for row in rows:
        sanitized_details = redact_data(row.details)
        items.append(
            ServiceLogOut(
                id=row.id,
                source=row.source,
                level=row.level,
                event_type=row.event_type,
                message=redact_text(row.message),
                actor_telegram_id=row.actor_telegram_id,
                actor_user_id=row.actor_user_id,
                request_id=row.request_id,
                details=sanitized_details if isinstance(sanitized_details, dict) else {},
                created_at=row.created_at,
            )
        )

    total_pages = (total + page_size - 1) // page_size if total else 0
    return ServiceLogPage(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        retention=_retention_info(settings),
    )


def list_redacted_audit_events(
    db: Session,
    *,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    action: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[AuditEventOut]:
    """Return paginated audit events with sensitive fields redacted."""
    from app.services import auth as auth_service

    result = auth_service.list_audit_events(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_user_id=actor_user_id,
        action=action,
        page=page,
        page_size=page_size,
    )
    redacted_items: list[AuditEventOut] = []
    for item in result.items:
        redacted_before = redact_data(item.before_state) if item.before_state is not None else None
        redacted_after = redact_data(item.after_state) if item.after_state is not None else None
        redacted_meta: Any = redact_data(item.metadata)
        redacted_items.append(
            AuditEventOut(
                id=item.id,
                actor_user_id=item.actor_user_id,
                entity_type=item.entity_type,
                entity_id=item.entity_id,
                action=item.action,
                before_state=redacted_before if isinstance(redacted_before, dict) else None,
                after_state=redacted_after if isinstance(redacted_after, dict) else None,
                metadata=redacted_meta if isinstance(redacted_meta, dict) else {},
                request_id=item.request_id,
                created_at=item.created_at,
            )
        )
    return PaginatedResponse[AuditEventOut](
        items=redacted_items,
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


def get_superadmin_overview(
    db: Session,
    *,
    settings: Settings | None = None,
) -> SuperAdminOverviewOut:
    """Return aggregate catalog, audit, and Hermes/MCP log counts for super_admin."""
    since_24h = utcnow() - timedelta(hours=24)

    total_products = int(db.scalar(select(func.count(Product.id))) or 0)
    published_products = int(
        db.scalar(
            select(func.count(Product.id)).where(
                Product.publication_status == PublicationStatus.PUBLISHED.value
            )
        )
        or 0
    )
    draft_products = int(
        db.scalar(
            select(func.count(Product.id)).where(
                Product.publication_status == PublicationStatus.DRAFT.value
            )
        )
        or 0
    )
    archived_products = int(
        db.scalar(
            select(func.count(Product.id)).where(
                Product.publication_status == PublicationStatus.ARCHIVED.value
            )
        )
        or 0
    )

    service_logs_total = int(db.scalar(select(func.count(ServiceLog.id))) or 0)
    hermes_logs_total = int(
        db.scalar(select(func.count(ServiceLog.id)).where(ServiceLog.source == "hermes")) or 0
    )
    mcp_logs_total = int(
        db.scalar(select(func.count(ServiceLog.id)).where(ServiceLog.source == "mcp")) or 0
    )
    error_logs_24h = int(
        db.scalar(
            select(func.count(ServiceLog.id)).where(
                ServiceLog.level == "ERROR",
                ServiceLog.created_at >= since_24h,
            )
        )
        or 0
    )
    audit_events_total = int(db.scalar(select(func.count(AuditEvent.id))) or 0)

    return SuperAdminOverviewOut(
        total_products=total_products,
        published_products=published_products,
        draft_products=draft_products,
        archived_products=archived_products,
        service_logs_total=service_logs_total,
        hermes_logs_total=hermes_logs_total,
        mcp_logs_total=mcp_logs_total,
        error_logs_24h=error_logs_24h,
        audit_events_total=audit_events_total,
        retention=_retention_info(settings),
    )

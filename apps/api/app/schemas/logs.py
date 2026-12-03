"""Pydantic schemas for Hermes/MCP service logs and superadmin observability."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

LogSource = Literal["hermes", "mcp", "api"]
LogLevel = Literal["INFO", "WARNING", "ERROR"]


class ServiceLogCreate(BaseModel):
    """Payload accepted by internal log ingestion endpoint."""

    source: LogSource
    level: LogLevel = "INFO"
    event_type: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=2000)
    actor_telegram_id: int | None = Field(default=None, gt=0)
    actor_user_id: uuid.UUID | None = None
    request_id: str | None = Field(default=None, max_length=128)
    details: dict[str, Any] = Field(default_factory=dict)


class ServiceLogOut(BaseModel):
    """Redacted service log entry returned to super_admin users."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source: str
    level: str
    event_type: str
    message: str
    actor_telegram_id: int | None
    actor_user_id: uuid.UUID | None
    request_id: str | None
    details: dict[str, Any]
    created_at: datetime


class ServiceLogRetentionInfo(BaseModel):
    """Explicit historical scope and retention metadata for log views."""

    retention_days: int
    storage_backend: str = "postgresql"
    historical_scope_note: str


class ServiceLogPage(BaseModel):
    """Paginated service logs response with retention metadata."""

    items: list[ServiceLogOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    retention: ServiceLogRetentionInfo


class SuperAdminOverviewOut(BaseModel):
    """Summary metrics for the Super Admin control panel."""

    total_products: int
    published_products: int
    draft_products: int
    archived_products: int
    service_logs_total: int
    hermes_logs_total: int
    mcp_logs_total: int
    error_logs_24h: int
    audit_events_total: int
    retention: ServiceLogRetentionInfo

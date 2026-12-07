"""Export all ORM models so Alembic and SQLAlchemy metadata discover them."""

from app.models.audit import AuditEvent, ServiceLog
from app.models.auth import AuthSession, Role, SuperAdminActivationToken, User
from app.models.catalog import Category, Image, Price, Product, Variant
from app.models.enums import PublicationStatus, StockDirection, StockMovementType
from app.models.inventory import StockBalance, StockMovement

__all__ = [
    "AuditEvent",
    "AuthSession",
    "Category",
    "Image",
    "Price",
    "Product",
    "PublicationStatus",
    "Role",
    "ServiceLog",
    "StockBalance",
    "StockDirection",
    "StockMovement",
    "StockMovementType",
    "SuperAdminActivationToken",
    "User",
    "Variant",
]

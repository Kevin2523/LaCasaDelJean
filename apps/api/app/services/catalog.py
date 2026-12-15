"""Reusable Catalog domain service for HTTP API and future MCP tools."""

from __future__ import annotations

import hashlib
import io
import math
import re
import unicodedata
import uuid
from decimal import Decimal
from pathlib import Path

from PIL import Image as PilImage, UnidentifiedImageError

from sqlalchemy import asc, desc, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.db.base import utcnow
from app.models.audit import AuditEvent
from app.models.catalog import Category, Image, Price, Product, Variant
from app.models.enums import PublicationStatus
from app.models.inventory import StockBalance
from app.schemas.catalog import (
    CategoryCreate,
    CategorySummary,
    CategoryUpdate,
    CompleteProductCreate,
    ImageCreate,
    ImageOut,
    ImageUpdate,
    PriceCreate,
    PriceOut,
    ProductCreate,
    ProductDetail,
    ProductListItem,
    ProductSortBy,
    ProductUpdate,
    VariantCreate,
    VariantOut,
    VariantStockSummary,
    VariantUpdate,
)
from app.schemas.common import PaginatedResponse
from app.services.errors import ConflictError, DomainValidationError, ResourceNotFoundError


def _total_pages(total: int, page_size: int) -> int:
    return math.ceil(total / page_size) if total > 0 else 0


def _record_audit(
    session: Session,
    *,
    actor_user_id: uuid.UUID | None,
    entity_type: str,
    entity_id: uuid.UUID,
    action: str,
    before_state: dict | None = None,
    after_state: dict | None = None,
    metadata: dict | None = None,
    request_id: str | None = None,
) -> None:
    session.add(
        AuditEvent(
            actor_user_id=actor_user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            before_state=before_state,
            after_state=after_state,
            event_metadata=metadata or {},
            request_id=request_id,
        )
    )


def _flush_or_conflict(session: Session, message: str) -> None:
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(message) from exc


def _to_stock_summary(balance: StockBalance | None) -> VariantStockSummary | None:
    if balance is None:
        return None
    available = max(balance.quantity - balance.reserved_quantity, 0)
    return VariantStockSummary(
        quantity=balance.quantity,
        reserved_quantity=balance.reserved_quantity,
        available_quantity=available,
        in_stock=available > 0,
        version=balance.version,
        updated_at=balance.updated_at,
    )


def _select_current_product_price(prices: list[Price]) -> PriceOut | None:
    for p in prices:
        if p.variant_id is None and p.is_current:
            return PriceOut.model_validate(p)
    return None


def _select_current_variant_price(prices: list[Price], variant_id: uuid.UUID) -> PriceOut | None:
    for p in prices:
        if p.variant_id == variant_id and p.is_current:
            return PriceOut.model_validate(p)
    return None


def _build_product_detail(
    session: Session,
    product: Product,
    *,
    only_published_variants: bool,
) -> ProductDetail:
    variants = [
        v
        for v in product.variants
        if not only_published_variants or v.publication_status == PublicationStatus.PUBLISHED.value
    ]
    variants.sort(key=lambda v: (v.size, v.color, v.sku))

    variant_ids = [v.id for v in variants]
    balances_by_variant: dict[uuid.UUID, StockBalance] = {}
    if variant_ids:
        rows = session.scalars(
            select(StockBalance).where(StockBalance.variant_id.in_(variant_ids))
        ).all()
        balances_by_variant = {b.variant_id: b for b in rows}

    product_price = _select_current_product_price(product.prices)
    variant_outs: list[VariantOut] = []
    for v in variants:
        v_price = _select_current_variant_price(product.prices, v.id) or product_price
        variant_outs.append(
            VariantOut(
                id=v.id,
                product_id=v.product_id,
                sku=v.sku,
                size=v.size,
                color=v.color,
                color_hex=v.color_hex,
                barcode=v.barcode,
                publication_status=PublicationStatus(v.publication_status),
                current_price=v_price,
                stock=_to_stock_summary(balances_by_variant.get(v.id)),
                created_at=v.created_at,
                updated_at=v.updated_at,
            )
        )

    images = sorted(product.images, key=lambda img: (not img.is_primary, img.display_order, img.created_at))

    return ProductDetail(
        id=product.id,
        category_id=product.category_id,
        category=CategorySummary.model_validate(product.category),
        sku=product.sku,
        name=product.name,
        slug=product.slug,
        description=product.description,
        publication_status=PublicationStatus(product.publication_status),
        published_at=product.published_at,
        current_price=product_price,
        variants=variant_outs,
        images=[ImageOut.model_validate(img) for img in images],
        created_at=product.created_at,
        updated_at=product.updated_at,
    )


# ---------------------------------------------------------------------------
# Public Catalog Queries (strictly published & active)
# ---------------------------------------------------------------------------


def list_public_categories(
    session: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    parent_id: uuid.UUID | None = None,
    search: str | None = None,
) -> PaginatedResponse[CategorySummary]:
    stmt = select(Category).where(Category.is_active.is_(True))
    if parent_id is not None:
        stmt = stmt.where(Category.parent_id == parent_id)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(or_(Category.name.ilike(pattern), Category.slug.ilike(pattern)))

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(asc(Category.display_order), asc(Category.name))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse(
        items=[CategorySummary.model_validate(c) for c in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_total_pages(total, page_size),
    )


def get_public_category(
    session: Session,
    *,
    category_id: uuid.UUID | None = None,
    slug: str | None = None,
) -> CategorySummary:
    stmt = select(Category).where(Category.is_active.is_(True))
    if category_id is not None:
        stmt = stmt.where(Category.id == category_id)
    elif slug is not None:
        stmt = stmt.where(Category.slug == slug)
    else:
        raise DomainValidationError("Either category_id or slug must be provided.")

    category = session.scalar(stmt)
    if category is None:
        raise ResourceNotFoundError("Category not found.")
    return CategorySummary.model_validate(category)


def list_public_products(
    session: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    category_id: uuid.UUID | None = None,
    category_slug: str | None = None,
    search: str | None = None,
    size: str | None = None,
    color: str | None = None,
    in_stock: bool | None = None,
    min_price_pab: Decimal | None = None,
    max_price_pab: Decimal | None = None,
    sort_by: ProductSortBy = "newest",
) -> PaginatedResponse[ProductListItem]:
    if min_price_pab is not None and max_price_pab is not None and min_price_pab > max_price_pab:
        raise DomainValidationError("min_price_pab cannot be greater than max_price_pab.")

    published = PublicationStatus.PUBLISHED.value
    stmt = (
        select(Product)
        .join(Category, Product.category_id == Category.id)
        .where(
            Product.publication_status == published,
            Category.is_active.is_(True),
        )
    )

    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if category_slug:
        stmt = stmt.where(Category.slug == category_slug.strip())
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(pattern),
                Product.sku.ilike(pattern),
                Product.slug.ilike(pattern),
                Product.description.ilike(pattern),
            )
        )

    if size or color or in_stock is not None:
        v_conds = [
            Variant.product_id == Product.id,
            Variant.publication_status == published,
        ]
        if size and size.strip():
            v_conds.append(func.lower(Variant.size) == size.strip().lower())
        if color and color.strip():
            v_conds.append(Variant.color.ilike(f"%{color.strip()}%"))

        if in_stock is True:
            v_subq = (
                select(Variant.id)
                .join(StockBalance, StockBalance.variant_id == Variant.id)
                .where(*v_conds, (StockBalance.quantity - StockBalance.reserved_quantity) > 0)
            )
            stmt = stmt.where(exists(v_subq))
        elif in_stock is False:
            v_in_stock = (
                select(Variant.id)
                .join(StockBalance, StockBalance.variant_id == Variant.id)
                .where(
                    Variant.product_id == Product.id,
                    Variant.publication_status == published,
                    (StockBalance.quantity - StockBalance.reserved_quantity) > 0,
                )
            )
            stmt = stmt.where(~exists(v_in_stock))
            if size or color:
                stmt = stmt.where(exists(select(Variant.id).where(*v_conds)))
        else:
            stmt = stmt.where(exists(select(Variant.id).where(*v_conds)))

    current_price_subq = (
        select(Price.amount_pab)
        .where(
            Price.product_id == Product.id,
            Price.variant_id.is_(None),
            Price.is_current.is_(True),
        )
        .correlate(Product)
        .scalar_subquery()
    )

    if min_price_pab is not None:
        stmt = stmt.where(current_price_subq >= min_price_pab)
    if max_price_pab is not None:
        stmt = stmt.where(current_price_subq <= max_price_pab)

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0

    if sort_by == "name_asc":
        order_clauses = [asc(Product.name), desc(Product.created_at)]
    elif sort_by == "name_desc":
        order_clauses = [desc(Product.name), desc(Product.created_at)]
    elif sort_by == "price_asc":
        order_clauses = [asc(current_price_subq).nulls_last(), desc(Product.created_at)]
    elif sort_by == "price_desc":
        order_clauses = [desc(current_price_subq).nulls_last(), desc(Product.created_at)]
    else:
        order_clauses = [desc(Product.published_at).nulls_last(), desc(Product.created_at)]

    products = session.scalars(
        stmt.options(
            selectinload(Product.category),
            selectinload(Product.variants),
            selectinload(Product.prices),
            selectinload(Product.images),
        )
        .order_by(*order_clauses)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    all_pub_variant_ids = [
        v.id
        for p in products
        for v in p.variants
        if v.publication_status == published
    ]
    balances_by_variant: dict[uuid.UUID, StockBalance] = {}
    if all_pub_variant_ids:
        b_rows = session.scalars(
            select(StockBalance).where(StockBalance.variant_id.in_(all_pub_variant_ids))
        ).all()
        balances_by_variant = {b.variant_id: b for b in b_rows}

    items: list[ProductListItem] = []
    for p in products:
        pub_variants = [v for v in p.variants if v.publication_status == published]
        available_total = sum(
            max(balances_by_variant[v.id].quantity - balances_by_variant[v.id].reserved_quantity, 0)
            for v in pub_variants
            if v.id in balances_by_variant
        )
        sorted_images = sorted(p.images, key=lambda img: (not img.is_primary, img.display_order, img.created_at))
        primary_img = ImageOut.model_validate(sorted_images[0]) if sorted_images else None

        items.append(
            ProductListItem(
                id=p.id,
                category_id=p.category_id,
                category_name=p.category.name,
                category_slug=p.category.slug,
                sku=p.sku,
                name=p.name,
                slug=p.slug,
                description=p.description,
                publication_status=PublicationStatus(p.publication_status),
                published_at=p.published_at,
                current_price=_select_current_product_price(p.prices),
                primary_image=primary_img,
                available_stock=available_total,
                in_stock=available_total > 0,
                published_variant_count=len(pub_variants),
                created_at=p.created_at,
                updated_at=p.updated_at,
            )
        )

    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_total_pages(total, page_size),
    )


def get_public_product(
    session: Session,
    *,
    product_id: uuid.UUID | None = None,
    slug: str | None = None,
) -> ProductDetail:
    stmt = (
        select(Product)
        .join(Category, Product.category_id == Category.id)
        .options(
            selectinload(Product.category),
            selectinload(Product.variants),
            selectinload(Product.prices),
            selectinload(Product.images),
        )
        .where(
            Product.publication_status == PublicationStatus.PUBLISHED.value,
            Category.is_active.is_(True),
        )
    )
    if product_id is not None:
        stmt = stmt.where(Product.id == product_id)
    elif slug is not None:
        stmt = stmt.where(Product.slug == slug)
    else:
        raise DomainValidationError("Either product_id or slug must be provided.")

    product = session.scalar(stmt)
    if product is None:
        raise ResourceNotFoundError("Published product not found.")
    return _build_product_detail(session, product, only_published_variants=True)


# ---------------------------------------------------------------------------
# Admin / Internal Catalog Operations (reusable by future MCP)
# ---------------------------------------------------------------------------


def create_category(
    session: Session,
    payload: CategoryCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> CategorySummary:
    if payload.parent_id is not None:
        parent = session.get(Category, payload.parent_id)
        if parent is None:
            raise ResourceNotFoundError(f"Parent category {payload.parent_id} not found.")

    category = Category(
        name=payload.name,
        slug=payload.slug,
        description=payload.description,
        parent_id=payload.parent_id,
        display_order=payload.display_order,
        is_active=payload.is_active,
    )
    session.add(category)
    _flush_or_conflict(session, f"Category with slug '{payload.slug}' already exists.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="category",
        entity_id=category.id,
        action="created",
        after_state={"name": category.name, "slug": category.slug, "is_active": category.is_active},
        request_id=request_id,
    )
    session.flush()
    return CategorySummary.model_validate(category)


def update_category(
    session: Session,
    category_id: uuid.UUID,
    payload: CategoryUpdate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> CategorySummary:
    category = session.get(Category, category_id)
    if category is None:
        raise ResourceNotFoundError(f"Category {category_id} not found.")

    before = {"name": category.name, "slug": category.slug, "is_active": category.is_active}
    updates = payload.model_dump(exclude_unset=True)
    if "parent_id" in updates and updates["parent_id"] is not None:
        if updates["parent_id"] == category_id:
            raise DomainValidationError("Category cannot be its own parent.")
        if session.get(Category, updates["parent_id"]) is None:
            raise ResourceNotFoundError(f"Parent category {updates['parent_id']} not found.")

    for field, value in updates.items():
        setattr(category, field, value)
    category.updated_at = utcnow()
    _flush_or_conflict(session, "Category update conflicts with an existing slug.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="category",
        entity_id=category.id,
        action="updated",
        before_state=before,
        after_state={"name": category.name, "slug": category.slug, "is_active": category.is_active},
        request_id=request_id,
    )
    session.flush()
    return CategorySummary.model_validate(category)


def create_product(
    session: Session,
    payload: ProductCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ProductDetail:
    category = session.get(Category, payload.category_id)
    if category is None:
        raise ResourceNotFoundError(f"Category {payload.category_id} not found.")

    now = utcnow()
    product = Product(
        category_id=payload.category_id,
        sku=payload.sku,
        name=payload.name,
        slug=payload.slug,
        description=payload.description,
        publication_status=payload.publication_status.value,
        published_at=now if payload.publication_status == PublicationStatus.PUBLISHED else None,
    )
    session.add(product)
    _flush_or_conflict(session, "Product with the same sku or slug already exists.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="product",
        entity_id=product.id,
        action="created",
        after_state={
            "sku": product.sku,
            "slug": product.slug,
            "publication_status": product.publication_status,
        },
        request_id=request_id,
    )
    session.flush()
    return get_product_admin(session, product.id)


def get_product_admin(session: Session, product_id: uuid.UUID) -> ProductDetail:
    product = session.scalar(
        select(Product)
        .options(
            selectinload(Product.category),
            selectinload(Product.variants),
            selectinload(Product.prices),
            selectinload(Product.images),
        )
        .where(Product.id == product_id)
    )
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")
    return _build_product_detail(session, product, only_published_variants=False)


def update_product(
    session: Session,
    product_id: uuid.UUID,
    payload: ProductUpdate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ProductDetail:
    product = session.get(Product, product_id)
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")

    before = {
        "sku": product.sku,
        "slug": product.slug,
        "publication_status": product.publication_status,
    }
    updates = payload.model_dump(exclude_unset=True)
    if "category_id" in updates:
        if session.get(Category, updates["category_id"]) is None:
            raise ResourceNotFoundError(f"Category {updates['category_id']} not found.")

    new_status: PublicationStatus | None = updates.pop("publication_status", None)
    for field, value in updates.items():
        setattr(product, field, value)

    action = "updated"
    published_draft_variants: list[Variant] = []
    if new_status is not None and new_status.value != product.publication_status:
        product.publication_status = new_status.value
        if new_status == PublicationStatus.PUBLISHED:
            now = utcnow()
            product.published_at = product.published_at or now
            action = "published"
            for variant in product.variants:
                if variant.publication_status == PublicationStatus.DRAFT.value:
                    variant.publication_status = PublicationStatus.PUBLISHED.value
                    variant.updated_at = now
                    published_draft_variants.append(variant)
        elif new_status == PublicationStatus.ARCHIVED:
            action = "archived"

    product.updated_at = utcnow()
    _flush_or_conflict(session, "Product update conflicts with an existing sku or slug.")

    for variant in published_draft_variants:
        _record_audit(
            session,
            actor_user_id=actor_user_id,
            entity_type="variant",
            entity_id=variant.id,
            action="published",
            before_state={"publication_status": PublicationStatus.DRAFT.value},
            after_state={"publication_status": PublicationStatus.PUBLISHED.value},
            request_id=request_id,
        )

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="product",
        entity_id=product.id,
        action=action,
        before_state=before,
        after_state={
            "sku": product.sku,
            "slug": product.slug,
            "publication_status": product.publication_status,
        },
        request_id=request_id,
    )
    session.flush()
    return get_product_admin(session, product.id)


def archive_product(
    session: Session,
    product_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ProductDetail:
    """Soft-delete (archive) a product and its variants while preserving stock and audit history."""
    product = session.scalar(
        select(Product)
        .options(selectinload(Product.variants))
        .where(Product.id == product_id)
    )
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")

    before = {
        "sku": product.sku,
        "slug": product.slug,
        "publication_status": product.publication_status,
    }
    now = utcnow()
    product.publication_status = PublicationStatus.ARCHIVED.value
    product.updated_at = now

    archived_variants: list[tuple[uuid.UUID, str]] = []
    for variant in product.variants:
        if variant.publication_status != PublicationStatus.ARCHIVED.value:
            prev_status = variant.publication_status
            variant.publication_status = PublicationStatus.ARCHIVED.value
            variant.updated_at = now
            archived_variants.append((variant.id, prev_status))

    session.flush()

    for variant_id, prev_status in archived_variants:
        _record_audit(
            session,
            actor_user_id=actor_user_id,
            entity_type="variant",
            entity_id=variant_id,
            action="archived",
            before_state={"publication_status": prev_status},
            after_state={"publication_status": PublicationStatus.ARCHIVED.value},
            metadata={"soft_delete": True, "product_id": str(product.id)},
            request_id=request_id,
        )

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="product",
        entity_id=product.id,
        action="archived",
        before_state=before,
        after_state={
            "sku": product.sku,
            "slug": product.slug,
            "publication_status": product.publication_status,
        },
        metadata={"soft_delete": True},
        request_id=request_id,
    )
    session.flush()
    return get_product_admin(session, product.id)


CANONICAL_CATEGORIES: tuple[tuple[str, str, str, int], ...] = (
    ("Zapatillas", "zapatillas", "Zapatillas y calzado urbano.", 1),
    ("Carteras", "carteras", "Carteras, bolsos y accesorios de mano.", 2),
    ("Reloj", "reloj", "Relojes de pulsera y accesorios.", 3),
    ("Pantalones", "pantalones", "Jeans y pantalones para toda ocasión.", 4),
    ("Suéter", "sueter", "Suéteres, abrigos y prendas superiores.", 5),
    ("Chancletas", "chancletas", "Chancletas y sandalias cómodas.", 6),
    ("Perfumes", "perfumes", "Perfumes y fragancias.", 7),
    ("Gorras", "gorras", "Gorras y accesorios de cabeza.", 8),
    ("Medias", "medias", "Medias y calcetines.", 9),
)

_CANONICAL_CATEGORY_BY_SLUG: dict[str, tuple[str, str, str, int]] = {
    slug: entry for entry in CANONICAL_CATEGORIES for _, slug, _, _ in (entry,)
}

_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "zapatillas",
        (
            "zapatilla",
            "zapatillas",
            "tenis",
            "sneaker",
            "sneakers",
            "calzado",
            "new balance",
            "nike",
            "adidas",
            "puma",
            "converse",
            "vans",
            "jordan",
            "reebok",
            "asics",
        ),
    ),
    (
        "carteras",
        ("cartera", "carteras", "bolso", "bolsos", "billetera", "mochila", "bandolera"),
    ),
    (
        "reloj",
        ("reloj", "relojes", "watch", "smartwatch", "cronografo"),
    ),
    (
        "sueter",
        ("sueter", "sueteres", "sweater", "hoodie", "sudadera", "buso", "buzo", "abrigo", "pullover"),
    ),
    (
        "chancletas",
        ("chancleta", "chancletas", "sandalia", "sandalias", "chancla", "chanclas", "slide", "slides", "crocs"),
    ),
    (
        "perfumes",
        ("perfume", "perfumes", "fragancia", "colonia", "eau de parfum", "eau de toilette", "locion"),
    ),
    (
        "gorras",
        ("gorra", "gorras", "cap", "visera", "sombrero", "beanie"),
    ),
    (
        "medias",
        ("media", "medias", "calcetin", "calcetines", "socks", "tobillera"),
    ),
    (
        "pantalones",
        ("pantalon", "pantalones", "jean", "jeans", "denim", "jogger", "cargo", "chino"),
    ),
)


def _normalize_category_text(value: str | None) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped.strip().lower())


def infer_canonical_category_slug(
    *,
    category_slug: str | None = None,
    category_name: str | None = None,
    product_name: str | None = None,
    product_description: str | None = None,
) -> str | None:
    """Infer one of the 9 canonical category slugs from explicit hints or product text."""
    for candidate in (category_slug, category_name):
        norm = _normalize_category_text(candidate)
        if not norm:
            continue
        if norm in _CANONICAL_CATEGORY_BY_SLUG:
            return norm
        for slug, keywords in _CATEGORY_KEYWORDS:
            if any(kw in norm for kw in keywords):
                return slug

    combined = _normalize_category_text(f"{product_name or ''} {product_description or ''}")
    if combined:
        for slug, keywords in _CATEGORY_KEYWORDS:
            if any(kw in combined for kw in keywords):
                return slug
    return None


def _resolve_or_create_default_category(
    session: Session,
    *,
    category_id: uuid.UUID | None,
    category_slug: str | None = None,
    category_name: str | None = None,
    product_name: str | None = None,
    product_description: str | None = None,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> uuid.UUID:
    """Resolve explicit category_id or match/create a canonical category when omitted."""
    if category_id is not None:
        return category_id

    slug_clean = _normalize_category_text(category_slug)
    if slug_clean:
        cat = session.scalar(select(Category).where(Category.slug == slug_clean))
        if cat is not None:
            return cat.id

    name_clean = (category_name or "").strip()
    if name_clean:
        cat = session.scalar(select(Category).where(func.lower(Category.name) == name_clean.lower()))
        if cat is not None:
            return cat.id

    inferred_slug = infer_canonical_category_slug(
        category_slug=category_slug,
        category_name=category_name,
        product_name=product_name,
        product_description=product_description,
    )
    if inferred_slug is not None:
        existing_inferred = session.scalar(select(Category).where(Category.slug == inferred_slug))
        if existing_inferred is not None:
            return existing_inferred.id
        canonical_name, canonical_slug, canonical_desc, canonical_order = _CANONICAL_CATEGORY_BY_SLUG[inferred_slug]
        created_canonical = create_category(
            session,
            CategoryCreate(
                name=canonical_name,
                slug=canonical_slug,
                description=canonical_desc,
                display_order=canonical_order,
                is_active=True,
            ),
            actor_user_id=actor_user_id,
            request_id=request_id,
        )
        return created_canonical.id

    # Ambiguous product: never create or reuse a hidden 'General' category.
    # Require an explicit category from the 9 canonical catalog categories.
    valid_labels = ", ".join(name for name, _, _, _ in CANONICAL_CATEGORIES)
    raise DomainValidationError(
        f"No se pudo determinar la categoría del producto. Indica una de las 9 categorías válidas: {valid_labels}."
    )


def create_complete_product(
    session: Session,
    payload: CompleteProductCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ProductDetail:
    """Atomically create product + variant(s) + PAB price + initial stock + optional publication in one transaction."""
    from app.models.enums import StockDirection, StockMovementType
    from app.schemas.inventory import StockMovementCreate
    from app.services import inventory as inventory_service

    resolved_category_id = _resolve_or_create_default_category(
        session,
        category_id=payload.category_id,
        category_slug=payload.category_slug,
        category_name=payload.category_name,
        product_name=payload.name,
        product_description=payload.description,
        actor_user_id=actor_user_id,
        request_id=request_id,
    )

    product_detail = create_product(
        session,
        ProductCreate(
            category_id=resolved_category_id,
            sku=payload.sku,
            name=payload.name,
            slug=payload.slug,
            description=payload.description,
            publication_status=PublicationStatus.DRAFT,
        ),
        actor_user_id=actor_user_id,
        request_id=request_id,
    )
    product_id = product_detail.id

    set_current_price(
        session,
        product_id,
        PriceCreate(
            amount_pab=payload.amount_pab,
            compare_at_pab=payload.compare_at_pab,
            currency="PAB",
        ),
        actor_user_id=actor_user_id,
        request_id=request_id,
    )

    for idx, v_in in enumerate(payload.variants):
        variant_out = create_variant(
            session,
            product_id,
            VariantCreate(
                sku=v_in.sku,
                size=v_in.size,
                color=v_in.color,
                color_hex=v_in.color_hex,
                barcode=v_in.barcode,
                publication_status=PublicationStatus.DRAFT,
            ),
            actor_user_id=actor_user_id,
            request_id=request_id,
        )
        if v_in.initial_stock > 0:
            inventory_service.execute_stock_movement(
                session,
                StockMovementCreate(
                    variant_id=variant_out.id,
                    direction=StockDirection.IN,
                    movement_type=StockMovementType.INITIAL_LOAD,
                    quantity=v_in.initial_stock,
                    idempotency_key=f"{payload.idempotency_key}:v{idx}",
                    reason="Carga inicial consolidada",
                ),
                performed_by=actor_user_id,
                request_id=request_id,
            )

    if payload.publication_status == PublicationStatus.PUBLISHED:
        return update_product(
            session,
            product_id,
            ProductUpdate(publication_status=PublicationStatus.PUBLISHED),
            actor_user_id=actor_user_id,
            request_id=request_id,
        )

    return get_product_admin(session, product_id)


def create_variant(
    session: Session,
    product_id: uuid.UUID,
    payload: VariantCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> VariantOut:
    product = session.get(Product, product_id)
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")

    variant = Variant(
        product_id=product_id,
        sku=payload.sku,
        size=payload.size,
        color=payload.color,
        color_hex=payload.color_hex,
        barcode=payload.barcode,
        publication_status=payload.publication_status.value,
    )
    session.add(variant)
    _flush_or_conflict(
        session,
        "Variant conflicts with existing sku, barcode, or (product_id, size, color).",
    )

    balance = StockBalance(variant_id=variant.id, quantity=0, reserved_quantity=0, version=1)
    session.add(balance)
    session.flush()

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="variant",
        entity_id=variant.id,
        action="created",
        after_state={
            "product_id": str(product_id),
            "sku": variant.sku,
            "size": variant.size,
            "color": variant.color,
            "publication_status": variant.publication_status,
        },
        request_id=request_id,
    )
    session.flush()

    return VariantOut(
        id=variant.id,
        product_id=variant.product_id,
        sku=variant.sku,
        size=variant.size,
        color=variant.color,
        color_hex=variant.color_hex,
        barcode=variant.barcode,
        publication_status=PublicationStatus(variant.publication_status),
        current_price=None,
        stock=_to_stock_summary(balance),
        created_at=variant.created_at,
        updated_at=variant.updated_at,
    )


def update_variant(
    session: Session,
    variant_id: uuid.UUID,
    payload: VariantUpdate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> VariantOut:
    variant = session.get(Variant, variant_id)
    if variant is None:
        raise ResourceNotFoundError(f"Variant {variant_id} not found.")

    before = {
        "sku": variant.sku,
        "size": variant.size,
        "color": variant.color,
        "publication_status": variant.publication_status,
    }
    updates = payload.model_dump(exclude_unset=True)
    new_status: PublicationStatus | None = updates.pop("publication_status", None)
    for field, value in updates.items():
        setattr(variant, field, value)
    if new_status is not None:
        variant.publication_status = new_status.value

    variant.updated_at = utcnow()
    _flush_or_conflict(
        session,
        "Variant update conflicts with existing sku, barcode, or (product_id, size, color).",
    )

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="variant",
        entity_id=variant.id,
        action="updated",
        before_state=before,
        after_state={
            "sku": variant.sku,
            "size": variant.size,
            "color": variant.color,
            "publication_status": variant.publication_status,
        },
        request_id=request_id,
    )
    session.flush()

    balance = session.scalar(select(StockBalance).where(StockBalance.variant_id == variant.id))
    current_price = session.scalar(
        select(Price).where(Price.variant_id == variant.id, Price.is_current.is_(True))
    )
    return VariantOut(
        id=variant.id,
        product_id=variant.product_id,
        sku=variant.sku,
        size=variant.size,
        color=variant.color,
        color_hex=variant.color_hex,
        barcode=variant.barcode,
        publication_status=PublicationStatus(variant.publication_status),
        current_price=PriceOut.model_validate(current_price) if current_price else None,
        stock=_to_stock_summary(balance),
        created_at=variant.created_at,
        updated_at=variant.updated_at,
    )


def set_current_price(
    session: Session,
    product_id: uuid.UUID,
    payload: PriceCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> PriceOut:
    product = session.get(Product, product_id)
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")

    if payload.variant_id is not None:
        variant = session.get(Variant, payload.variant_id)
        if variant is None or variant.product_id != product_id:
            raise ResourceNotFoundError(
                f"Variant {payload.variant_id} not found for product {product_id}."
            )

    now = utcnow()
    prev_stmt = select(Price).where(Price.is_current.is_(True))
    if payload.variant_id is None:
        prev_stmt = prev_stmt.where(Price.product_id == product_id, Price.variant_id.is_(None))
    else:
        prev_stmt = prev_stmt.where(Price.variant_id == payload.variant_id)

    previous_prices = session.scalars(prev_stmt.with_for_update()).all()
    for prev in previous_prices:
        prev.is_current = False
        prev.valid_to = now if now > prev.valid_from else None
    session.flush()

    price = Price(
        product_id=product_id,
        variant_id=payload.variant_id,
        amount_pab=payload.amount_pab,
        compare_at_pab=payload.compare_at_pab,
        currency=payload.currency,
        is_current=True,
        valid_from=now,
    )
    session.add(price)
    _flush_or_conflict(session, "Could not set current price due to a concurrent price update.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="price",
        entity_id=price.id,
        action="created",
        after_state={
            "product_id": str(product_id),
            "variant_id": str(payload.variant_id) if payload.variant_id else None,
            "amount_pab": str(price.amount_pab),
            "currency": price.currency,
        },
        request_id=request_id,
    )
    session.flush()
    return PriceOut.model_validate(price)


def create_image_metadata(
    session: Session,
    product_id: uuid.UUID,
    payload: ImageCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ImageOut:
    product = session.get(Product, product_id)
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")

    if payload.variant_id is not None:
        variant = session.get(Variant, payload.variant_id)
        if variant is None or variant.product_id != product_id:
            raise ResourceNotFoundError(
                f"Variant {payload.variant_id} not found for product {product_id}."
            )

    if payload.is_primary:
        existing_primaries = session.scalars(
            select(Image)
            .where(Image.product_id == product_id, Image.is_primary.is_(True))
            .with_for_update()
        ).all()
        for img in existing_primaries:
            img.is_primary = False
        session.flush()

    image = Image(
        product_id=product_id,
        variant_id=payload.variant_id,
        storage_path=payload.storage_path,
        original_filename=payload.original_filename,
        mime_type=payload.mime_type,
        size_bytes=payload.size_bytes,
        width=payload.width,
        height=payload.height,
        sha256=payload.sha256.lower(),
        alt_text=payload.alt_text,
        display_order=payload.display_order,
        is_primary=payload.is_primary,
    )
    session.add(image)
    _flush_or_conflict(session, f"Image with storage_path '{payload.storage_path}' already exists.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="image",
        entity_id=image.id,
        action="created",
        after_state={
            "product_id": str(product_id),
            "storage_path": image.storage_path,
            "is_primary": image.is_primary,
        },
        request_id=request_id,
    )
    session.flush()
    return ImageOut.model_validate(image)


def update_image_metadata(
    session: Session,
    image_id: uuid.UUID,
    payload: ImageUpdate,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ImageOut:
    image = session.get(Image, image_id)
    if image is None:
        raise ResourceNotFoundError(f"Image {image_id} not found.")

    updates = payload.model_dump(exclude_unset=True)
    if "variant_id" in updates and updates["variant_id"] is not None:
        variant = session.get(Variant, updates["variant_id"])
        if variant is None or variant.product_id != image.product_id:
            raise ResourceNotFoundError(
                f"Variant {updates['variant_id']} not found for product {image.product_id}."
            )

    if updates.get("is_primary") is True and not image.is_primary:
        existing_primaries = session.scalars(
            select(Image)
            .where(
                Image.product_id == image.product_id,
                Image.is_primary.is_(True),
                Image.id != image.id,
            )
            .with_for_update()
        ).all()
        for prev in existing_primaries:
            prev.is_primary = False
        session.flush()

    for field, value in updates.items():
        setattr(image, field, value)
    _flush_or_conflict(session, "Image metadata update conflict.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="image",
        entity_id=image.id,
        action="updated",
        after_state={"display_order": image.display_order, "is_primary": image.is_primary},
        request_id=request_id,
    )
    session.flush()
    return ImageOut.model_validate(image)


def delete_image_metadata(
    session: Session,
    image_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> None:
    image = session.get(Image, image_id)
    if image is None:
        raise ResourceNotFoundError(f"Image {image_id} not found.")

    _record_audit(
        session,
        actor_user_id=actor_user_id,
        entity_type="image",
        entity_id=image.id,
        action="deleted",
        before_state={"product_id": str(image.product_id), "storage_path": image.storage_path},
        request_id=request_id,
    )
    session.delete(image)
    session.flush()


# ---------------------------------------------------------------------------
# Admin Catalog Queries & Safe Photograph Upload (Issue #9)
# ---------------------------------------------------------------------------

ALLOWED_UPLOAD_MIME_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB


def list_admin_categories(
    session: Session,
    *,
    page: int = 1,
    page_size: int = 50,
    search: str | None = None,
    is_active: bool | None = None,
) -> PaginatedResponse[CategorySummary]:
    """List all categories (including inactive) for the admin panel."""
    stmt = select(Category)
    if is_active is not None:
        stmt = stmt.where(Category.is_active.is_(is_active))
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(or_(Category.name.ilike(pattern), Category.slug.ilike(pattern)))

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(asc(Category.display_order), asc(Category.name))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse(
        items=[CategorySummary.model_validate(c) for c in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_total_pages(total, page_size),
    )


def list_admin_products(
    session: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    category_id: uuid.UUID | None = None,
    publication_status: PublicationStatus | None = None,
    search: str | None = None,
) -> PaginatedResponse[ProductListItem]:
    """List all products (draft, published, archived) for the admin panel."""
    stmt = select(Product).join(Category, Product.category_id == Category.id)
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if publication_status is not None:
        stmt = stmt.where(Product.publication_status == publication_status.value)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(pattern),
                Product.sku.ilike(pattern),
                Product.slug.ilike(pattern),
            )
        )

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    products = session.scalars(
        stmt.options(
            selectinload(Product.category),
            selectinload(Product.variants),
            selectinload(Product.prices),
            selectinload(Product.images),
        )
        .order_by(desc(Product.updated_at), desc(Product.created_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    all_variant_ids = [v.id for p in products for v in p.variants]
    balances_by_variant: dict[uuid.UUID, StockBalance] = {}
    if all_variant_ids:
        b_rows = session.scalars(
            select(StockBalance).where(StockBalance.variant_id.in_(all_variant_ids))
        ).all()
        balances_by_variant = {b.variant_id: b for b in b_rows}

    published = PublicationStatus.PUBLISHED.value
    items: list[ProductListItem] = []
    for p in products:
        pub_variants = [v for v in p.variants if v.publication_status == published]
        available_stock = 0
        for v in p.variants:
            bal = balances_by_variant.get(v.id)
            if bal is not None:
                available_stock += max(bal.quantity - bal.reserved_quantity, 0)

        primary_img: ImageOut | None = None
        if p.images:
            ordered = sorted(p.images, key=lambda i: (not i.is_primary, i.display_order, i.created_at))
            primary_img = ImageOut.model_validate(ordered[0])

        items.append(
            ProductListItem(
                id=p.id,
                category_id=p.category_id,
                category_name=p.category.name,
                category_slug=p.category.slug,
                sku=p.sku,
                name=p.name,
                slug=p.slug,
                description=p.description,
                publication_status=PublicationStatus(p.publication_status),
                published_at=p.published_at,
                current_price=_select_current_product_price(p.prices),
                primary_image=primary_img,
                available_stock=available_stock,
                in_stock=available_stock > 0,
                published_variant_count=len(pub_variants),
                created_at=p.created_at,
                updated_at=p.updated_at,
            )
        )

    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_total_pages(total, page_size),
    )


def upload_product_image(
    session: Session,
    product_id: uuid.UUID,
    *,
    content: bytes,
    original_filename: str,
    content_type: str | None,
    media_root: str,
    variant_id: uuid.UUID | None = None,
    alt_text: str | None = None,
    display_order: int = 0,
    is_primary: bool = False,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> ImageOut:
    """Safely validate, persist to local media_root, and register a product photograph."""
    product = session.get(Product, product_id)
    if product is None:
        raise ResourceNotFoundError(f"Product {product_id} not found.")

    if not content:
        raise DomainValidationError("El archivo de imagen está vacío.")
    if len(content) > MAX_IMAGE_UPLOAD_BYTES:
        raise DomainValidationError("La imagen excede el tamaño máximo permitido de 5 MB.")

    normalized_mime = (content_type or "").lower().strip()
    if normalized_mime not in ALLOWED_UPLOAD_MIME_TYPES:
        raise DomainValidationError(
            "Formato de imagen no soportado. Usa JPEG, PNG o WebP."
        )

    try:
        with PilImage.open(io.BytesIO(content)) as img:
            img.verify()
        with PilImage.open(io.BytesIO(content)) as img:
            width, height = img.size
            pil_format = (img.format or "").upper()
            format_to_mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
            detected_mime = format_to_mime.get(pil_format)
            if detected_mime is None:
                raise DomainValidationError("Formato binario de imagen no permitido (solo JPEG, PNG o WebP).")
            out_buf = io.BytesIO()
            if pil_format == "JPEG":
                img.convert("RGB").save(out_buf, format="JPEG", quality=90, optimize=True)
            elif pil_format == "PNG":
                mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
                img.convert(mode).save(out_buf, format="PNG", optimize=True)
            else:
                mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
                img.convert(mode).save(out_buf, format="WEBP", quality=90)
            sanitized_content = out_buf.getvalue()
    except DomainValidationError:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise DomainValidationError("El archivo cargado no es una imagen válida.") from exc

    ext = ALLOWED_UPLOAD_MIME_TYPES[detected_mime]
    sha256 = hashlib.sha256(sanitized_content).hexdigest()
    safe_name = f"{uuid.uuid4().hex}{ext}"
    relative_path = f"products/{product_id}/{safe_name}"

    root_path = Path(media_root).resolve()
    target_path = (root_path / "products" / str(product_id) / safe_name).resolve()
    if root_path not in target_path.parents:
        raise DomainValidationError("Ruta de almacenamiento inválida.")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(sanitized_content)

    safe_original = Path(original_filename or safe_name).name[:255] or safe_name
    payload = ImageCreate(
        variant_id=variant_id,
        storage_path=relative_path,
        original_filename=safe_original,
        mime_type=detected_mime,
        size_bytes=len(sanitized_content),
        width=width,
        height=height,
        sha256=sha256,
        alt_text=alt_text,
        display_order=display_order,
        is_primary=is_primary,
    )
    return create_image_metadata(
        session,
        product_id,
        payload,
        actor_user_id=actor_user_id,
        request_id=request_id,
    )

"""Seed the 9 canonical catalog categories, reassign New Balance 530 to Zapatillas, and hide empty legacy categories.

Revision ID: 20261215_0008
Revises: 20261207_0007
Create Date: 2026-12-15 04:40:00+00:00
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261215_0008"
down_revision: str | None = "20261207_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Idempotently upsert the 9 canonical categories without duplicating slugs or breaking FKs.
    upsert_stmt = sa.text(
        """
        INSERT INTO categories (id, name, slug, description, parent_id, display_order, is_active, created_at, updated_at)
        VALUES (:id, :name, :slug, :description, NULL, :display_order, TRUE, NOW(), NOW())
        ON CONFLICT (slug) DO UPDATE
        SET name = EXCLUDED.name,
            description = COALESCE(categories.description, EXCLUDED.description),
            display_order = EXCLUDED.display_order,
            is_active = TRUE,
            updated_at = NOW()
        """
    )
    for name, slug, description, display_order in CANONICAL_CATEGORIES:
        conn.execute(
            upsert_stmt,
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"lacasadeljean.category.{slug}")),
                "name": name,
                "slug": slug,
                "description": description,
                "display_order": display_order,
            },
        )

    # 2a. Reassign existing New Balance 530 product(s) from legacy 'general' to 'zapatillas'.
    conn.execute(
        sa.text(
            """
            UPDATE products
            SET category_id = (SELECT id FROM categories WHERE slug = 'zapatillas' LIMIT 1),
                updated_at = NOW()
            WHERE category_id = (SELECT id FROM categories WHERE slug = 'general' LIMIT 1)
              AND (
                LOWER(name) LIKE '%new balance 530%'
                OR LOWER(slug) LIKE '%new-balance-530%'
              )
              AND EXISTS (SELECT 1 FROM categories WHERE slug = 'zapatillas')
            """
        )
    )

    # 2b. Reassign unambiguous legacy jeans/pantalon seed products (e.g. 'jeans-slim') to 'pantalones'.
    conn.execute(
        sa.text(
            """
            UPDATE products
            SET category_id = (SELECT id FROM categories WHERE slug = 'pantalones' LIMIT 1),
                updated_at = NOW()
            WHERE category_id IN (
                SELECT id FROM categories WHERE slug = 'jeans-slim'
            )
              AND EXISTS (SELECT 1 FROM categories WHERE slug = 'pantalones')
            """
        )
    )

    # 3. Hide (is_active = FALSE) legacy categories ONLY if no products reference them.
    # Never delete rows and never hide a category that still owns products.
    canonical_slugs = [slug for _, slug, _, _ in CANONICAL_CATEGORIES]
    conn.execute(
        sa.text(
            """
            UPDATE categories
            SET is_active = FALSE,
                updated_at = NOW()
            WHERE slug NOT IN :canonical_slugs
              AND is_active = TRUE
              AND NOT EXISTS (
                SELECT 1 FROM products p WHERE p.category_id = categories.id
              )
            """
        ).bindparams(sa.bindparam("canonical_slugs", expanding=True)),
        {"canonical_slugs": canonical_slugs},
    )


def downgrade() -> None:
    # Non-destructive downgrade: never delete categories or revert product reassignments.
    pass

"""Unit tests for canonical catalog categories and automatic product classification."""

from unittest.mock import MagicMock, patch

import pytest

from app.services.catalog import (
    CANONICAL_CATEGORIES,
    DomainValidationError,
    _resolve_or_create_default_category,
    infer_canonical_category_slug,
)


def test_canonical_categories_have_exact_nine_labels_and_accent_free_slugs() -> None:
    expected = [
        ("Zapatillas", "zapatillas"),
        ("Carteras", "carteras"),
        ("Reloj", "reloj"),
        ("Pantalones", "pantalones"),
        ("Suéter", "sueter"),
        ("Chancletas", "chancletas"),
        ("Perfumes", "perfumes"),
        ("Gorras", "gorras"),
        ("Medias", "medias"),
    ]
    actual = [(name, slug) for name, slug, _, _ in CANONICAL_CATEGORIES]
    assert actual == expected


def test_infer_canonical_category_slug_classifies_new_balance_530_as_zapatillas() -> None:
    assert (
        infer_canonical_category_slug(
            product_name="New Balance 530",
            product_description="Zapatilla blanca y plateada.",
        )
        == "zapatillas"
    )
    assert infer_canonical_category_slug(product_name="New Balance 530 Blanco") == "zapatillas"


def test_infer_canonical_category_slug_normalizes_accents_and_all_nine_categories() -> None:
    assert infer_canonical_category_slug(category_name="Suéter") == "sueter"
    assert infer_canonical_category_slug(category_slug="sueter") == "sueter"
    assert infer_canonical_category_slug(product_name="Cartera de cuero negra") == "carteras"
    assert infer_canonical_category_slug(product_name="Reloj deportivo cronógrafo") == "reloj"
    assert infer_canonical_category_slug(product_name="Jean Slim Índigo") == "pantalones"
    assert infer_canonical_category_slug(product_name="Chancletas Slide Negras") == "chancletas"
    assert infer_canonical_category_slug(product_name="Perfume Eau de Parfum 100ml") == "perfumes"
    assert infer_canonical_category_slug(product_name="Gorra clásica denim") == "gorras"
    assert infer_canonical_category_slug(product_name="Medias deportivas blancas") == "medias"
    assert infer_canonical_category_slug(product_name="Artículo genérico sin pista") is None


def test_ambiguous_product_raises_validation_error_and_never_creates_general() -> None:
    session = MagicMock()
    session.scalar.return_value = None

    with patch("app.services.catalog.create_category") as mock_create:
        with pytest.raises(DomainValidationError) as exc_info:
            _resolve_or_create_default_category(
                session,
                category_id=None,
                category_slug=None,
                category_name=None,
                product_name="Artículo genérico sin pista",
                product_description="Sin palabras clave de categoría",
            )

    mock_create.assert_not_called()
    message = str(exc_info.value)
    assert "Zapatillas" in message
    assert "Suéter" in message
    assert "Medias" in message


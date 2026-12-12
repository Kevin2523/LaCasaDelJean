"""Private MCP Streamable HTTP server for La Casa del Jean V2 inventory."""

from __future__ import annotations

import base64
import contextlib
import contextvars
import hashlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from app.api_client import FastAPIClient, FastAPIError
from app.config import MCPSettings, get_mcp_settings
from app.security import (
    SecurityError,
    VerifiedActor,
    canonical_payload_hash,
    verify_actor_assertion,
    verify_approval_proof,
    verify_bearer_token,
)

_current_actor_header: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_actor_header", default=None
)
_current_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_request_id", default=None
)


def _format_error(code: str, message: str, details: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "error": {"code": code, "message": message}}
    if details is not None:
        out["error"]["details"] = details
    return out


def create_mcp_app(
    settings: MCPSettings | None = None,
    *,
    api_transport: httpx.AsyncBaseTransport | None = None,
) -> Starlette:
    """Build the stateless private MCP Streamable HTTP ASGI application."""
    cfg = settings or get_mcp_settings()
    api_client = FastAPIClient(cfg, transport=api_transport)

    mcp = FastMCP(
        "lacasadeljean-inventory",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                "127.0.0.1:*",
                "localhost:*",
                "mcp:*",
                "mcp",
                "lcdj_mcp:*",
                "mcp.internal",
                "mcp.internal:*",
            ],
        ),
    )

    async def _resolve_actor_and_token() -> tuple[VerifiedActor, str, str, str]:
        """Verify X-Actor-Assertion, consume JTI durably in PG, and exchange for FastAPI JWT."""
        req_id = _current_request_id.get() or f"mcp-{uuid.uuid4().hex[:12]}"
        actor = verify_actor_assertion(
            _current_actor_header.get(),
            secret=cfg.mcp_actor_assertion_secret,
            max_ttl_seconds=cfg.mcp_actor_max_ttl_seconds,
        )
        try:
            exchange = await api_client.exchange_telegram_actor(
                actor.telegram_user_id,
                actor_jti=actor.jti,
                actor_expires_at=actor.expires_at.isoformat(),
                request_id=req_id,
            )
        except FastAPIError as exc:
            if exc.status_code == 401 and "replay" in exc.message.lower():
                raise SecurityError("REPLAYED_ACTOR_ASSERTION", exc.message, status_code=401) from exc
            raise
        return actor, str(exchange["access_token"]), str(exchange["user"]["id"]), req_id

    async def _verify_and_consume_approval(
        *,
        approval_proof: str,
        actor: VerifiedActor,
        action: str,
        scoped_payload: dict[str, Any],
        request_id: str,
    ) -> None:
        """Verify approval_proof cryptographically and consume its JTI atomically in PostgreSQL."""
        verified = verify_approval_proof(
            approval_proof,
            secret=cfg.mcp_approval_signing_secret,
            expected_telegram_user_id=actor.telegram_user_id,
            expected_action=action,
            expected_payload=scoped_payload,
            max_ttl_seconds=cfg.mcp_approval_max_ttl_seconds,
        )
        try:
            await api_client.consume_approval_nonce(
                jti=verified.jti,
                telegram_user_id=actor.telegram_user_id,
                expires_at=verified.expires_at.isoformat(),
                request_id=request_id,
            )
        except FastAPIError as exc:
            if exc.status_code == 403 and "replay" in exc.message.lower():
                await api_client.emit_service_log(
                    source="mcp",
                    level="WARNING",
                    event_type="mcp_approval_rejected",
                    message=f"Rechazo de approval_proof (replay) para acción '{action}'.",
                    actor_telegram_id=actor.telegram_user_id,
                    request_id=request_id,
                    details={"action": action, "code": "APPROVAL_REPLAYED"},
                )
                raise SecurityError("APPROVAL_REPLAYED", "approval_proof ya fue utilizado (un solo uso).", status_code=403) from exc
            raise

    async def _execute_idempotent_write(
        *,
        actor_user_id: str,
        action: str,
        idempotency_key: str,
        scoped_payload: dict[str, Any],
        request_id: str,
        fn: Callable[[], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Execute a write with mandatory durable atomic PostgreSQL idempotency.

        Never releases a pending claim after attempting the HTTP write: if the
        transport fails or returns an ambiguous outcome after FastAPI may have
        committed, the claim stays pending and an explicit reconciliation error
        is returned so retries cannot duplicate the write.
        """
        key = (idempotency_key or "").strip()
        if not key:
            return _format_error(
                "IDEMPOTENCY_KEY_REQUIRED",
                f"idempotency_key es obligatorio para la escritura '{action}'.",
            )

        req_hash = canonical_payload_hash(scoped_payload)
        claim = await api_client.claim_idempotency(
            actor_user_id=actor_user_id,
            action=action,
            idempotency_key=key,
            request_hash=req_hash,
            request_id=request_id,
        )
        if claim["state"] == "completed":
            await api_client.emit_service_log(
                source="mcp",
                level="INFO",
                event_type="mcp_idempotency_replay",
                message=f"Replay idempotente MCP para '{action}'.",
                request_id=request_id,
                details={"action": action, "idempotency_key": key},
            )
            return {"ok": True, "idempotent_replay": True, "data": claim["response_body"]}

        try:
            data = await fn()
        except httpx.HTTPError as exc:
            return _format_error(
                "IDEMPOTENCY_RECONCILIATION_REQUIRED",
                "Resultado ambiguo tras intentar la escritura HTTP; la clave permanece en estado pending para evitar duplicados. Reconcilia el estado en inventario antes de reintentar con una nueva clave.",
                details={"idempotency_key": key, "transport_error": str(exc)},
            )
        except FastAPIError as exc:
            if exc.status_code >= 500:
                return _format_error(
                    "IDEMPOTENCY_RECONCILIATION_REQUIRED",
                    "Error interno ambiguo tras intentar la escritura HTTP; la clave permanece en estado pending para evitar duplicados.",
                    details={"idempotency_key": key, "upstream_status": exc.status_code},
                )
            try:
                await api_client.complete_idempotency(
                    actor_user_id=actor_user_id,
                    action=action,
                    idempotency_key=key,
                    status="failed",
                    response_status=exc.status_code,
                    response_body={"code": exc.code, "message": exc.message},
                    request_id=request_id,
                )
            except Exception:
                pass
            raise

        await api_client.complete_idempotency(
            actor_user_id=actor_user_id,
            action=action,
            idempotency_key=key,
            response_status=200,
            response_body=data,
            request_id=request_id,
        )
        await api_client.emit_service_log(
            source="mcp",
            level="INFO",
            event_type="mcp_write_executed",
            message=f"Escritura MCP '{action}' ejecutada correctamente.",
            request_id=request_id,
            details={"action": action, "idempotency_key": key},
        )
        return {"ok": True, "idempotent_replay": False, "data": data}

    # -----------------------------------------------------------------------
    # Read-only tools (cannot mutate state; no approval_proof required)
    # -----------------------------------------------------------------------

    @mcp.tool()
    async def list_categories(
        search: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """List active catalog categories (read-only)."""
        try:
            _, token, _, req_id = await _resolve_actor_and_token()
            data = await api_client.list_categories(
                bearer_token=token,
                request_id=req_id,
                search=search,
                page=page,
                page_size=page_size,
            )
            await api_client.emit_service_log(
                source="mcp",
                level="INFO",
                event_type="mcp_read_executed",
                message="Lectura MCP list_categories ejecutada.",
                request_id=req_id,
                details={"tool": "list_categories"},
            )
            return {"ok": True, "data": data}
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def search_products(
        search: str | None = None,
        category_id: str | None = None,
        publication_status: Literal["draft", "published", "archived"] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Search products in the inventory catalog (read-only)."""
        try:
            _, token, _, req_id = await _resolve_actor_and_token()
            data = await api_client.search_products(
                bearer_token=token,
                request_id=req_id,
                search=search,
                category_id=category_id,
                publication_status=publication_status,
                page=page,
                page_size=min(max(page_size, 1), 100),
            )
            return {"ok": True, "data": data}
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def get_product_detail(product_id: str) -> dict[str, Any]:
        """Get full product details including variants, sizes, PAB prices, and stock (read-only)."""
        try:
            _, token, _, req_id = await _resolve_actor_and_token()
            data = await api_client.get_product_detail(
                bearer_token=token,
                product_id=product_id,
                request_id=req_id,
            )
            return {"ok": True, "data": data}
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def get_variant_stock(variant_id: str) -> dict[str, Any]:
        """Get current stock balance for a product variant (read-only)."""
        try:
            _, token, _, req_id = await _resolve_actor_and_token()
            data = await api_client.get_variant_stock(
                bearer_token=token,
                variant_id=variant_id,
                request_id=req_id,
            )
            return {"ok": True, "data": data}
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    # -----------------------------------------------------------------------
    # Write tools (ALL writes require signed, scoped, durable one-use approval_proof)
    # -----------------------------------------------------------------------

    @mcp.tool()
    async def create_product_draft(
        category_id: str,
        sku: str,
        name: str,
        slug: str,
        idempotency_key: str,
        approval_proof: str,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Create a new product in DRAFT status (requires approval_proof; durable idempotency)."""
        try:
            actor, token, user_id, req_id = await _resolve_actor_and_token()
            scoped_payload = {
                "category_id": category_id,
                "sku": sku,
                "name": name,
                "slug": slug,
                "description": description,
            }
            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="create_product_draft",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )
            return await _execute_idempotent_write(
                actor_user_id=user_id,
                action="create_product_draft",
                idempotency_key=idempotency_key,
                scoped_payload=scoped_payload,
                request_id=req_id,
                fn=lambda: api_client.create_product_draft(
                    bearer_token=token,
                    request_id=req_id,
                    payload=scoped_payload,
                ),
            )
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def create_variant(
        product_id: str,
        sku: str,
        size: str,
        color: str,
        idempotency_key: str,
        approval_proof: str,
        color_hex: str | None = None,
        barcode: str | None = None,
    ) -> dict[str, Any]:
        """Create a new product variant/size in DRAFT status (requires approval_proof; durable idempotency)."""
        try:
            actor, token, user_id, req_id = await _resolve_actor_and_token()
            scoped_payload = {
                "product_id": product_id,
                "sku": sku,
                "size": size,
                "color": color,
                "color_hex": color_hex,
                "barcode": barcode,
            }
            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="create_variant",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )
            return await _execute_idempotent_write(
                actor_user_id=user_id,
                action="create_variant",
                idempotency_key=idempotency_key,
                scoped_payload=scoped_payload,
                request_id=req_id,
                fn=lambda: api_client.create_variant(
                    bearer_token=token,
                    product_id=product_id,
                    request_id=req_id,
                    payload={
                        "sku": sku,
                        "size": size,
                        "color": color,
                        "color_hex": color_hex,
                        "barcode": barcode,
                    },
                ),
            )
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def attach_product_photo(
        product_id: str,
        image_base64: str,
        filename: str,
        content_type: str,
        idempotency_key: str,
        approval_proof: str,
        variant_id: str | None = None,
        alt_text: str | None = None,
        display_order: int = 0,
        is_primary: bool = False,
    ) -> dict[str, Any]:
        """Upload and attach a product photo via FastAPI Pillow pipeline (requires approval_proof; strips EXIF)."""
        try:
            actor, token, user_id, req_id = await _resolve_actor_and_token()
            image_sha256 = hashlib.sha256(image_base64.encode("utf-8")).hexdigest()
            scoped_payload = {
                "product_id": product_id,
                "variant_id": variant_id,
                "filename": filename,
                "content_type": content_type,
                "image_b64_sha256": image_sha256,
                "display_order": display_order,
                "is_primary": is_primary,
            }
            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="attach_product_photo",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )
            return await _execute_idempotent_write(
                actor_user_id=user_id,
                action="attach_product_photo",
                idempotency_key=idempotency_key,
                scoped_payload=scoped_payload,
                request_id=req_id,
                fn=lambda: api_client.attach_product_photo(
                    bearer_token=token,
                    product_id=product_id,
                    image_base64=image_base64,
                    filename=filename,
                    content_type=content_type,
                    variant_id=variant_id,
                    alt_text=alt_text,
                    display_order=display_order,
                    is_primary=is_primary,
                    request_id=req_id,
                ),
            )
        except (ValueError, TypeError) as exc:
            return _format_error("INVALID_IMAGE_ENCODING", f"Base64 inválido: {exc}")
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def set_product_price(
        product_id: str,
        amount_pab: str,
        idempotency_key: str,
        approval_proof: str,
        compare_at_pab: str | None = None,
        variant_id: str | None = None,
    ) -> dict[str, Any]:
        """Set current PAB price for a product or variant (requires approval_proof; durable idempotency)."""
        try:
            try:
                normalized_amount = f"{Decimal(amount_pab):.2f}"
                normalized_compare = f"{Decimal(compare_at_pab):.2f}" if compare_at_pab is not None else None
            except InvalidOperation as exc:
                return _format_error("INVALID_PRICE", f"Monto PAB inválido: {exc}")

            actor, token, user_id, req_id = await _resolve_actor_and_token()
            scoped_payload = {
                "product_id": product_id,
                "variant_id": variant_id,
                "amount_pab": normalized_amount,
                "compare_at_pab": normalized_compare,
                "currency": "PAB",
            }
            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="set_product_price",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )
            return await _execute_idempotent_write(
                actor_user_id=user_id,
                action="set_product_price",
                idempotency_key=idempotency_key,
                scoped_payload=scoped_payload,
                request_id=req_id,
                fn=lambda: api_client.set_product_price(
                    bearer_token=token,
                    product_id=product_id,
                    request_id=req_id,
                    payload={
                        "variant_id": variant_id,
                        "amount_pab": normalized_amount,
                        "compare_at_pab": normalized_compare,
                    },
                ),
            )
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def record_stock_movement(
        variant_id: str,
        direction: Literal["in", "out"],
        movement_type: Literal["initial_load", "restock", "sale", "return", "adjustment", "damage"],
        quantity: int,
        idempotency_key: str,
        approval_proof: str,
        reference_type: str | None = None,
        reference_id: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Record an atomic, idempotent stock movement or physical sale (requires signed approval_proof)."""
        try:
            if not idempotency_key or not idempotency_key.strip():
                return _format_error("IDEMPOTENCY_KEY_REQUIRED", "idempotency_key es obligatorio para movimientos de stock.")

            actor, token, _, req_id = await _resolve_actor_and_token()
            scoped_payload = {
                "variant_id": variant_id,
                "direction": direction,
                "movement_type": movement_type,
                "quantity": quantity,
                "idempotency_key": idempotency_key.strip(),
            }
            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="record_stock_movement",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )
            data = await api_client.record_stock_movement(
                bearer_token=token,
                request_id=req_id,
                payload={
                    "variant_id": variant_id,
                    "direction": direction,
                    "movement_type": movement_type,
                    "quantity": quantity,
                    "idempotency_key": idempotency_key.strip(),
                    "reference_type": reference_type,
                    "reference_id": reference_id,
                    "note": note,
                },
            )
            return {"ok": True, "data": data}
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def set_product_publication_status(
        product_id: str,
        publication_status: Literal["draft", "published", "archived"],
        idempotency_key: str,
        approval_proof: str,
    ) -> dict[str, Any]:
        """Publish, draft, or archive a product (requires signed approval_proof; durable idempotency)."""
        try:
            actor, token, user_id, req_id = await _resolve_actor_and_token()
            scoped_payload = {
                "product_id": product_id,
                "publication_status": publication_status,
            }
            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="set_product_publication_status",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )
            return await _execute_idempotent_write(
                actor_user_id=user_id,
                action="set_product_publication_status",
                idempotency_key=idempotency_key,
                scoped_payload=scoped_payload,
                request_id=req_id,
                fn=lambda: api_client.set_product_publication_status(
                    bearer_token=token,
                    product_id=product_id,
                    publication_status=publication_status,
                    request_id=req_id,
                ),
            )
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    @mcp.tool()
    async def create_complete_product(
        sku: str,
        name: str,
        slug: str,
        amount_pab: str,
        variants: list[dict[str, Any]],
        idempotency_key: str,
        approval_proof: str,
        category_id: str | None = None,
        category_name: str | None = None,
        category_slug: str | None = None,
        description: str | None = None,
        compare_at_pab: str | None = None,
        publication_status: Literal["draft", "published"] = "draft",
        image_base64: str | None = None,
        filename: str | None = None,
        content_type: str | None = None,
    ) -> dict[str, Any]:
        """Atomically create product + variant(s) + PAB price + initial stock + optional photo + optional publish."""
        try:
            actor, token, user_id, req_id = await _resolve_actor_and_token()
            try:
                norm_amount = f"{Decimal(str(amount_pab)):.2f}"
                norm_compare = f"{Decimal(str(compare_at_pab)):.2f}" if compare_at_pab is not None else None
            except InvalidOperation as exc:
                return _format_error("INVALID_PRICE", f"Monto PAB inválido: {exc}")

            norm_variants = [
                {
                    "sku": str(v["sku"]),
                    "size": str(v["size"]),
                    "color": str(v["color"]),
                    "color_hex": v.get("color_hex"),
                    "barcode": v.get("barcode"),
                    "initial_stock": int(v.get("initial_stock", 0)),
                }
                for v in variants
            ]
            scoped_payload: dict[str, Any] = {
                "category_id": category_id,
                "sku": sku,
                "name": name,
                "slug": slug,
                "description": description,
                "amount_pab": norm_amount,
                "compare_at_pab": norm_compare,
                "variants": norm_variants,
                "publication_status": publication_status,
                "image_b64_sha256": (
                    hashlib.sha256(str(image_base64).encode("utf-8")).hexdigest()
                    if image_base64
                    else None
                ),
            }
            if image_base64 is not None:
                if not filename or not content_type:
                    return _format_error(
                        "INVALID_IMAGE",
                        "filename y content_type son obligatorios cuando se adjunta image_base64.",
                    )
                try:
                    decoded_img = base64.b64decode(image_base64, validate=True)
                except (ValueError, TypeError) as exc:
                    return _format_error("INVALID_IMAGE", f"image_base64 inválido: {exc}")
                if not decoded_img:
                    return _format_error("INVALID_IMAGE", "El archivo de imagen está vacío.")
                if len(decoded_img) > 5 * 1024 * 1024:
                    return _format_error(
                        "INVALID_IMAGE",
                        "La imagen excede el tamaño máximo permitido de 5 MB.",
                    )
                if content_type.lower().strip() not in {"image/jpeg", "image/png", "image/webp"}:
                    return _format_error(
                        "INVALID_IMAGE",
                        "Formato de imagen no soportado. Usa JPEG, PNG o WebP.",
                    )

            await _verify_and_consume_approval(
                approval_proof=approval_proof,
                actor=actor,
                action="create_complete_product",
                scoped_payload=scoped_payload,
                request_id=req_id,
            )

            def _verify_complete_product_detail(detail: dict[str, Any]) -> None:
                if not detail.get("id"):
                    raise FastAPIError(
                        422,
                        "POST_WRITE_VERIFICATION_FAILED",
                        "El producto creado no devolvió un identificador válido.",
                    )
                if detail.get("publication_status") != publication_status:
                    raise FastAPIError(
                        422,
                        "POST_WRITE_VERIFICATION_FAILED",
                        "El estado de publicación final no coincide con el solicitado.",
                    )
                current_price = detail.get("current_price") or {}
                try:
                    actual_amount = Decimal(str(current_price.get("amount_pab")))
                except (InvalidOperation, TypeError) as exc:
                    raise FastAPIError(
                        422,
                        "POST_WRITE_VERIFICATION_FAILED",
                        "No se pudo verificar el precio guardado del producto.",
                    ) from exc
                if actual_amount != Decimal(norm_amount):
                    raise FastAPIError(
                        422,
                        "POST_WRITE_VERIFICATION_FAILED",
                        "El precio guardado no coincide con el solicitado.",
                    )
                actual_variants = {
                    str(v.get("sku")): v
                    for v in (detail.get("variants") or [])
                    if isinstance(v, dict) and v.get("sku") is not None
                }
                for expected_v in norm_variants:
                    v_out = actual_variants.get(expected_v["sku"])
                    if v_out is None:
                        raise FastAPIError(
                            422,
                            "POST_WRITE_VERIFICATION_FAILED",
                            "Falta una variante esperada tras crear el producto.",
                        )
                    stock_obj = v_out.get("stock")
                    if isinstance(stock_obj, dict) and stock_obj.get("quantity") is not None:
                        actual_stock = int(stock_obj["quantity"])
                    elif v_out.get("stock_on_hand") is not None:
                        actual_stock = int(v_out["stock_on_hand"])
                    else:
                        actual_stock = 0
                    if actual_stock != int(expected_v["initial_stock"]):
                        raise FastAPIError(
                            422,
                            "POST_WRITE_VERIFICATION_FAILED",
                            "El stock inicial guardado no coincide con el solicitado.",
                        )
                    if publication_status == "published" and v_out.get("publication_status") != "published":
                        raise FastAPIError(
                            422,
                            "POST_WRITE_VERIFICATION_FAILED",
                            "Una variante no quedó publicada como se solicitó.",
                        )
                if image_base64 and not (detail.get("images") or []):
                    raise FastAPIError(
                        422,
                        "POST_WRITE_VERIFICATION_FAILED",
                        "La foto del producto no quedó asociada tras la creación.",
                    )

            async def _do_complete() -> dict[str, Any]:
                resolved_cat_id: str | None = None
                resolved_cat_name = category_name
                if category_id is not None and str(category_id).strip():
                    raw_cat = str(category_id).strip()
                    try:
                        resolved_cat_id = str(uuid.UUID(raw_cat))
                    except ValueError:
                        resolved_cat_id = None
                        if not resolved_cat_name:
                            resolved_cat_name = raw_cat

                initial_pub_status = "draft" if (image_base64 and publication_status == "published") else publication_status
                create_payload: dict[str, Any] = {
                    "category_id": resolved_cat_id,
                    "category_name": resolved_cat_name,
                    "category_slug": category_slug,
                    "sku": sku,
                    "name": name,
                    "slug": slug,
                    "description": description,
                    "amount_pab": norm_amount,
                    "compare_at_pab": norm_compare,
                    "variants": norm_variants,
                    "publication_status": initial_pub_status,
                    "idempotency_key": idempotency_key,
                }
                created = await api_client.create_complete_product(
                    bearer_token=token,
                    payload=create_payload,
                    request_id=req_id,
                )
                product_id_str = str(created["id"])
                try:
                    if image_base64 and filename and content_type:
                        await api_client.attach_product_photo(
                            bearer_token=token,
                            product_id=product_id_str,
                            image_base64=image_base64,
                            filename=filename,
                            content_type=content_type,
                            is_primary=True,
                            display_order=0,
                            request_id=req_id,
                        )
                        if publication_status == "published":
                            await api_client.set_product_publication_status(
                                bearer_token=token,
                                product_id=product_id_str,
                                publication_status="published",
                                request_id=req_id,
                            )
                    detail = await api_client.get_product_detail(
                        bearer_token=token,
                        product_id=product_id_str,
                        request_id=req_id,
                    )
                    _verify_complete_product_detail(detail)
                    return detail
                except Exception:
                    # Compensación segura: si falla la subida de foto, publicación o verificación
                    # tras crear el producto, archivarlo para no dejar un producto incompleto activo o publicado.
                    try:
                        await api_client.set_product_publication_status(
                            bearer_token=token,
                            product_id=product_id_str,
                            publication_status="archived",
                            request_id=req_id,
                        )
                    except Exception:
                        pass
                    raise

            return await _execute_idempotent_write(
                actor_user_id=user_id,
                action="create_complete_product",
                idempotency_key=idempotency_key,
                scoped_payload=scoped_payload,
                request_id=req_id,
                fn=_do_complete,
            )
        except SecurityError as exc:
            return _format_error(exc.code, exc.message)
        except FastAPIError as exc:
            return _format_error(exc.code, exc.message, exc.details)

    # -----------------------------------------------------------------------
    # ASGI transport wrapper with Bearer auth + X-Actor-Assertion context
    # -----------------------------------------------------------------------

    async def health(_request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def request_superadmin_activation_endpoint(request: Request) -> Response:
        req_id = _current_request_id.get() or request.headers.get("X-Request-ID")
        try:
            actor = verify_actor_assertion(
                request.headers.get("X-Actor-Assertion"),
                cfg.mcp_actor_assertion_secret,
            )
            data = await api_client.request_superadmin_activation(
                actor.telegram_user_id,
                actor_jti=actor.jti,
                actor_expires_at=actor.expires_at.isoformat(),
                request_id=req_id,
            )
            return JSONResponse(data, status_code=201)
        except SecurityError as exc:
            return JSONResponse(
                _format_error(exc.code, exc.message),
                status_code=exc.status_code,
            )
        except FastAPIError as exc:
            return JSONResponse(
                _format_error(exc.code, exc.message, exc.details),
                status_code=exc.status_code,
            )

    mcp_http_app = mcp.streamable_http_app()

    class MCPAuthMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: Any) -> Response:
            if request.url.path == "/health":
                return await call_next(request)
            req_id = request.headers.get("X-Request-ID") or f"mcp-{uuid.uuid4().hex[:12]}"
            try:
                verify_bearer_token(
                    request.headers.get("Authorization"),
                    cfg.hermes_mcp_shared_secret,
                )
            except SecurityError as exc:
                await api_client.emit_service_log(
                    source="mcp",
                    level="WARNING",
                    event_type="mcp_auth_rejected",
                    message=f"Rechazo de autenticación MCP: {exc.code}",
                    request_id=req_id,
                    details={"path": request.url.path, "code": exc.code},
                )
                return JSONResponse(
                    _format_error(exc.code, exc.message),
                    status_code=exc.status_code,
                )

            actor_token = _current_actor_header.set(request.headers.get("X-Actor-Assertion"))
            req_id_token = _current_request_id.set(req_id)
            try:
                response = await call_next(request)
                await api_client.emit_service_log(
                    source="hermes",
                    level="WARNING" if response.status_code >= 400 else "INFO",
                    event_type="hermes_mcp_request",
                    message=f"Solicitud Hermes -> MCP {request.method} {request.url.path} (HTTP {response.status_code})",
                    request_id=req_id,
                    details={
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": response.status_code,
                    },
                )
                return response
            finally:
                _current_actor_header.reset(actor_token)
                _current_request_id.reset(req_id_token)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            yield

    app = Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route(
                "/internal/superadmin-activation/request",
                request_superadmin_activation_endpoint,
                methods=["POST"],
            ),
            Mount("/", app=mcp_http_app),
        ],
        lifespan=lifespan,
    )
    app.add_middleware(MCPAuthMiddleware)
    return app

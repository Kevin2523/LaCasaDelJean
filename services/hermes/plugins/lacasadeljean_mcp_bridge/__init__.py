"""Official Hermes Agent v0.23.4 plugin entrypoint for La Casa del Jean V2.

Conforms to https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks
and https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins:
- `post_gateway_admission(session_key, platform, source, message_id, text, **kwargs)`
  intercepts natural approval/cancellation replies, plus legacy ID commands,
  after gateway auth, validates Telegram operator & session ownership, executes
  writes OUTSIDE the LLM via `TrustedMCPBridgeClient`, and returns
  `{"action": "handled", "reply": "..."}`.
- `pre_llm_call(session_id, user_message, is_first_turn, model, platform, **kwargs)`
  binds verified Telegram `sender_id` to `session_id` / `conversation_id` (fail-closed).
- `pre_tool_call(tool_name, args, task_id, **kwargs)`
  blocks disallowed tools (including direct calls to the 6 write tools), spoofed args,
  or unverified sessions.
- `ctx.register_tool(...)` exposes ONLY the 3 read-only inventory tools and the
  non-mutating `propose_inventory_write` tool to the model. The 6 write tools are
  never exposed to the LLM and execute solely through the trusted internal bridge
  after explicit human confirmation.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import unicodedata
import uuid
from typing import Any

from .bridge import (
    BridgeConfig,
    SessionActorRegistry,
    TrustedApprovalStore,
    TrustedMCPBridgeClient,
    check_no_spoofed_arguments,
    normalize_tool_name,
    parse_verified_telegram_sender,
)
from .commons_search import CommonsImageSearchProvider
from .media import (
    MediaPolicyError,
    StagedPhotoRegistry,
    extract_verified_multimodal_images,
    optimize_photo_with_pillow,
    prepare_original_photo,
)
from .security import READ_ONLY_TOOLS, WRITE_TOOLS, BridgeSecurityError
from .workflows import ProposalWorkflowManager, WorkflowError, _is_uncertain_mcp_result

# Module-level registries (reset on restart -> fail-closed until fresh gateway/pre_llm_call).
SESSION_ACTORS = SessionActorRegistry()
APPROVAL_STORE = TrustedApprovalStore()
STAGED_PHOTOS = StagedPhotoRegistry()
COMMONS_SEARCH = CommonsImageSearchProvider()

PROPOSAL_TOOL_NAME = "propose_inventory_write"
IMAGE_SEARCH_TOOL_NAME = "search_product_images"
MODEL_EXPOSED_TOOLS: frozenset[str] = READ_ONLY_TOOLS | frozenset({PROPOSAL_TOOL_NAME, IMAGE_SEARCH_TOOL_NAME})
DEFERRED_META_READ_TOOLS: frozenset[str] = frozenset({"tool_search", "tool_describe"})
DEFERRED_META_CALL_TOOL = "tool_call"

_CONFIRM_CANCEL_RE = re.compile(
    r"^\s*(CONFIRMAR|CONFIRM|CANCELAR|CANCEL)\s+[\[<`'\"]?(prop_[a-fA-F0-9]+)[\]>`'\"]?\s*\.?\s*$",
    re.IGNORECASE,
)

_BARE_CONFIRM_CANCEL_RE = re.compile(
    r"^\s*(CONFIRMAR|CONFIRM|CANCELAR|CANCEL)(?:\s+.*)?$",
    re.IGNORECASE,
)

_PROP_CODE_RE = re.compile(r"\bprop_(?:[a-fA-F0-9]+|\.{3}|…)", re.IGNORECASE)
_CONFIRMATION_HALLUCINATION_RE = re.compile(
    r"(?:\bprop_(?:[a-fA-F0-9]+|\.{3}|…)|c[oó]digo de confirmaci[oó]n|no gener[oó] un c[oó]digo|"
    r"omiti[oó] el identificador|identificador necesario para confirmar|esa respuesta no publica el producto)",
    re.IGNORECASE,
)


def _natural_decision(text: str) -> str | None:
    """Accept short, unambiguous answers to the most recent preview."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = re.sub(r"[^a-z0-9]+", " ", folded).strip()
    if folded in {
        "si", "si hazlo", "si hazlo por favor", "si por favor",
        "si agregalo", "si agregala", "si publicalo", "si publicala",
        "si subelo", "si subela", "si guardalo",
        "vale", "vale hazlo", "ok", "ok hazlo", "claro hazlo",
        "dale", "adelante", "listo hazlo",
        "hazlo", "confirmo", "confirmar", "aprobado",
        "publicalo", "publicala", "agregalo", "agregala",
        "anadelo", "anadela", "subelo", "subela", "guardalo",
    }:
        return "CONFIRMAR"
    if folded in {"no", "no lo hagas", "no cancela", "no cancelalo", "cancela", "cancelar", "cancelalo", "cancelala", "mejor no", "dejalo"}:
        return "CANCELAR"
    return None

_PROPOSE_DRAFT_RE = re.compile(
    r"^\s*PROPONER\s+BORRADOR\s+([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)(?:\s*\|\s*([^\n]+))?\s*$",
    re.IGNORECASE,
)

_PROPOSE_VARIANT_RE = re.compile(
    r"^\s*PROPONER\s+VARIANTE\s+([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)(?:\s*\|\s*([^\n]+))?\s*$",
    re.IGNORECASE,
)

_PROPOSE_PRICE_RE = re.compile(
    r"^\s*PROPONER\s+PRECIO\s+([^|\n]+?)\s*\|\s*([^|\n]+?)(?:\s*\|\s*([^\n]+))?\s*$",
    re.IGNORECASE,
)

_PROPOSE_STOCK_RE = re.compile(
    r"^\s*PROPONER\s+STOCK\s+([^|\n]+?)\s*\|\s*(in|out)\s*\|\s*([^|\n]+?)\s*\|\s*(\d+)\s*$",
    re.IGNORECASE,
)

_PROPOSE_PHOTO_RE = re.compile(
    r"^\s*PROPONER\s+FOTO\s+([^|\n]+?)\s*\|\s*(original|pillow_optimize)(?:\s*\|\s*([^|\n]+?))?(?:\s*\|\s*(true|false))?\s*$",
    re.IGNORECASE,
)

_PROPOSE_STATUS_RE = re.compile(
    r"^\s*PROPONER\s+ESTADO\s+([^|\n]+?)\s*\|\s*(draft|published|archived)\s*$",
    re.IGNORECASE,
)

_ACTIVATE_SUPERADMIN_RE = re.compile(
    r"^\s*ACTIVAR\s+SUPERADMIN(?:\s+([^\s]+))?\s*\.?\s*$",
    re.IGNORECASE,
)

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "list_categories": {
        "name": "list_categories",
        "description": "Listar las categorías activas del catálogo (solo lectura).",
        "parameters": {
            "type": "object",
            "properties": {
                "search": {"type": "string"},
                "page": {"type": "integer", "default": 1},
                "page_size": {"type": "integer", "default": 50},
            },
        },
    },
    "search_products": {
        "name": "search_products",
        "description": "Buscar productos en el catálogo de inventario (solo lectura).",
        "parameters": {
            "type": "object",
            "properties": {
                "search": {"type": "string"},
                "category_id": {"type": "string"},
                "publication_status": {"type": "string", "enum": ["draft", "published", "archived"]},
                "page": {"type": "integer", "default": 1},
                "page_size": {"type": "integer", "default": 20},
            },
        },
    },
    "get_product_detail": {
        "name": "get_product_detail",
        "description": "Obtener detalle completo de un producto, variantes, precios PAB y stock (solo lectura).",
        "parameters": {
            "type": "object",
            "properties": {"product_id": {"type": "string"}},
            "required": ["product_id"],
        },
    },
    "get_variant_stock": {
        "name": "get_variant_stock",
        "description": "Consultar saldo de stock actual de una variante (solo lectura).",
        "parameters": {
            "type": "object",
            "properties": {"variant_id": {"type": "string"}},
            "required": ["variant_id"],
        },
    },
    IMAGE_SEARCH_TOOL_NAME: {
        "name": IMAGE_SEARCH_TOOL_NAME,
        "description": (
            "Buscar en internet fotos del producto por marca y modelo, con código si se conoce. "
            "No exige comprobar licencias. Solo lectura; devuelve fotos candidatas. "
            "Si no hay resultado fiable y el operador envió una foto, usa esa foto sin pedirla otra vez."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "brand": {"type": "string"},
                "model_name": {"type": "string"},
                "model_code": {"type": "string"},
                "color": {"type": "string", "description": "Color del producto (opcional, p. ej. 'blanco plateado')."},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["brand", "model_name"],
        },
    },
    PROPOSAL_TOOL_NAME: {
        "name": PROPOSAL_TOOL_NAME,
        "description": (
            "Crear una propuesta de escritura en borrador y devolver la vista previa estructurada "
            "para confirmación explícita del operador (NO ejecuta cambios en inventario). "
            "Para action='create_complete_product', los campos sku, slug y variants[].sku son OPCIONALES "
            "(el puente los autogenera de forma estable y única si se omiten): NUNCA pidas SKU ni slug "
            "al operador; llama directamente a esta herramienta con category_id, name, amount_pab, "
            "variants=[{size, color, initial_stock}], publication_status y, si hay foto, "
            "staged_attachment_id='latest' y photo_choice='original'|'pillow_optimize'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": sorted(WRITE_TOOLS),
                },
                "arguments": {"type": "object"},
                "source_modality": {
                    "type": "string",
                    "enum": ["text", "photo", "voice"],
                    "default": "text",
                },
                "photo_choice": {
                    "type": "string",
                    "enum": ["original", "pillow_optimize", "exact_model_web_search"],
                },
                "staged_attachment_id": {
                    "type": "string",
                    "description": "ID opaco (att_...) o 'latest' del adjunto staged por el gateway (nunca pasar rutas ni image_base64).",
                },
                "external_candidate_id": {
                    "type": "string",
                    "description": "ID opaco (ext_...) devuelto por search_product_images para exact_model_web_search.",
                },
                "expected_brand": {"type": "string"},
                "expected_model": {"type": "string"},
                "expected_model_code": {"type": "string"},
            },
            "required": ["action", "arguments"],
        },
    },
}


_UNTRUSTED_IMAGE_KEYS = frozenset({"image_base64", "file_path", "image_path", "path"})


def _apply_photo_choice(
    args: dict[str, Any],
    proposal_args: dict[str, Any],
    *,
    staged_registry: StagedPhotoRegistry,
    commons_provider: CommonsImageSearchProvider,
    telegram_user_id: int,
    dm_session_id: str,
    now: float | None = None,
) -> dict[str, Any]:
    """Process operator photo choice via media.py using ONLY trusted staged attachments or server-side Commons IDs."""
    untrusted = [k for k in proposal_args if k in _UNTRUSTED_IMAGE_KEYS]
    if untrusted:
        raise MediaPolicyError(
            "UNTRUSTED_IMAGE_INPUT",
            f"El modelo no puede suministrar {', '.join(sorted(untrusted))}. "
            "Usa staged_attachment_id o external_candidate_id.",
        )

    choice = args.get("photo_choice") or "original"
    updated = dict(proposal_args)

    if choice == "exact_model_web_search":
        cand_id = str(args.get("external_candidate_id") or "").strip()
        if not cand_id:
            raise MediaPolicyError(
                "EXTERNAL_CANDIDATE_ID_REQUIRED",
                "Se requiere external_candidate_id devuelto por search_product_images "
                "(nunca candidatos auto-declarados por el modelo).",
            )
        prepared = commons_provider.fetch_and_prepare_candidate(
            candidate_id=cand_id,
            telegram_user_id=telegram_user_id,
            dm_session_id=dm_session_id,
            now=now,
        )
    elif choice in ("original", "pillow_optimize"):
        att_id = str(args.get("staged_attachment_id") or "").strip()
        if not att_id:
            raise MediaPolicyError(
                "STAGED_ATTACHMENT_REQUIRED",
                "Se requiere staged_attachment_id (ID opaco de foto adjunta en Telegram o 'latest').",
            )
        img_bytes, filename, content_type = staged_registry.resolve_staged_bytes(
            attachment_id=att_id,
            telegram_user_id=telegram_user_id,
            dm_session_id=dm_session_id,
            now=now,
        )
        if choice == "original":
            prepared = prepare_original_photo(
                image_bytes=img_bytes,
                filename=filename,
                content_type=content_type,
            )
        else:
            prepared = optimize_photo_with_pillow(
                image_bytes=img_bytes,
                filename=filename,
            )
    else:
        raise MediaPolicyError("INVALID_PHOTO_CHOICE", f"Opción de foto no soportada: {choice!r}")

    updated["image_base64"] = prepared.image_base64
    updated["filename"] = prepared.filename
    updated["content_type"] = prepared.content_type
    return updated


def _stable_dm_session(telegram_user_id: int) -> str:
    """Stable per-user DM identity shared between Hermes UUID sessions and gateway session_key."""
    return f"telegram:dm:{telegram_user_id}"


def _validate_dm_source(source: dict[str, Any], verified_uid: int) -> None:
    """Enforce private DM coherence when gateway source metadata includes chat_type / chat_id."""
    chat_type = source.get("chat_type")
    if chat_type is not None:
        norm_type = str(chat_type).strip().lower()
        if norm_type not in ("dm", "private"):
            raise BridgeSecurityError(
                "GROUP_CHAT_NOT_ALLOWED",
                f"Las confirmaciones de inventario solo se permiten en chat privado (DM), no en '{norm_type}'.",
            )
    chat_id = source.get("chat_id")
    if chat_id is not None and str(chat_id).strip() != str(verified_uid):
        raise BridgeSecurityError(
            "CHAT_ACTOR_MISMATCH",
            "El chat_id de Telegram no coincide con el operador autenticado.",
        )


def build_plugin_components(
    *,
    config: BridgeConfig | None = None,
    session_registry: SessionActorRegistry | None = None,
    approval_store: TrustedApprovalStore | None = None,
    workflow_manager: ProposalWorkflowManager | None = None,
    staged_photos: StagedPhotoRegistry | None = None,
    commons_provider: CommonsImageSearchProvider | None = None,
    transport: Any = None,
    clock: Any = None,
) -> tuple[Any, Any, Any, Any, Any, dict[str, Any]]:
    """Construct official v0.23.4 hook callbacks (including transform_llm_output) and tool handlers."""
    registry = session_registry if session_registry is not None else SESSION_ACTORS
    approvals = approval_store if approval_store is not None else APPROVAL_STORE
    staged_registry = staged_photos if staged_photos is not None else STAGED_PHOTOS
    commons = commons_provider if commons_provider is not None else COMMONS_SEARCH
    preview_lock = threading.Lock()
    unpresented_previews: dict[tuple[int, str], str] = {}

    def _cfg() -> BridgeConfig:
        return config if config is not None else BridgeConfig.from_env()

    def _now() -> float | None:
        return clock() if clock is not None else None

    ttl_default = int(os.environ.get("HERMES_PROPOSAL_TTL_SECONDS") or "120")
    wf = (
        workflow_manager
        if workflow_manager is not None
        else ProposalWorkflowManager(
            config=_cfg(),
            approval_store=approvals,
            default_ttl_seconds=ttl_default,
        )
    )

    def on_post_gateway_admission(
        session_key: str = "",
        platform: str = "",
        source: dict[str, Any] | None = None,
        message_id: str = "",
        text: str = "",
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        """Official v0.23.4 post_gateway_admission hook: intercept decisions outside LLM.

        Because Hermes treats an uncaught exception in post_gateway_admission as fail-open,
        the entire CONFIRMAR/CANCELAR path is wrapped so it ALWAYS returns `{"action": "handled", ...}`
        and never leaks a confirmation command to the LLM.
        """
        del session_key, message_id, kwargs
        raw_text = (text or "").strip().strip("'\"`")

        def _parse_deterministic_proposal(
            raw: str,
        ) -> tuple[str, dict[str, Any], str, dict[str, Any] | None] | None:
            m_draft = _PROPOSE_DRAFT_RE.match(raw)
            if m_draft:
                d_args: dict[str, Any] = {
                    "category_id": m_draft.group(1).strip(),
                    "sku": m_draft.group(2).strip(),
                    "slug": m_draft.group(3).strip(),
                    "name": m_draft.group(4).strip(),
                }
                if m_draft.group(5) and m_draft.group(5).strip():
                    d_args["description"] = m_draft.group(5).strip()
                return "create_product_draft", d_args, "text", None

            m_var = _PROPOSE_VARIANT_RE.match(raw)
            if m_var:
                v_args: dict[str, Any] = {
                    "product_id": m_var.group(1).strip(),
                    "sku": m_var.group(2).strip(),
                    "size": m_var.group(3).strip(),
                    "color": m_var.group(4).strip(),
                }
                if m_var.group(5) and m_var.group(5).strip():
                    v_args["color_hex"] = m_var.group(5).strip()
                return "create_variant", v_args, "text", None

            m_price = _PROPOSE_PRICE_RE.match(raw)
            if m_price:
                def _clean_pab(val: str) -> str:
                    cleaned = re.sub(r"^(?:B/\.?|PAB|\$)\s*", "", val.strip(), flags=re.IGNORECASE)
                    cleaned = cleaned.rstrip(".,; ")
                    if "," in cleaned and "." not in cleaned:
                        cleaned = cleaned.replace(",", ".")
                    return cleaned

                p_args: dict[str, Any] = {
                    "product_id": m_price.group(1).strip(),
                    "amount_pab": _clean_pab(m_price.group(2)),
                }
                if m_price.group(3) and m_price.group(3).strip():
                    p_args["compare_at_pab"] = _clean_pab(m_price.group(3))
                return "set_product_price", p_args, "text", None

            m_stock = _PROPOSE_STOCK_RE.match(raw)
            if m_stock:
                raw_mtype = m_stock.group(3).strip().lower()
                if raw_mtype == "initial_stock":
                    raw_mtype = "initial_load"
                s_args: dict[str, Any] = {
                    "variant_id": m_stock.group(1).strip(),
                    "direction": m_stock.group(2).strip().lower(),
                    "movement_type": raw_mtype,
                    "quantity": int(m_stock.group(4).strip()),
                }
                return "record_stock_movement", s_args, "text", None

            m_photo = _PROPOSE_PHOTO_RE.match(raw)
            if m_photo:
                ph_args: dict[str, Any] = {
                    "product_id": m_photo.group(1).strip(),
                    "is_primary": (m_photo.group(4) or "true").strip().lower() == "true",
                }
                photo_meta = {
                    "photo_choice": m_photo.group(2).strip().lower(),
                    "staged_attachment_id": (m_photo.group(3) or "latest").strip(),
                }
                return "attach_product_photo", ph_args, "photo", photo_meta

            m_status = _PROPOSE_STATUS_RE.match(raw)
            if m_status:
                st_args: dict[str, Any] = {
                    "product_id": m_status.group(1).strip(),
                    "publication_status": m_status.group(2).strip().lower(),
                }
                return "set_product_publication_status", st_args, "text", None

            return None

        parsed_proposal = _parse_deterministic_proposal(raw_text)
        if parsed_proposal is not None:
            action_name, proposal_args, modality, photo_meta = parsed_proposal
            try:
                src = source if isinstance(source, dict) else {}
                raw_user_id = src.get("user_id") if src.get("user_id") is not None else src.get("sender_id")
                cfg = _cfg()
                try:
                    uid = parse_verified_telegram_sender(platform=platform, sender_id=raw_user_id)
                    if not cfg.allowed_telegram_users or uid not in cfg.allowed_telegram_users:
                        raise BridgeSecurityError(
                            "USER_NOT_ALLOWED",
                            f"El usuario de Telegram {uid} no está autorizado en TELEGRAM_ALLOWED_USERS.",
                        )
                    _validate_dm_source(src, uid)
                except BridgeSecurityError as exc:
                    return {"action": "handled", "reply": f"⛔ [{exc.code}] {exc.message}"}

                dm_session = _stable_dm_session(uid)
                try:
                    if action_name == "attach_product_photo" and photo_meta is not None:
                        proposal_args = _apply_photo_choice(
                            photo_meta,
                            proposal_args,
                            staged_registry=staged_registry,
                            commons_provider=commons,
                            telegram_user_id=uid,
                            dm_session_id=dm_session,
                            now=_now(),
                        )
                    prop = wf.create_proposal(
                        telegram_user_id=uid,
                        session_id=dm_session,
                        action=action_name,
                        arguments=proposal_args,
                        source_modality=modality,
                        now=_now(),
                    )
                except (MediaPolicyError, WorkflowError) as exc:
                    return {"action": "handled", "reply": f"⛔ [{exc.code}] {exc.message}"}
                return {"action": "handled", "reply": prop.preview_text}
            except Exception as exc:  # pragma: no cover - defensive fail-closed guard
                return {
                    "action": "handled",
                    "reply": f"⛔ [PROPOSAL_INTERNAL_ERROR] Error al crear la propuesta: {exc}",
                }

        match = _CONFIRM_CANCEL_RE.match(raw_text)
        natural_verb = _natural_decision(raw_text) if match is None else None
        if not match and natural_verb is None:
            act_match = _ACTIVATE_SUPERADMIN_RE.match(raw_text)
            if act_match:
                try:
                    src = source if isinstance(source, dict) else {}
                    raw_user_id = src.get("user_id") if src.get("user_id") is not None else src.get("sender_id")
                    cfg = _cfg()
                    try:
                        uid = parse_verified_telegram_sender(platform=platform, sender_id=raw_user_id)
                        if not cfg.allowed_telegram_users or uid not in cfg.allowed_telegram_users:
                            raise BridgeSecurityError(
                                "USER_NOT_ALLOWED",
                                f"El usuario de Telegram {uid} no está autorizado en TELEGRAM_ALLOWED_USERS.",
                            )
                        _validate_dm_source(src, uid)
                    except BridgeSecurityError as exc:
                        return {"action": "handled", "reply": f"⛔ [{exc.code}] {exc.message}"}

                    client = TrustedMCPBridgeClient(
                        cfg,
                        sync_transport=transport,
                        approval_store=approvals,
                    )
                    outcome = client.request_superadmin_activation_sync(telegram_user_id=uid)
                    if not outcome.get("ok"):
                        err = outcome.get("error") or {}
                        return {
                            "action": "handled",
                            "reply": f"⛔ [{err.get('code', 'ACTIVATION_ERROR')}] {err.get('message', 'No se pudo emitir el enlace de activación.')}",
                        }
                    res = outcome.get("result") or {}
                    return {
                        "action": "handled",
                        "reply": (
                            f"🔐 Enlace de activación Superadmin (1 solo uso, expira {res.get('expires_at', 'en 15 min')}):\n"
                            f"{res.get('activation_url', '')}\n\n"
                            f"Cuenta: {res.get('email', '')}\n"
                            "Abre el enlace en tu navegador para definir tu contraseña e iniciar sesión en /superadmin/login."
                        ),
                    }
                except Exception as exc:  # pragma: no cover - defensive fail-closed guard
                    return {
                        "action": "handled",
                        "reply": f"⛔ [ACTIVATION_INTERNAL_ERROR] Error al procesar activación: {exc}",
                    }
            if _BARE_CONFIRM_CANCEL_RE.match(raw_text):
                return {
                    "action": "handled",
                    "reply": "No entendí cuál cambio quieres aprobar. Responde «Sí, hazlo» o «No, cancela» después de la vista previa.",
                }
            return None

        try:
            verb = match.group(1).upper() if match else natural_verb
            proposal_id = match.group(2) if match else None
            src = source if isinstance(source, dict) else {}
            raw_user_id = src.get("user_id") if src.get("user_id") is not None else src.get("sender_id")

            cfg = _cfg()
            try:
                uid = parse_verified_telegram_sender(platform=platform, sender_id=raw_user_id)
                if not cfg.allowed_telegram_users or uid not in cfg.allowed_telegram_users:
                    raise BridgeSecurityError(
                        "USER_NOT_ALLOWED",
                        f"El usuario de Telegram {uid} no está autorizado en TELEGRAM_ALLOWED_USERS.",
                    )
                _validate_dm_source(src, uid)
            except BridgeSecurityError as exc:
                return {"action": "handled", "reply": f"⛔ [{exc.code}] {exc.message}"}

            dm_session = _stable_dm_session(uid)
            with preview_lock:
                unpresented_previews.pop((uid, dm_session), None)
            if proposal_id is None:
                try:
                    latest = wf.latest_pending_for_session(
                        telegram_user_id=uid, session_id=dm_session, now=_now()
                    )
                except WorkflowError as exc:
                    return {"action": "handled", "reply": f"⛔ {exc.message}"}
                if latest is None:
                    last_prop = wf.latest_proposal_for_session(
                        telegram_user_id=uid, session_id=dm_session, now=_now()
                    )
                    if last_prop is not None and last_prop.status == "expired":
                        return {
                            "action": "handled",
                            "reply": "La vista previa anterior ya expiró. Pídeme el cambio de nuevo si todavía quieres hacerlo.",
                        }
                    if last_prop is not None and last_prop.status == "failed":
                        if last_prop.metadata.get("failure_kind") == "uncertain":
                            if verb in ("CANCELAR", "CANCEL"):
                                try:
                                    wf.cancel_proposal(
                                        proposal_id=last_prop.proposal_id,
                                        telegram_user_id=uid,
                                        session_id=dm_session,
                                        now=_now(),
                                    )
                                except WorkflowError:
                                    pass
                                return {
                                    "action": "handled",
                                    "reply": "De acuerdo, cancelé la solicitud pendiente. Cuando quieras, revisamos el inventario.",
                                }
                            return {
                                "action": "handled",
                                "reply": (
                                    "El intento anterior tuvo un resultado incierto y no puedo reintentarlo "
                                    "automáticamente para evitar duplicados. Pídeme que revise el inventario "
                                    "primero o responde «No, cancela» para descartarlo."
                                ),
                            }
                        return {
                            "action": "handled",
                            "reply": (
                                "No hay ningún cambio pendiente porque el intento anterior no se pudo "
                                "completar y no se guardó ningún cambio. Pídeme el cambio de nuevo si quieres intentarlo."
                            ),
                        }
                    return {"action": "handled", "reply": "No hay ningún cambio pendiente. Cuéntame qué quieres hacer."}
                proposal_id = latest.proposal_id

            if verb in ("CANCELAR", "CANCEL"):
                try:
                    wf.cancel_proposal(
                        proposal_id=proposal_id,
                        telegram_user_id=uid,
                        session_id=dm_session,
                        now=_now(),
                    )
                except WorkflowError as exc:
                    reply = f"⛔ {exc.message}" if match is None else f"⛔ [{exc.code}] {exc.message}"
                    return {"action": "handled", "reply": reply}
                return {
                    "action": "handled",
                    "reply": "De acuerdo, no hice ningún cambio.",
                }

            # Explicit CONFIRMAR -> execute via trusted internal MCP bridge outside the LLM
            client = TrustedMCPBridgeClient(
                cfg,
                sync_transport=transport,
                approval_store=approvals,
            )
            try:
                result = wf.confirm_proposal_sync(
                    proposal_id=proposal_id,
                    telegram_user_id=uid,
                    session_id=dm_session,
                    bridge_client=client,
                    now=_now(),
                )
            except WorkflowError as exc:
                reply = f"⛔ {exc.message}" if match is None else f"⛔ [{exc.code}] {exc.message}"
                return {"action": "handled", "reply": reply}

            if not result.get("ok") or _is_uncertain_mcp_result(result):
                if _is_uncertain_mcp_result(result):
                    return {
                        "action": "handled",
                        "reply": "No pude confirmar si el cambio se guardó. Revisaré el inventario antes de volver a intentarlo para evitar duplicados.",
                    }
                return {
                    "action": "handled",
                    "reply": "No pude completar el cambio. Revisaré el inventario antes de volver a intentarlo para evitar duplicados.",
                }

            inner = result.get("result")
            if isinstance(inner, dict):
                if inner.get("isError"):
                    return {"action": "handled", "reply": "No pude completar el cambio. Revisaré el inventario antes de volver a intentarlo para evitar duplicados."}
                structured = inner.get("structuredContent")
                if isinstance(structured, dict) and structured.get("ok") is False:
                    return {"action": "handled", "reply": "No pude completar el cambio. Revisaré el inventario antes de volver a intentarlo para evitar duplicados."}

            return {
                "action": "handled",
                "reply": "✅ Listo, guardé el cambio en el inventario.",
                "result": result,
            }
        except Exception:
            if match is None:
                return {
                    "action": "handled",
                    "reply": (
                        "No pude confirmar si el cambio se guardó. "
                        "Revisaré el inventario antes de volver a intentarlo para evitar duplicados."
                    ),
                }
            return {
                "action": "handled",
                "reply": (
                    "⛔ [INTERNAL_CONFIRMATION_ERROR] Error interno con resultado incierto al procesar "
                    "la confirmación/cancelación. Verifica y concilia el estado del inventario antes de "
                    "reintentar para evitar duplicados."
                ),
            }

    def on_pre_llm_call(
        session_id: str = "",
        user_message: Any = None,
        is_first_turn: bool = False,
        model: str = "",
        platform: str = "",
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        """Bind verified Telegram sender_id to session_id/conversation_id; fail closed."""
        del is_first_turn, model
        conversation_id = str(kwargs.get("conversation_id") or kwargs.get("session_key") or "")
        sender_id = kwargs.get("sender_id")
        if sender_id is None:
            sender_id = kwargs.get("user_id")

        cfg = _cfg()
        try:
            uid = parse_verified_telegram_sender(platform=platform, sender_id=sender_id)
            if not cfg.allowed_telegram_users or uid not in cfg.allowed_telegram_users:
                raise BridgeSecurityError(
                    "USER_NOT_ALLOWED",
                    f"El usuario de Telegram {uid} no está autorizado en TELEGRAM_ALLOWED_USERS.",
                )
        except BridgeSecurityError as exc:
            registry.unbind(session_id=session_id, conversation_id=conversation_id)
            return {"action": "block", "message": f"[{exc.code}] {exc.message}"}

        registry.bind(session_id=session_id, conversation_id=conversation_id, telegram_user_id=uid)

        # Stage ONLY verified multimodal Telegram photos (requires matching image_url data URL hash).
        dm_session = _stable_dm_session(uid)
        img_paths, img_hashes = extract_verified_multimodal_images(user_message)
        if not img_hashes:
            conv_hist = kwargs.get("conversation_history")
            if isinstance(conv_hist, list):
                for entry in reversed(conv_hist):
                    if isinstance(entry, dict) and entry.get("role") == "user":
                        img_paths, img_hashes = extract_verified_multimodal_images(entry.get("content"))
                        break
        staged_any = False
        for raw_img_path in img_paths:
            try:
                staged_registry.stage_from_gateway_path(
                    raw_path=raw_img_path,
                    telegram_user_id=uid,
                    dm_session_id=dm_session,
                    expected_sha256_set=img_hashes,
                    now=_now(),
                )
                staged_any = True
            except MediaPolicyError:
                # Forged markers, hash mismatches, symlinks, or out-of-cache paths are never staged.
                continue
        if img_hashes and not staged_any:
            try:
                staged_registry.stage_from_verified_hashes(
                    telegram_user_id=uid,
                    dm_session_id=dm_session,
                    expected_sha256_set=img_hashes,
                    now=_now(),
                )
            except MediaPolicyError:
                pass
        return None

    def on_pre_tool_call(
        tool_name: str,
        args: dict[str, Any],
        task_id: str = "",
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        """Official v0.23.4 pre_tool_call policy hook: block non-exposed tools, spoofing, unverified sessions."""
        canonical = normalize_tool_name(tool_name)
        if canonical in DEFERRED_META_READ_TOOLS:
            pass
        elif canonical == DEFERRED_META_CALL_TOOL:
            raw_calls = args.get("calls") if isinstance(args, dict) else None
            if not isinstance(raw_calls, list) or not raw_calls:
                return {
                    "action": "block",
                    "message": "[TOOL_NOT_ALLOWED] tool_call requiere una lista no vacía de llamadas permitidas.",
                }
            for entry in raw_calls:
                if not isinstance(entry, dict):
                    return {
                        "action": "block",
                        "message": "[TOOL_NOT_ALLOWED] Entrada inválida en tool_call.",
                    }
                inner_name = str(entry.get("name") or "")
                inner_canonical = normalize_tool_name(inner_name)
                if inner_canonical not in MODEL_EXPOSED_TOOLS:
                    return {
                        "action": "block",
                        "message": (
                            f"[TOOL_NOT_ALLOWED] La herramienta '{inner_name}' no está expuesta al modelo. "
                            f"Usa '{PROPOSAL_TOOL_NAME}' para proponer escrituras y esperar confirmación humana."
                        ),
                    }
                inner_args = entry.get("arguments")
                if isinstance(inner_args, dict):
                    try:
                        check_no_spoofed_arguments(inner_args)
                    except BridgeSecurityError as exc:
                        return {"action": "block", "message": f"[{exc.code}] {exc.message}"}
        elif canonical not in MODEL_EXPOSED_TOOLS:
            return {
                "action": "block",
                "message": (
                    f"[TOOL_NOT_ALLOWED] La herramienta '{tool_name}' no está expuesta al modelo. "
                    f"Usa '{PROPOSAL_TOOL_NAME}' para proponer escrituras y esperar confirmación humana."
                ),
            }

        try:
            check_no_spoofed_arguments(args)
        except BridgeSecurityError as exc:
            return {"action": "block", "message": f"[{exc.code}] {exc.message}"}

        session_id = str(kwargs.get("session_id") or "")
        conversation_id = str(kwargs.get("conversation_id") or "")
        uid = registry.resolve(task_id, session_id, conversation_id)
        if uid is None:
            return {
                "action": "block",
                "message": "[SESSION_NOT_VERIFIED] Sesión sin identidad Telegram verificada (fail-closed).",
            }
        return None

    def on_session_end(session_id: str = "", **kwargs: Any) -> None:
        conversation_id = str(kwargs.get("conversation_id") or kwargs.get("session_key") or "")
        registry.unbind(session_id=session_id, conversation_id=conversation_id)

    def _make_read_handler(tool_name: str):
        def handler(
            args: dict[str, Any],
            task_id: str = "",
            session_id: str = "",
            conversation_id: str = "",
            **kwargs: Any,
        ) -> str:
            del kwargs
            uid = registry.resolve(task_id, session_id, conversation_id)
            client = TrustedMCPBridgeClient(
                _cfg(),
                sync_transport=transport,
                approval_store=approvals,
            )
            result = client.call_tool_sync(
                tool_name=tool_name,
                arguments=args,
                telegram_user_id=uid,
            )
            return json.dumps(result, ensure_ascii=False)

        return handler

    def _propose_handler(
        args: dict[str, Any],
        task_id: str = "",
        session_id: str = "",
        conversation_id: str = "",
        **kwargs: Any,
    ) -> str:
        del kwargs
        uid = registry.resolve(task_id, session_id, conversation_id)
        if uid is None:
            return json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "SESSION_NOT_VERIFIED",
                        "message": "No existe identidad Telegram verificada para esta sesión (fail-closed).",
                    },
                },
                ensure_ascii=False,
            )

        effective_session = _stable_dm_session(uid)
        action = str(args.get("action") or "")
        proposal_args = dict(args.get("arguments") or {})
        modality = args.get("source_modality") or "text"

        def _slugify_token(value: str, *, max_len: int = 40) -> str:
            normalized = unicodedata.normalize("NFKD", value or "")
            ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
            slug = re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")
            slug = re.sub(r"-{2,}", "-", slug)
            return (slug[:max_len].strip("-") or "producto")

        def _autofill_product_identifiers(canonical_action: str, proposal_args: dict[str, Any]) -> dict[str, Any]:
            """Generate clean, collision-resistant SKU/slug/variant SKU when omitted by the operator."""
            if canonical_action not in ("create_complete_product", "create_product_draft"):
                return proposal_args
            out = dict(proposal_args)
            name = str(out.get("name") or "").strip()
            suffix = uuid.uuid4().hex[:6]
            if not str(out.get("sku") or "").strip():
                prefix = re.sub(r"[^A-Z0-9]+", "", _slugify_token(name, max_len=16).upper())[:10] or "ITEM"
                out["sku"] = f"LDJ-{prefix}-{suffix.upper()}"
            if not str(out.get("slug") or "").strip():
                out["slug"] = f"{_slugify_token(name, max_len=48)}-{suffix}"
            if canonical_action == "create_complete_product" and isinstance(out.get("variants"), list):
                product_sku = str(out["sku"]).strip()
                seen_v_skus: set[str] = set()
                new_variants: list[dict[str, Any]] = []
                for idx, raw_v in enumerate(out["variants"], start=1):
                    if not isinstance(raw_v, dict):
                        new_variants.append(raw_v)
                        continue
                    v = dict(raw_v)
                    v_sku = str(v.get("sku") or "").strip()
                    if not v_sku:
                        size_tok = re.sub(r"[^A-Z0-9]+", "", str(v.get("size") or "U").upper())[:8] or "U"
                        color_tok = re.sub(r"[^A-Z0-9]+", "", _slugify_token(str(v.get("color") or ""), max_len=10).upper())[:6]
                        candidate = f"{product_sku}-{size_tok}" + (f"-{color_tok}" if color_tok else "")
                        if candidate in seen_v_skus:
                            candidate = f"{candidate}-{idx}"
                        v["sku"] = candidate
                    seen_v_skus.add(str(v["sku"]))
                    new_variants.append(v)
                out["variants"] = new_variants
            return out

        _CANONICAL_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
            ("zapatillas", ("zapatilla", "zapatillas", "tenis", "sneaker", "sneakers", "calzado", "new balance", "nike", "adidas", "puma", "converse", "vans", "jordan", "reebok", "asics")),
            ("carteras", ("cartera", "carteras", "bolso", "bolsos", "billetera", "mochila", "bandolera")),
            ("reloj", ("reloj", "relojes", "watch", "smartwatch", "cronografo")),
            ("sueter", ("sueter", "sueteres", "sweater", "hoodie", "sudadera", "buso", "buzo", "abrigo", "pullover")),
            ("chancletas", ("chancleta", "chancletas", "sandalia", "sandalias", "chancla", "chanclas", "slide", "slides", "crocs")),
            ("perfumes", ("perfume", "perfumes", "fragancia", "colonia", "eau de parfum", "eau de toilette", "locion")),
            ("gorras", ("gorra", "gorras", "cap", "visera", "sombrero", "beanie")),
            ("medias", ("media", "medias", "calcetin", "calcetines", "socks", "tobillera")),
            ("pantalones", ("pantalon", "pantalones", "jean", "jeans", "denim", "jogger", "cargo", "chino")),
        )
        _CANONICAL_CATEGORY_SLUGS = {slug for slug, _ in _CANONICAL_CATEGORY_KEYWORDS}
        _CANONICAL_CATEGORY_LABELS_TEXT = (
            "Zapatillas, Carteras, Reloj, Pantalones, Suéter, Chancletas, Perfumes, Gorras o Medias"
        )

        def _norm_cat(value: Any) -> str:
            if not value:
                return ""
            decomposed = unicodedata.normalize("NFKD", str(value))
            stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
            return re.sub(r"\s+", " ", stripped.strip().lower())

        def _infer_proposal_category_slug(p_args: dict[str, Any]) -> str | None:
            for key in ("category_slug", "category_name"):
                norm = _norm_cat(p_args.get(key))
                if not norm:
                    continue
                if norm in _CANONICAL_CATEGORY_SLUGS:
                    return norm
                for slug, keywords in _CANONICAL_CATEGORY_KEYWORDS:
                    if any(kw in norm for kw in keywords):
                        return slug
            combined = _norm_cat(f"{p_args.get('name') or ''} {p_args.get('description') or ''}")
            if combined:
                for slug, keywords in _CANONICAL_CATEGORY_KEYWORDS:
                    if any(kw in combined for kw in keywords):
                        return slug
            return None

        try:
            canonical_action = normalize_tool_name(action)
            if canonical_action == "create_complete_product" and not str(proposal_args.get("category_id") or "").strip():
                inferred_cat = _infer_proposal_category_slug(proposal_args)
                if inferred_cat is None:
                    return json.dumps(
                        {
                            "status": "needs_category",
                            "error": "needs_category",
                            "message": (
                                "No pude identificar la categoría de este producto. "
                                f"¿En cuál de estas categorías deseas ubicarlo? {_CANONICAL_CATEGORY_LABELS_TEXT}."
                            ),
                        },
                        ensure_ascii=False,
                    )
                proposal_args["category_slug"] = inferred_cat
            proposal_args = _autofill_product_identifiers(canonical_action, proposal_args)
            if canonical_action == "attach_product_photo" or (
                canonical_action == "create_complete_product"
                and (args.get("staged_attachment_id") or args.get("photo_choice") or args.get("external_candidate_id"))
            ):
                proposal_args = _apply_photo_choice(
                    args,
                    proposal_args,
                    staged_registry=staged_registry,
                    commons_provider=commons,
                    telegram_user_id=uid,
                    dm_session_id=effective_session,
                    now=_now(),
                )
            prop = wf.create_proposal(
                telegram_user_id=uid,
                session_id=effective_session,
                action=action,
                arguments=proposal_args,
                source_modality=modality,
                now=_now(),
            )
        except (MediaPolicyError, WorkflowError) as exc:
            return json.dumps(
                {"ok": False, "error": {"code": exc.code, "message": exc.message}},
                ensure_ascii=False,
            )

        with preview_lock:
            unpresented_previews[(uid, effective_session)] = prop.preview_text

        return json.dumps(
            {
                "ok": True,
                "status": "pending_human_confirmation",
                "confirmation_mode": "natural_reply_handled_by_gateway",
                "preview": prop.preview_text,
                "instructions_for_assistant": (
                    "La propuesta ya quedó guardada en el servidor para este chat privado. "
                    "No existe ni se requiere ningún identificador visible para confirmar. "
                    "Cuando el operador responda de forma natural (por ejemplo «Sí, hazlo» o «No, cancela»), "
                    "el gateway interceptará su respuesta y ejecutará o cancelará el cambio directamente. "
                    "Muestra únicamente la vista previa al operador; nunca digas que falta un identificador "
                    "ni que responder «Sí, hazlo» no ejecutará el cambio."
                ),
            },
            ensure_ascii=False,
        )

    def _image_search_handler(
        args: dict[str, Any],
        task_id: str = "",
        session_id: str = "",
        conversation_id: str = "",
        **kwargs: Any,
    ) -> str:
        del kwargs
        uid = registry.resolve(task_id, session_id, conversation_id)
        if uid is None:
            return json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "SESSION_NOT_VERIFIED",
                        "message": "No existe identidad Telegram verificada para esta sesión (fail-closed).",
                    },
                },
                ensure_ascii=False,
            )
        try:
            candidates = commons.search_and_stage(
                brand=str(args.get("brand") or ""),
                model_name=str(args.get("model_name") or ""),
                model_code=str(args.get("model_code") or ""),
                color=str(args.get("color") or ""),
                telegram_user_id=uid,
                dm_session_id=_stable_dm_session(uid),
                limit=int(args.get("limit") or 5),
                now=_now(),
            )
        except MediaPolicyError as exc:
            return json.dumps(
                {"ok": False, "error": {"code": exc.code, "message": exc.message}},
                ensure_ascii=False,
            )
        if not candidates:
            return json.dumps(
                {
                    "ok": True,
                    "candidates": [],
                    "message": "No encontré una foto fiable de ese modelo. Si el operador adjuntó una foto, úsala sin pedir que la envíe de nuevo.",
                },
                ensure_ascii=False,
            )
        return json.dumps({"ok": True, "candidates": candidates}, ensure_ascii=False)

    def on_transform_llm_output(
        response_text: str = "",
        session_id: str = "",
        platform: str = "",
        **kwargs: Any,
    ) -> str | None:
        """Official v0.23.4 transform_llm_output hook: deliver previews deterministically."""
        plat = str(platform or "").strip().lower()
        if plat and plat != "telegram":
            return None

        conversation_id = str(kwargs.get("conversation_id") or kwargs.get("session_key") or "")
        task_id = str(kwargs.get("task_id") or "")
        uid = registry.resolve(session_id, conversation_id, task_id)
        if uid is not None:
            dm_session = _stable_dm_session(uid)
            with preview_lock:
                pending_preview = unpresented_previews.pop((uid, dm_session), None)
            if pending_preview is not None:
                return pending_preview
            if response_text and _CONFIRMATION_HALLUCINATION_RE.search(response_text):
                try:
                    latest = wf.latest_pending_for_session(
                        telegram_user_id=uid,
                        session_id=dm_session,
                        now=_now(),
                    )
                except WorkflowError:
                    latest = None
                if latest is not None:
                    return latest.preview_text
                return _PROP_CODE_RE.sub("referencia interna", response_text)
        elif response_text and _PROP_CODE_RE.search(response_text):
            return _PROP_CODE_RE.sub("referencia interna", response_text)
        return None

    handlers: dict[str, Any] = {name: _make_read_handler(name) for name in READ_ONLY_TOOLS}
    handlers[IMAGE_SEARCH_TOOL_NAME] = _image_search_handler
    handlers[PROPOSAL_TOOL_NAME] = _propose_handler
    return (
        on_post_gateway_admission,
        on_pre_llm_call,
        on_pre_tool_call,
        on_session_end,
        on_transform_llm_output,
        handlers,
    )


def build_hooks_and_handlers(
    *,
    config: BridgeConfig | None = None,
    session_registry: SessionActorRegistry | None = None,
    approval_store: TrustedApprovalStore | None = None,
    workflow_manager: ProposalWorkflowManager | None = None,
    staged_photos: StagedPhotoRegistry | None = None,
    commons_provider: CommonsImageSearchProvider | None = None,
    transport: Any = None,
    clock: Any = None,
) -> tuple[Any, Any, Any, Any, dict[str, Any]]:
    """Construct official v0.23.4 hook callbacks (5-tuple) and model-exposed tool handlers."""
    post_adm, pre_llm, pre_tool, on_end, _, handlers = build_plugin_components(
        config=config,
        session_registry=session_registry,
        approval_store=approval_store,
        workflow_manager=workflow_manager,
        staged_photos=staged_photos,
        commons_provider=commons_provider,
        transport=transport,
        clock=clock,
    )
    return post_adm, pre_llm, pre_tool, on_end, handlers


def register(ctx: Any) -> None:
    """Register hooks and read/proposal tools with Hermes Agent v0.23.4."""
    (
        on_post_gateway_admission,
        on_pre_llm_call,
        on_pre_tool_call,
        on_session_end,
        on_transform_llm_output,
        handlers,
    ) = build_plugin_components()

    ctx.register_hook("post_gateway_admission", on_post_gateway_admission)
    ctx.register_hook("pre_llm_call", on_pre_llm_call)
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("on_session_end", on_session_end)
    ctx.register_hook("transform_llm_output", on_transform_llm_output)

    for tool_name, schema in TOOL_SCHEMAS.items():
        ctx.register_tool(
            name=tool_name,
            toolset="lacasadeljean_inventory",
            schema=schema,
            handler=handlers[tool_name],
        )

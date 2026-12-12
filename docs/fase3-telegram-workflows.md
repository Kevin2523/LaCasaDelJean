# Fase 3 — Flujos de Telegram y Confirmación Explícita (`docs/fase3-telegram-workflows.md`)

Documentación técnica del Issue #12 (**F3-03**) para operar el catálogo e inventario de **La Casa del Jean V2** desde Telegram a través de **Hermes Agent v0.23.4** (`lacasadeljean-mcp-bridge`) y el servidor MCP privado (`services/mcp`).

---

## 1. Integración Oficial Hermes v0.23.4 (Hooks + Herramientas)

- **Herramientas expuestas al LLM (`provides_tools`):** Las 3 herramientas de solo lectura de inventario, `search_product_images` (búsqueda externa en Wikimedia Commons y Openverse) y la herramienta no mutante `propose_inventory_write`.
- **Las 6 herramientas de escritura NO están expuestas al modelo:** `pre_tool_call` bloquea cualquier intento del modelo de invocar directamente `create_product_draft`, `create_variant`, `attach_product_photo`, `set_product_price`, `record_stock_movement` o `set_product_publication_status`.
- **Hook oficial `post_gateway_admission`:** Intercepta respuestas como «Sí, hazlo» o «No, cancela» tras la autenticación del gateway y las vincula a la propuesta pendiente más reciente del mismo chat privado. Los comandos antiguos con ID siguen admitidos internamente, pero no se muestran al operador. La identidad se valida contra `TELEGRAM_ALLOWED_USERS`, el chat privado y la sesión estable del usuario.
- **Roles reales de backend:** `admin` y `operator` (mapeados por `telegram_user_id` en FastAPI; RBAC aplicado en FastAPI/MCP).

---

## 2. Flujo Propuesta → Vista Previa → Confirmación / Cancelación

1. El operador envía texto, foto o nota de voz (STT nativo de Hermes) en su chat privado con el bot único.
2. `pre_llm_call` valida `TELEGRAM_ALLOWED_USERS` y vincula `session_id` / `session_key` al `telegram_user_id` (fail-closed tras reinicio).
3. El modelo consulta el catálogo y llama a `propose_inventory_write` (no muta inventario). Solo recibe una vista previa en lenguaje cotidiano; los IDs y claves permanecen en el servidor. El plazo interno sigue configurado con `HERMES_PROPOSAL_TTL_SECONDS` (120 s por defecto).
4. El operador responde en lenguaje natural, por ejemplo «Vale, hazlo» o «No, cancela».
5. `post_gateway_admission` intercepta el comando fuera del LLM, emite `approval_proof` de un solo uso en `TrustedApprovalStore` y ejecuta la mutación vía MCP → FastAPI con auditoría e idempotencia durable.
6. Cualquier intento de otro usuario, otra sesión, propuesta expirada, cancelada o repetida falla cerrado (`UNAUTHORIZED_APPROVER`, `SESSION_MISMATCH`, `PROPOSAL_EXPIRED`, `PROPOSAL_CANCELLED`, `APPROVAL_REPLAYED`).

---

## 3. Fotos y búsqueda externa

`propose_inventory_write` integra `media.py` para `attach_product_photo`:

- **`original`:** Valida con Pillow y elimina metadatos EXIF manteniendo dimensiones originales.
- **`pillow_optimize`:** Auto-orienta, redimensiona, aplica mejora suave de contraste/nitidez, convierte a WebP y elimina EXIF.
- **`exact_model_web_search`:** `search_product_images` consulta Wikimedia Commons y, si faltan resultados, Openverse. La marca y el modelo deben coincidir; el código de modelo es opcional. No filtra ni pregunta por licencia. El candidato se mantiene en el servidor, vinculado al operador y a su chat; se descarga solo desde `upload.wikimedia.org` o el proxy de miniaturas de `api.openverse.org`, por HTTPS y sin redirecciones, con límite de tamaño, validación MIME/Pillow y eliminación de EXIF. Si no hay una coincidencia fiable, el bot usa la foto enviada por el operador.
  - **Staging confiable de fotos de Telegram (`StagedPhotoRegistry`):** Hermes v0.23.4 guarda las fotos entrantes de Telegram en caché local (`/opt/data/cache/images` o `/opt/data/native-inputs`) e inyecta tanto el payload multimodal (`image_url` data URL) como el marcador `[Image attached at: <path>]` en `user_message` de `pre_llm_call`. El plugin exige **prueba multimodal real** (compara el SHA-256 del archivo en disco contra el `image_url` adjunto; un texto literal `[Image attached at: ...]` falsificado nunca se stagea), valida `realpath` dentro del caché permitido, rechaza symlinks/traversal, valida tamaño y formato con Pillow, y asigna un `staged_attachment_id` opaco (`att_...`) vinculado al `(telegram_user_id, telegram:dm:<uid>)` con TTL. `propose_inventory_write` **rechaza cualquier `image_base64` o ruta suministrada por el LLM** (`UNTRUSTED_IMAGE_INPUT`).
- **Notas de voz (STT nativo):** Usan el STT integrado de Hermes (`config.yaml` → `stt`), sin segundo bot ni servicio Whisper separado. Con `HERMES_STT_PROVIDER=openai`, Hermes requiere la variable `VOICE_TOOLS_OPENAI_KEY` (no `OPENAI_API_KEY`); con `groq`, requiere `GROQ_API_KEY`.

---

## 4. Demo Local End-to-End (Flujo Gateway Oficial, sin token real)

```bash
PYTHONPATH=. uv run --with httpx --with pyjwt --with pillow --with "mcp<2" --with starlette --with pydantic-settings \
  python services/hermes/scripts/demo_telegram_e2e.py
```

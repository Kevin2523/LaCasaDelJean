# Diagrama de Infraestructura — La Casa del Jean V2

Diagrama verificable de la infraestructura real de **La Casa del Jean V2**, generado con la skill [`caru-ini/stack-diagram`](https://github.com/caru-ini/stack-diagram) a partir de la rama `develop` y el estado operativo reportado del host Ubuntu DEV.

## Archivos entregados

| Archivo | Descripción |
| --- | --- |
| [`la-casa-del-jean-v2-infra.html`](./la-casa-del-jean-v2-infra.html) | Diagrama interactivo **autocontenido** (fuentes e iconos embebidos como data URIs; abre offline en cualquier navegador). |
| [`la-casa-del-jean-v2-infra.png`](./la-casa-del-jean-v2-infra.png) | Render PNG en tema claro (`@2x` vía Chromium/Playwright). |
| [`la-casa-del-jean-v2-infra-dark.png`](./la-casa-del-jean-v2-infra-dark.png) | Render PNG en tema oscuro (`@2x` vía Chromium/Playwright). |
| [`src/infra-v2.draft.html`](./src/infra-v2.draft.html) | Plantilla fuente editable con coordenadas y estilos del diagrama. |
| [`src/icons/`](./src/icons/) | Iconos descargados y `manifest.json` de fuentes/licencias. |

## Cómo abrir

- **HTML autocontenido:** abrir [`la-casa-del-jean-v2-infra.html`](./la-casa-del-jean-v2-infra.html) directamente en cualquier navegador (no requiere servidor ni conexión a internet). En móvil o pantallas estrechas, el lienzo permite desplazamiento horizontal suave dentro de `.scroller`.
- **PNG:** abrir [`la-casa-del-jean-v2-infra.png`](./la-casa-del-jean-v2-infra.png) o [`la-casa-del-jean-v2-infra-dark.png`](./la-casa-del-jean-v2-infra-dark.png) para insertar en documentación, presentaciones o PRs.

## Cómo regenerar

Con la skill `stack-diagram` instalada (por ejemplo en `~/.agents/skills/stack-diagram`) y Python 3.9+ (`uv` o `python3`):

```bash
# 1. Reconstruir HTML autocontenido desde el borrador
python3 ~/.agents/skills/stack-diagram/scripts/build.py \
  docs/architecture/src/infra-v2.draft.html \
  docs/architecture/src/icons \
  docs/architecture/la-casa-del-jean-v2-infra.html \
  --fonts ~/.agents/skills/stack-diagram/assets/fonts

# 2. Renderizar PNG claro y oscuro (@2x)
python3 ~/.agents/skills/stack-diagram/scripts/render_png.py \
  docs/architecture/la-casa-del-jean-v2-infra.html \
  docs/architecture/la-casa-del-jean-v2-infra.png --scale 2
```

## Evidencias y limitaciones

| Aspecto | Estado real / Evidencia en repo | Limitación / Nota operativa |
| --- | --- | --- |
| **Stack DEV activo** | `docker-compose.yml` + `docs/fase4-dev-prod-stacks.md` (`lacasadeljean-dev` en Ubuntu `192.168.50.142`). Web Angular/Nginx en `:4201` solo LAN; FastAPI en `127.0.0.1:8001` (loopback). | Sin exposición pública a internet en DEV. |
| **Redes y aislamiento** | `app_edge` (bridge: `web`, `api`, `mcp`, `hermes`) y `db_internal` (`internal: true`: solo `api` y `postgres`). | Hermes **no** tiene acceso directo a PostgreSQL; MCP (`:8010`) **no** expone puertos al host. |
| **Flujos principales** | Web: `Cliente LAN → Angular/Nginx → FastAPI → PostgreSQL`. Bot: `Hermes v0.23.4 ↔ Telegram (long polling HTTPS) → MCP → FastAPI → PostgreSQL`. | Hermes inicia salida HTTPS (long polling) hacia Telegram y usa OpenAI Codex OAuth para LLM; **Voz / STT** quedó fuera de alcance por decisión del usuario. |
| **Bot de Telegram** | Un único bot configurado actualmente para DEV y previsto para futuro PROD. | **No** existen dos bots activos simultáneos. |
| **PROD futuro (`main`)** | `infra/env/prod.env.example` y pruebas de aislamiento (`infra/tests/test_compose_isolation.py`) preparados (`:4202` / `:8002`, DB y volúmenes separados). | **No desplegado**: `origin/main` sigue en V1 legado hasta promoción explícita por PR en GitHub. |
| **Cloudflare Tunnel** | Perfil opcional `tunnel` en `docker-compose.yml` para futura exposición PROD. | El `cloudflared` existente en el host pertenece a otros servicios y **no** enruta DEV. |
| **CI / Despliegue** | `.github/workflows/ci.yml` ejecuta solo validación/pruebas (`docker compose config`, ausencia de secretos y `pytest`), **sin CD automático**. El despliegue DEV es manual vía `git pull` + Docker Compose por SSH. | No se incluyen secretos, IDs personales ni rutas de credenciales en el diagrama. |

## Licencias y atribución

- Iconos de marca obtenidos mediante `stack-diagram` desde **svgl** y **gilbarbara/logos**, más iconos genéricos de **Lucide** (`browser.svg`, `server.svg`). Ver [`src/icons/manifest.json`](./src/icons/manifest.json). Todos los logotipos son marcas registradas de sus respectivos propietarios.
- Fuentes embebidas: **Geist** y **JetBrains Mono** bajo licencia SIL OFL 1.1 (incluidas en `stack-diagram`).

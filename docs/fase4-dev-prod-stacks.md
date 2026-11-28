# Fase 4 — Configuración de Stacks Aislados DEV y PROD (Issue #17)

> **Alcance parcial de #17:** Este documento y los cambios asociados preparan la **configuración aislada de Docker Compose**, las **plantillas seguras sin secretos**, las **pruebas automatizadas de aislamiento** y el **runbook de preflight y despliegue exclusivo de DEV**.  
> **NO** completan los criterios finales de aceptación de #17 (exposición HTTPS/Cloudflare Tunnel, backups automáticos, pruebas de reinicio/rollback en servidor ni actualización de `main`), que permanecen pendientes de ejecución y autorización específica.

---

## 1. Inventario del Servidor y Presupuesto de Recursos

Inventario levantado por el coordinador sobre el host Ubuntu (`kevin@192.168.50.142`, cuenta requiere `sudo docker`):

| Recurso / Dato | Valor observado | Implicación operativa |
| --- | --- | --- |
| SO / CPU | Ubuntu 26.04.1, 4 cores | Limitar CPUs por servicio para no degradar stacks existentes |
| RAM visible / disponible | **5.2 GiB visible** / **2.7 GiB disponible** | Presupuesto estricto; no levantar DEV + PROD + Hermes simultáneamente sin verificar holgura |
| Swap | 4 GiB | Evitar presión sostenida de memoria para no caer en swap thrashing |
| Disco libre | 192 GiB | Holgado para imágenes Docker y volúmenes de DB/media |
| Contenedores existentes | 15 (Equinox prod/staging, Immich, Mena, n8n, cloudflared, Portainer) | **Prohibido** usar `docker system prune -a`, reiniciar el daemon o tocar contenedores fuera de `-p lacasadeljean-dev` |
| Puertos ocupados | `22`, `80`, `2283`, `5678`, `9443`, `127.0.0.1:3080`, `8080–8082` | Usar puertos loopback dedicados fuera de ese rango |

### Mapa de Puertos y Aislamiento DEV vs PROD

| Recurso | DEV (`develop`) | PROD futuro (`main` tras promoción) |
| --- | --- | --- |
| `COMPOSE_PROJECT_NAME` | `lacasadeljean-dev` | `lacasadeljean-prod` |
| Plantilla env (sin secretos) | `infra/env/dev.env.example` | `infra/env/prod.env.example` |
| Archivo env en servidor (ignorado por Git) | `infra/env/dev.env` | `infra/env/prod.env` |
| Puerto Web (loopback) | `127.0.0.1:4201 -> 8080` | `127.0.0.1:4202 -> 8080` |
| Puerto API (loopback) | `127.0.0.1:8001 -> 8000` | `127.0.0.1:8002 -> 8000` |
| Base de datos / usuario | `lacasadeljean_dev` / `lcdj_dev` | `lacasadeljean_prod` / `lcdj_prod` |
| Volumen PostgreSQL | `lacasadeljean-dev_postgres_data` | `lacasadeljean-prod_postgres_data` |
| Volumen Media | `lacasadeljean-dev_media_data` | `lacasadeljean-prod_media_data` |
| Volumen Hermes | `lacasadeljean-dev_hermes_data` | `lacasadeljean-prod_hermes_data` |
| Redes Docker | `lacasadeljean-dev_db_internal`, `lacasadeljean-dev_app_edge` | `lacasadeljean-prod_db_internal`, `lacasadeljean-prod_app_edge` |
| Bot Telegram / secretos | Bot y secretos exclusivos de DEV | Bot y secretos exclusivos de PROD |
| `container_name` fijo | **Eliminado** (Compose asigna `<proyecto>-<servicio>-1`) | **Eliminado** (Compose asigna `<proyecto>-<servicio>-1`) |

### Presupuesto Conservador de Memoria (por stack)

| Servicio | Límite CPU | Límite RAM | Perfil |
| --- | --- | --- | --- |
| `postgres` | `0.50` | `256M` | base (core) |
| `api` | `0.75` | `384M` | base (core) |
| `web` | `0.25` | `128M` | base (core) |
| **Subtotal Core** | **1.50** | **768M (~0.75 GiB)** | base |
| `mcp` | `0.25` | `192M` | `mcp`, `hermes` |
| `hermes_init` | `0.25` | `64M` (one-shot) | `hermes` |
| `hermes` | `0.75` | `512M` | `hermes` |
| **Subtotal Core + Hermes** | **2.50** | **1472M (~1.44 GiB)** | `hermes` |
| `cloudflared` | `0.25` | `96M` | `tunnel` (opcional) |
| **Máximo con Tunnel** | **2.75** | **1568M (~1.53 GiB)** | `hermes` + `tunnel` |

> **Advertencia de capacidad:** Con 2.7 GiB de RAM disponible, el stack DEV Core (`768M`) o DEV + Hermes (`1472M`) cabe con margen. **No** levantar DEV y PROD completos al mismo tiempo sin medir antes el consumo real (`free -h` y `sudo docker stats --no-stream`) ni sin autorización explícita.

---

## 2. Estado de `origin/main` y Bloqueo de PROD V2

Actualmente, `origin/main` contiene la versión **V1** (PHP + Angular legado) y **no cuenta con `docker-compose.yml` ni servicios V2**.  
Por lo tanto:

1. **PROD V2 NO puede desplegarse desde `main`** hasta que `develop` sea promovido a `main` en un PR separado y expresamente autorizado.
2. **NO modificar `main`** durante las pruebas o el despliegue de DEV.
3. La plantilla `infra/env/prod.env.example` queda preparada como referencia validada por CI para cuando se apruebe la promoción de V2 a `main`.

---

## 3. Runbook: Preflight en el Servidor (Solo Lectura, Sin Tocar Otros Stacks)

Ejecutar por SSH en `kevin@192.168.50.142` **antes** de desplegar DEV:

```bash
# 1. Verificar RAM, swap y disco disponibles
free -h
df -h /

# 2. Verificar que los puertos loopback de DEV (4201, 8001) están libres
ss -tlnp | grep -E ':(4201|8001)\b' || echo "OK: puertos 4201 y 8001 libres"

# 3. Inspeccionar contenedores existentes sin modificarlos
sudo docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"

# 4. Verificar que no exista un proyecto previo lacasadeljean-dev
sudo docker compose -p lacasadeljean-dev ps || true
```

---

## 4. Runbook: Despliegue Exclusivo de DEV (desde `develop`)

> **Regla estricta:** Todos los comandos llevan `-p lacasadeljean-dev --env-file infra/env/dev.env` para garantizar aislamiento total respecto a los otros 15 contenedores del host.

```bash
# 1. Clonar o actualizar checkout dedicado para DEV (rama develop)
sudo mkdir -p /opt/lacasadeljean
sudo chown -R kevin:kevin /opt/lacasadeljean
git clone -b develop https://github.com/Kevin2523/LaCasaDelJean.git /opt/lacasadeljean/dev
cd /opt/lacasadeljean/dev

# 2. Crear archivo de entorno DEV con permisos restrictivos (600)
cp infra/env/dev.env.example infra/env/dev.env
chmod 600 infra/env/dev.env
# EDITAR infra/env/dev.env y reemplazar TODOS los valores CHANGE_ME_* con secretos únicos de DEV
nano infra/env/dev.env

# 3. Verificar que no queden placeholders CHANGE_ME_ en variables activas
grep -E '^[A-Z0-9_]+=.*CHANGE_ME_' infra/env/dev.env && echo "ERROR: faltan secretos por reemplazar" || echo "OK"

# 4. Validar configuración resuelta de Docker Compose antes de levantar
sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env config --quiet

# 5. Levantar SOLO el stack Core de DEV (postgres + api + web)
sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env up -d --build

# 6. (Opcional, solo tras verificar RAM libre) Activar perfil Hermes/MCP de DEV
# sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env --profile hermes up -d --build
```

### Verificaciones Post-Despliegue (sin afectar otros stacks)

```bash
# Estado de contenedores solo del proyecto DEV
sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env ps

# Consumo de recursos del proyecto DEV y RAM global del host
sudo docker stats --no-stream $(sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env ps -q)
free -h

# Smoke checks locales en loopback
curl -fsS http://127.0.0.1:8001/health || curl -fsS http://127.0.0.1:8001/docs > /dev/null
curl -fsSI http://127.0.0.1:4201/ | head -n 5

# Verificar que los contenedores preexistentes siguen intactos
sudo docker ps --format "table {{.Names}}\t{{.Status}}"
```

### Detención / Limpieza Segura de DEV (sin tocar otros stacks)

```bash
# Detener solo DEV manteniendo volúmenes (datos y media intactos)
sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env down

# (Solo si se desea reiniciar DEV desde cero, eliminando volúmenes de DEV)
# sudo docker compose -p lacasadeljean-dev --env-file infra/env/dev.env down -v
```

# Runbook Operativo: Backup, Restore Aislado, Rollback y Smoke PROD (V2)

> **Regla de seguridad:** Este runbook documenta los procedimientos de continuidad operativa para PROD V2 cuando `main` sea promovido y autorizado. **NO** almacena secretos, **NO** usa datos reales de PROD en DEV y **NO** debe ejecutarse contra PROD sin autorización explícita de go-live.

---

## 1. Pre-requisitos en el Servidor

1. Checkout limpio en el directorio de despliegue correspondiente (ej. `/opt/lacasadeljean/prod` desde `main` tras promoción).
2. Archivo `infra/env/prod.env` con permisos `600` y sin placeholders `CHANGE_ME_*`.
3. Directorio de backups con permisos restrictivos:
   ```bash
   sudo mkdir -p /var/backups/lacasadeljean
   sudo chmod 700 /var/backups/lacasadeljean
   ```
4. **Prohibido** usar `docker system prune -a` o tocar contenedores ajenos a `-p lacasadeljean-prod`.

---

## 2. Backup de PostgreSQL + Media (`backup_stack.sh`)

Genera un respaldo consistente de la base de datos (`pg_dump -Fc`) y del volumen de imágenes (`media_data`), verifica ambos archivos y escribe `SHA256SUMS` y `manifest.txt` (sin secretos):

```bash
sudo ./infra/scripts/backup_stack.sh infra/env/prod.env /var/backups/lacasadeljean
```

Artefactos generados en `/var/backups/lacasadeljean/lacasadeljean-prod/<TIMESTAMP_UTC>/`:
- `postgres.dump` (custom format comprimido)
- `postgres.toc` (tabla de contenidos validada con `pg_restore -l`)
- `media.tar.gz` (archivo comprimido del volumen `lacasadeljean-prod_media_data`)
- `SHA256SUMS` (hashes SHA-256 de `postgres.dump` y `media.tar.gz`)
- `manifest.txt` (`timestamp_utc`, `compose_project`, `postgres_db`, `media_volume`, `git_sha`)

> **Recomendación de retención:** Conservar al menos 7 backups diarios locales y copiar periódicamente los archivos cifrados fuera del host.

---

## 3. Drill de Restore en Entorno Aislado (`restore_isolated.sh`)

Valida que un backup sea restaurable **sin tocar PROD ni DEV**:

```bash
BACKUP_DIR="/var/backups/lacasadeljean/lacasadeljean-prod/<TIMESTAMP_UTC>"
sudo ./infra/scripts/restore_isolated.sh "${BACKUP_DIR}" lacasadeljean-restore-verify
```

El script:
1. Verifica `sha256sum -c SHA256SUMS`.
2. Rechaza explícitamente cualquier `TARGET_PROJECT` que contenga `prod`.
3. Levanta un PostgreSQL efímero aislado (`lacasadeljean-restore-verify`) con contraseña temporal.
4. Ejecuta `pg_restore --clean --if-exists --no-owner --no-privileges` y cuenta tablas en `public`.
5. Restaura `media.tar.gz` en el volumen aislado `lacasadeljean-restore-verify_media_data` y cuenta archivos.

Limpieza obligatoria al finalizar la verificación:
```bash
sudo docker compose -p lacasadeljean-restore-verify down -v
```

---

## 4. Procedimiento de Rollback en PROD

Si un despliegue en PROD presenta fallas tras la promoción:

### 4.1 Rollback rápido de código (sin pérdida de datos)
```bash
cd /opt/lacasadeljean/prod
git fetch origin
git checkout <COMMIT_O_TAG_ANTERIOR_VALIDADO>
sudo docker compose -p lacasadeljean-prod --env-file infra/env/prod.env up -d --build
```

### 4.2 Rollback completo (código + PostgreSQL + media)
Usar únicamente si una migración o carga dejó datos inconsistentes y se requiere volver al snapshot pre-despliegue:

```bash
BACKUP_DIR="/var/backups/lacasadeljean/lacasadeljean-prod/<TIMESTAMP_PRE_DEPLOY>"

# 1. Verificar integridad del backup antes de detener servicios
(cd "${BACKUP_DIR}" && sha256sum -c SHA256SUMS)

# 2. Detener servicios que escriben en DB/media manteniendo postgres arriba
sudo docker compose -p lacasadeljean-prod --env-file infra/env/prod.env stop api web mcp hermes || true

# 3. Restaurar PostgreSQL (leyendo credenciales en memoria sin exponerlas en argv)
PG_USER="$(awk -F= '/^[[:space:]]*POSTGRES_USER[[:space:]]*=/{val=substr($0,index($0,"=")+1); gsub(/\r$/,"",val); gsub(/^[[:space:]]+|[[:space:]]+$/,"",val); last=val} END{print last}' infra/env/prod.env)"
PG_DB="$(awk -F= '/^[[:space:]]*POSTGRES_DB[[:space:]]*=/{val=substr($0,index($0,"=")+1); gsub(/\r$/,"",val); gsub(/^[[:space:]]+|[[:space:]]+$/,"",val); last=val} END{print last}' infra/env/prod.env)"

sudo docker compose -p lacasadeljean-prod --env-file infra/env/prod.env exec -T postgres \
  pg_restore -U "${PG_USER}" -d "${PG_DB}" --clean --if-exists --no-owner --no-privileges \
  < "${BACKUP_DIR}/postgres.dump"

# 4. Restaurar volumen de media
sudo docker run --rm \
  -v "lacasadeljean-prod_media_data:/media" \
  -v "${BACKUP_DIR}:/backup:ro" \
  alpine:3.20 \
  sh -c 'rm -rf /media/* && tar -xzf /backup/media.tar.gz -C /media'

# 5. Volver al commit anterior y levantar stack
git checkout <COMMIT_O_TAG_ANTERIOR_VALIDADO>
sudo docker compose -p lacasadeljean-prod --env-file infra/env/prod.env up -d --build
```

---

## 5. Smoke Check de PROD (Local Loopback y HTTPS)

Ejecuta comprobaciones de **solo lectura** (`GET`/`HEAD`) sobre `127.0.0.1:8002`, `127.0.0.1:4202` y, opcionalmente, el dominio público HTTPS:

```bash
# Solo loopback local:
./infra/scripts/smoke_prod.sh infra/env/prod.env

# Loopback local + HTTPS público (Cloudflare Tunnel):
./infra/scripts/smoke_prod.sh infra/env/prod.env https://tienda.mena.date
```

---

## 6. Despliegue Continuo Seguro sin SSH (GHCR + `systemd` Timer)

Los despliegues rutinarios a PROD **no** usan SSH desde GitHub Actions:

1. **CI/Publicación (`.github/workflows/release-prod-images.yml`):**
   - Al hacer push a `main`, ejecuta primero toda la suite de `.github/workflows/ci.yml`.
   - Construye y publica en GHCR las imágenes `api`, `web` y `mcp` con digests inmutables (`@sha256:...`).
   - Genera `release-manifest.json`, `release.env` y `SHA256SUMS` y publica una GitHub Release `prod-<short_sha>` únicamente desde `main`.
2. **Temporizador Ubuntu (`infra/systemd/lacasadeljean-prod-updater.timer` + `prod_auto_update.sh`):**
   - Comprueba cada 5 minutos si existe una nueva GitHub Release aprobada (`prod-*`, no `draft`, no `prerelease`, `git_ref == "main"`).
   - Usa bloqueo de concurrencia (`flock`) en `/run/lock/lacasadeljean-prod-updater.lock`.
   - Rechaza cualquier imagen mutable o ajena a `ghcr.io/kevin2523/lacasadeljean-{api,web,mcp}@sha256:...`.
   - Descarga las imágenes **antes** de tocar contenedores, ejecuta `backup_stack.sh`, aplica `docker compose -f docker-compose.yml -f docker-compose.prod.yml -p lacasadeljean-prod ... up -d --no-build --remove-orphans`, y valida con `smoke_prod.sh`.
   - Si falla la activación o el smoke check, ejecuta **rollback automático** a `previous_release.env` sin afectar `lacasadeljean-dev` ni los demás contenedores del host.

### Bootstrap único en Ubuntu (solo tras aprobar go-live de PROD)

```bash
# 1. Preparar checkout limpio de main en /opt/lacasadeljean/prod e infra/env/prod.env (chmod 600, sin CHANGE_ME_*)
# 2. (Si el paquete GHCR es privado) Guardar PAT de solo lectura (read:packages) en /etc/lacasadeljean-prod/ghcr.token (chmod 600)
# 3. Ejecutar bootstrap único (habilita el timer sin arrancarlo hasta pasar --enable-now):
cd /opt/lacasadeljean/prod
sudo ./infra/scripts/bootstrap_prod_updater.sh
# 4. Validar en seco antes de activar:
sudo /opt/lacasadeljean/prod/infra/scripts/prod_auto_update.sh --dry-run
# 5. Activar timer cuando el operador esté listo:
sudo systemctl enable --now lacasadeljean-prod-updater.timer
```

---

## 7. Exposición HTTPS (`tienda.mena.date`) y Evaluación del Cloudflare Tunnel Existente

- **Candidato HTTPS:** `infra/env/prod.env.example` define `PROD_PUBLIC_URL=https://tienda.mena.date` y `CORS_ORIGINS=https://tienda.mena.date`. `infra/cloudflared/config.example.yml` enruta `tienda.mena.date` hacia `http://web:8080` (Nginx ya proxya `/api/`, `/media/` y `/health` hacia `api:8000`).
- **Compatibilidad del Cloudflare Tunnel existente:** según el inventario del host (`docs/fase4-dev-prod-stacks.md`), el servidor ya ejecuta un contenedor `cloudflared` junto al stack `Mena` (`mena.date`). Arquitectónicamente, **ese túnel existente puede atender `tienda.mena.date`** apuntando a `http://127.0.0.1:4202` (puerto loopback de PROD Web), ahorrando ~96 MiB de RAM frente a levantar un segundo `cloudflared` (`--profile tunnel`), siempre que la zona `mena.date` y el túnel activo estén en la misma cuenta de Cloudflare.
- **Verificación humana previa al cutover (solo lectura, sin cambiar DNS/túnel aún):**
  1. En el host Ubuntu: `sudo docker inspect cloudflared --format '{{.HostConfig.NetworkMode}} {{.Args}}'` para confirmar si el túnel es remoto (Zero Trust Dashboard) o basado en archivo `config.yml`.
  2. En Cloudflare Zero Trust / DNS: confirmar que el túnel activo tiene acceso a la zona `mena.date` antes de crear el Public Hostname `tienda.mena.date -> http://127.0.0.1:4202` (o `http://host.docker.internal:4202` si no usa `network_mode: host`).


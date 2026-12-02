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

### 4.1 Rollback rápido por digest inmutable (sin pérdida de datos ni build en servidor)
```bash
cd /opt/lacasadeljean/prod
sudo env $(grep -E '^(API_IMAGE|WEB_IMAGE|MCP_IMAGE)=' /var/lib/lacasadeljean/prod/previous_release.env | xargs) \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml -p lacasadeljean-prod --env-file infra/env/prod.env up -d --no-build --remove-orphans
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

# 5. Volver a los digests inmutables anteriores y levantar stack (sin build en servidor)
sudo env $(grep -E '^(API_IMAGE|WEB_IMAGE|MCP_IMAGE)=' /var/lib/lacasadeljean/prod/previous_release.env | xargs) \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml -p lacasadeljean-prod --env-file infra/env/prod.env up -d --no-build --remove-orphans
```

---

## 5. Smoke Check de PROD (Local Loopback y HTTPS)

Ejecuta comprobaciones de **solo lectura** (`GET`/`HEAD`) sobre `127.0.0.1:8002`, `127.0.0.1:4202` y, opcionalmente, el dominio público HTTPS:

```bash
# Solo loopback local:
./infra/scripts/smoke_prod.sh infra/env/prod.env

# Loopback local + HTTPS público (Cloudflare Tunnel; usar solo cuando la ruta pública esté lista):
./infra/scripts/smoke_prod.sh infra/env/prod.env https://lacasadeljean.mena.date
```

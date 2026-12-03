# Runbook PROD: CI/CD con Imágenes Inmutables, HTTPS Público y Autodeploy sin SSH

> **Regla de seguridad:** La operación rutinaria de PROD **NO usa SSH**. Los cambios pasan por PR a `main`, GitHub Actions valida pruebas y publica imágenes inmutables por digest en GHCR, y un temporizador `systemd` en el servidor verifica manifest/checksums, respalda PostgreSQL + media, despliega sin construir en servidor y ejecuta health/smoke + rollback automático.

---

## 1. Red Pública HTTPS (Decisión de Seguridad)

- **Acceso público:** HTTPS obligatorio mediante **Cloudflare Tunnel** (`cloudflared` en `docker-compose.yml` con perfil `tunnel`, o túnel dedicado del host).
- **Por qué no HTTP plano:** Las rutas `/admin`, `/api/v1/auth/login` y los tokens JWT de administrador nunca deben viajar en texto claro sobre HTTP plano en internet.
- **Dominio HTTPS público confirmado:** `https://lacasadeljean.mena.date` (definido en `infra/env/prod.env.example`, `CORS_ORIGINS` e `infra/cloudflared/config.example.yml`). No modificar DNS ni túnel real hasta la ventana de cutover aprobada.
- **Topologías de origen para Cloudflare Tunnel (elegir según dónde corre `cloudflared`):**
  - **Conector `cloudflared` en el mismo host Ubuntu (reuso del túnel del host; `APPROVED_PROFILES` sin `tunnel`):** apuntar la ruta pública de `lacasadeljean.mena.date` a `http://127.0.0.1:4202` (puerto loopback de `web` en `prod.env`).
  - **Conector `cloudflared` dentro de la red Docker PROD (`app_edge`, `APPROVED_PROFILES=tunnel`):** apuntar a `http://web:8080` (Nginx en `web` proxya `/api/`, `/media/` y `/health` hacia `api:8000`). **Nunca** usar `127.0.0.1` si `cloudflared` corre dentro de otro contenedor o en otro host.
- **Gate de smoke HTTPS:** Mantener `ENABLE_PUBLIC_HTTPS_SMOKE=false` mientras la ruta pública DNS/Cloudflare no esté activa; habilitar `ENABLE_PUBLIC_HTTPS_SMOKE=true` solo cuando `https://lacasadeljean.mena.date` esté enrutado y verificado.

---

## 2. Pipeline CI/CD, Manifest Inmutable y Política de Imágenes

Definida en `.github/workflows/release-prod-images.yml`:

1. Al hacer `push` a `main`, ejecuta primero toda la suite de `.github/workflows/ci.yml` (`validate-config-and-docs`, `api-tests`, `mcp-tests`, `web-build-and-tests`, `hermes-telegram-tests`).
2. Construye y publica en GHCR (`ghcr.io/<owner>/lacasadeljean-{api,web,mcp}`) con tag inmutable por commit (`sha-<12chars>`). **No se consume ningún tag mutable `:prod` en despliegue.**
3. Resuelve los **digests inmutables** (`image@sha256:...`), genera `release-manifest.json`, `release.env` y `SHA256SUMS`, valida su integridad en CI y los publica como artifact y GitHub Release (`prod-<short_sha>`).
4. En el servidor, `deploy_prod_from_registry.sh`:
   - Descarga `release-manifest.json`, `release.env` y `SHA256SUMS` (o lee desde `RELEASE_DIR`), verifica `sha256sum -c SHA256SUMS` y valida que todos los digests coincidan y tengan formato `@sha256:<64hex>`.
   - Descarga cada imagen por su **digest inmutable** y verifica `RepoDigests` localmente.
   - Valida que `infra/env/prod.env` tenga permisos `600`, variables core completas y cero placeholders (`CHANGE_ME_*` / `REPLACE_WITH_*`) en el stack core o perfiles activos en `APPROVED_PROFILES` (los placeholders de perfiles inactivos como `hermes`/`mcp`/`tunnel` no bloquean una salida core).
   - Ejecuta `backup_stack.sh` (PostgreSQL + media) **antes de cada activación** (o inmediatamente después del primer bootstrap inicial) y aborta si el respaldo falla.
   - Despliega con `docker compose ... up -d --no-build --remove-orphans` (prohibido reconstruir en el servidor), aplica migraciones pendientes (`alembic upgrade head`) y activa solo perfiles explícitamente aprobados en `APPROVED_PROFILES` (`mcp`, `hermes`, `tunnel`; vacío por defecto = stack core `postgres` + `api` + `web`).

---

## 3. Visibilidad GHCR y Gestión de Credenciales (Permisos Mínimos)

- **Opción recomendada para repositorio público (sin PAT en servidor):** Las imágenes `lacasadeljean-api`, `lacasadeljean-web` y `lacasadeljean-mcp` se construyen desde código fuente público sin secretos ni archivos `.env` (`.dockerignore` + `Dockerfile`s verificados). Tras el primer push a GHCR desde `main`, el propietario puede cambiar la visibilidad de los 3 paquetes a **Public** en GitHub Package Settings (`Package settings -> Change visibility -> Public`). Con paquetes públicos no se requiere `docker login` ni rotación de PAT en el servidor.
- **Opción si se mantienen paquetes privados (principio de mínimo privilegio):** Crear un token dedicado (Fine-grained PAT o Classic PAT de cuenta máquina) con **únicamente** permiso de lectura de paquetes (`read:packages`). **Nunca** otorgar `write:packages`, `repo` ni permisos administrativos.
- **Almacenamiento seguro:** El token se registra exclusivamente en el keychain/config de Docker del usuario `root` (`/root/.docker/config.json`, permisos `600`/`700`) mediante `--password-stdin`. **Prohibido** guardar el token GHCR en `infra/env/prod.env`, `/etc/lacasadeljean/prod-autodeploy.env` o Git.
- **Rotación periódica (recomendado cada <= 90 días):**
  1. Generar un nuevo PAT con alcance exclusivo `read:packages` y expiración <= 90 días.
  2. Autenticar en el host sin dejar secreto en el historial del shell:
     ```bash
     read -r -s GHCR_READ_PAT
     printf '%s\n' "${GHCR_READ_PAT}" | sudo docker login ghcr.io -u <GITHUB_USER> --password-stdin
     unset GHCR_READ_PAT
     ```
  3. Verificar lectura descargando una imagen por digest inmutable desde `release.env`:
     ```bash
     sudo docker pull ghcr.io/kevin2523/lacasadeljean-api@sha256:<DIGEST_VERIFICADO>
     ```
  4. Revocar el PAT anterior en GitHub Settings → Developer settings → Personal access tokens.

---

## 4. Bootstrap Inicial Puntual en el Servidor (Única vez con acceso al host)

> **Prerrequisito:** No activar `ENABLE_AUTO_DEPLOY=true` ni habilitar el timer `systemd` hasta tener `prod.env` (modo `600`, sin placeholders), `backup_stack.sh` y `restore_isolated.sh` verificados.

1. Clonar `main` (tras la promoción aprobada) en `/opt/lacasadeljean/prod`:
   ```bash
   sudo mkdir -p /opt/lacasadeljean
   sudo git clone -b main https://github.com/Kevin2523/LaCasaDelJean.git /opt/lacasadeljean/prod
   cd /opt/lacasadeljean/prod
   ```
2. Configurar `infra/env/prod.env` con valores reales y permisos `600` (sin `CHANGE_ME_*` ni `REPLACE_WITH_*`):
   ```bash
   sudo cp infra/env/prod.env.example infra/env/prod.env
   sudo chmod 600 infra/env/prod.env
   ```
3. Autenticar Docker en GHCR con el token `read:packages` (ver sección 3).
4. Desplegar stack core inicial (`postgres` + `api` + `web`) con `deploy_prod_from_registry.sh` (aplica `alembic upgrade head`, ejecuta `smoke_prod.sh` y genera el primer backup post-bootstrap) y validar restore aislado:
   ```bash
   sudo ENABLE_AUTO_DEPLOY=true REQUIRE_BACKUP_CHECK=false PRE_DEPLOY_BACKUP=true APPROVED_PROFILES="" \
     ./infra/scripts/deploy_prod_from_registry.sh infra/env/prod.env
   ```
   *(Alternativa manual equivalente: `set -a && . ./release.env && set +a`, `up -d --no-build`, `exec -T api alembic upgrade head`, `smoke_prod.sh` y `backup_stack.sh`).*
   Luego ejecutar el drill de restore aislado sobre el backup generado y crear el usuario administrador inicial (`bootstrap_admin`).
5. Instalar unidades `systemd` (habilitar `ENABLE_AUTO_DEPLOY=true` y `APPROVED_PROFILES` solo cuando esté aprobado):
   ```bash
   sudo mkdir -p /etc/lacasadeljean /var/lib/lacasadeljean/prod
   cat <<'EOF' | sudo tee /etc/lacasadeljean/prod-autodeploy.env >/dev/null
   ENABLE_AUTO_DEPLOY=true
   REQUIRE_BACKUP_CHECK=true
   PRE_DEPLOY_BACKUP=true
   ENABLE_PUBLIC_HTTPS_SMOKE=false
   APPROVED_PROFILES=
   EOF
   sudo chmod 600 /etc/lacasadeljean/prod-autodeploy.env

   sudo cp infra/systemd/lacasadeljean-prod-deploy.service /etc/systemd/system/
   sudo cp infra/systemd/lacasadeljean-prod-deploy.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now lacasadeljean-prod-deploy.timer
   ```

---

## 5. Restore Aislado, Observabilidad y Rollback

- **Estado del timer y logs en vivo (`journald`):**
  ```bash
  systemctl list-timers lacasadeljean-prod-deploy.timer
  journalctl -u lacasadeljean-prod-deploy.service -n 100 --no-pager
  ```
- **Digests desplegados actualmente y versión previa:**
  - `/var/lib/lacasadeljean/prod/current_release.env`
  - `/var/lib/lacasadeljean/prod/previous_release.env`
- **Drill de restore aislado (sin tocar PROD ni DEV):**
  ```bash
  BACKUP_DIR="/var/backups/lacasadeljean/lacasadeljean-prod/<TIMESTAMP_UTC>"
  sudo ./infra/scripts/restore_isolated.sh "${BACKUP_DIR}" lacasadeljean-restore-verify
  sudo docker compose -p lacasadeljean-restore-verify down -v
  ```
- **Rollback automático:** si `docker compose up -d --no-build`, el healthcheck de `api` o `smoke_prod.sh` fallan tras un despliegue, `deploy_prod_from_registry.sh` revierte automáticamente a los digests inmutables de `previous_release.env`, valida `smoke_prod.sh` y devuelve código de salida distinto de 0 para alertar en `journald`.
- **Rollback manual de emergencia por digest (sin reconstruir en servidor):**
  ```bash
  # Exportar API_IMAGE, WEB_IMAGE y MCP_IMAGE desde /var/lib/lacasadeljean/prod/previous_release.env
  sudo env $(grep -E '^(API_IMAGE|WEB_IMAGE|MCP_IMAGE)=' /var/lib/lacasadeljean/prod/previous_release.env | xargs) \
    docker compose -f docker-compose.yml -f docker-compose.prod.yml -p lacasadeljean-prod --env-file infra/env/prod.env up -d --no-build --remove-orphans
  ```
  Si también se requiere restaurar base de datos y media al snapshot pre-despliegue, seguir la sección 4.2 de [runbook-backup-restore-rollback-prod.md](file:///C:/Users/kjmg2/orca/workspaces/LaCasaDelJean/develop/docs/runbook-backup-restore-rollback-prod.md).

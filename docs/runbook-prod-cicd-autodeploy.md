# Runbook PROD: CI/CD con Imágenes Inmutables, HTTPS Público y Autodeploy sin SSH

> **Regla de seguridad:** La operación rutinaria de PROD **NO usa SSH**. Los cambios pasan por PR a `main`, GitHub Actions valida pruebas y publica imágenes firmadas por digest en GHCR, y un temporizador `systemd` en el servidor ejecuta pull, health/smoke y rollback automático.

---

## 1. Red Pública HTTPS (Decisión de Seguridad)

- **Acceso público:** HTTPS obligatorio mediante **Cloudflare Tunnel** (`cloudflared` en `docker-compose.yml` con perfil `tunnel`, o túnel dedicado del host).
- **Por qué no HTTP plano:** Las rutas `/admin`, `/api/v1/auth/login` y los tokens JWT de administrador nunca deben viajar en texto claro sobre HTTP plano en internet.
- **Dominio candidato:** `https://tienda.mena.date` (definido en `infra/env/prod.env.example` y `infra/cloudflared/config.example.yml`). Confirmar hostname y ruta final de Cloudflare antes del cutover.
- **Enrutamiento recomendado:** `https://tienda.mena.date` → `http://web:8080` (Nginx en `web` ya proxya `/api/`, `/media/` y `/health` hacia `api:8000` dentro de la red interna `app_edge`).

---

## 2. Pipeline CI/CD y Manifest Inmutable

Definida en `.github/workflows/release-prod-images.yml`:

1. Al hacer `push` a `main`, ejecuta primero toda la suite de `.github/workflows/ci.yml` (`validate-config-and-docs`, `api-tests`, `mcp-tests`, `web-build-and-tests`, `hermes-telegram-tests`).
2. Construye y publica en GHCR (`ghcr.io/<owner>/lacasadeljean-{api,web,mcp}`) con:
   - Tag inmutable por commit: `sha-<12chars>`
   - Tag de canal para polling del servidor: `prod`
3. Resuelve los **digests inmutables** (`image@sha256:...`), genera `release-manifest.json` y `release.env`, y los publica como artifact y GitHub Release (`prod-<short_sha>`).

---

## 3. Bootstrap Inicial Puntual en el Servidor (Única vez con acceso al host)

> **Prerrequisito:** No activar `ENABLE_AUTO_DEPLOY=true` hasta tener `prod.env`, `backup_stack.sh` y `restore_isolated.sh` verificados.

1. Clonar `main` (tras la promoción aprobada) en `/opt/lacasadeljean/prod`:
   ```bash
   sudo mkdir -p /opt/lacasadeljean
   sudo git clone -b main https://github.com/Kevin2523/LaCasaDelJean.git /opt/lacasadeljean/prod
   cd /opt/lacasadeljean/prod
   ```
2. Configurar `infra/env/prod.env` (permisos `600`, sin `CHANGE_ME_*`).
3. Autenticar Docker en GHCR con un token de **solo lectura** (`read:packages`) para que `deploy_prod_from_registry.sh` pueda hacer `pull`:
   ```bash
   echo "<GHCR_READ_PACKAGES_PAT>" | sudo docker login ghcr.io -u <GITHUB_USER> --password-stdin
   ```
4. Levantar stack inicial, ejecutar el primer backup y validar restore aislado:
   ```bash
   sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml -p lacasadeljean-prod --env-file infra/env/prod.env up -d
   sudo ./infra/scripts/backup_stack.sh infra/env/prod.env /var/backups/lacasadeljean
   ```
5. Instalar unidades `systemd` y habilitar el flag de autodeploy en `/etc/lacasadeljean/prod-autodeploy.env` (`chmod 600`):
   ```bash
   sudo mkdir -p /etc/lacasadeljean /var/lib/lacasadeljean/prod
   printf 'ENABLE_AUTO_DEPLOY=true\nREQUIRE_BACKUP_CHECK=true\n' | sudo tee /etc/lacasadeljean/prod-autodeploy.env >/dev/null
   sudo chmod 600 /etc/lacasadeljean/prod-autodeploy.env

   sudo cp infra/systemd/lacasadeljean-prod-deploy.service /etc/systemd/system/
   sudo cp infra/systemd/lacasadeljean-prod-deploy.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now lacasadeljean-prod-deploy.timer
   ```

---

## 4. Observabilidad y Prueba de Rollback

- **Estado del timer y logs en vivo (`journald`):**
  ```bash
  systemctl list-timers lacasadeljean-prod-deploy.timer
  journalctl -u lacasadeljean-prod-deploy.service -n 100 --no-pager
  ```
- **Digests desplegados actualmente y versión previa:**
  - `/var/lib/lacasadeljean/prod/current_release.env`
  - `/var/lib/lacasadeljean/prod/previous_release.env`
- **Rollback automático:** si `docker compose up -d`, el healthcheck de `api` o `smoke_prod.sh` fallan tras un pull, `deploy_prod_from_registry.sh` revierte automáticamente a `previous_release.env`, valida `smoke_prod.sh` y devuelve código de salida distinto de 0 para alertar en `journald`.
- **Rollback manual de emergencia por digest:**
  ```bash
  # Editar o exportar API_IMAGE / WEB_IMAGE / MCP_IMAGE desde previous_release.env o release.env
  sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml -p lacasadeljean-prod --env-file infra/env/prod.env up -d --remove-orphans
  ```

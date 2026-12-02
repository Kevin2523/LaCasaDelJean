# Cloudflare Tunnel — `infra/cloudflared`

Configuración de exposición segura sin abrir puertos en el router ni exponer la IP residencial del host Ubuntu.

- **Candidato PROD V2:** `https://tienda.mena.date` (enrutado al frontend `web`, que proxya `/api/`, `/media/` y `/health` hacia `api`).
- **Opción A (recomendada si el host ya corre `cloudflared` para `mena.date`):** reutilizar el túnel existente del host agregando un Public Hostname `tienda.mena.date` -> `http://127.0.0.1:4202` (ahorra ~96 MiB de RAM).
- **Opción B (túnel dedicado, perfil `tunnel`):** `docker-compose.yml` usa el perfil `tunnel` con `CLOUDFLARE_TUNNEL_TOKEN` definido en `.env` (o `config.yml` basado en `config.example.yml`).
- **Regla estricta:** nunca commitear archivos `*.json` de credenciales ni `config.yml` reales, ni modificar DNS/túnel real sin aprobación de cutover.

#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="docker-compose.agent.yml"

export LOCAL_UID="$(id -u)"
export LOCAL_GID="$(id -g)"

if [[ -z "${WEB_SESSION_SECRET:-}" ]]; then
  export WEB_SESSION_SECRET="$(python - <<'PY'
import secrets
print(secrets.token_hex(32))
PY
)"
  echo "[INFO] Generated temporary WEB_SESSION_SECRET for this shell."
fi

echo "[INFO] Building web image..."
docker compose -f "${COMPOSE_FILE}" build web

echo "[INFO] Starting web server on http://0.0.0.0:8000"
echo "[INFO] Same LAN access example: http://<SERVER_PC_IP>:8000"
docker compose -f "${COMPOSE_FILE}" up web

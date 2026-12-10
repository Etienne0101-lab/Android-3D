#!/usr/bin/env bash
# Gen3D Cloud installer — idempotent, safe to re-run.
#   ./deploy/install.sh            (from the repo root)
#   ./install.sh                   (from deploy/)
# What it does:
#   1. checks docker + `docker compose` are available
#   2. creates deploy/.env from deploy/.env.example if missing
#      (never overwrites an existing .env)
#   3. pulls images and brings the stack up (builds api + backend)
#   4. waits up to 120 s for /healthz (cloud, :8080) and /health (backend, :8000)
#   5. prints URLs + next steps
# Optional profiles are NOT started here; add them yourself:
#   docker compose -f deploy/docker-compose.yml --profile gpu up -d
#   docker compose -f deploy/docker-compose.yml --profile mcp up -d
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.yml"
ENV_FILE="$SCRIPT_DIR/.env"
ENV_EXAMPLE="$SCRIPT_DIR/.env.example"

echo "== Gen3D Cloud installer =="

# 1. Prerequisites
if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker is not installed or not on PATH." >&2
    echo "Install Docker Desktop (https://www.docker.com/products/docker-desktop) or Docker Engine, then re-run." >&2
    exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
    echo "ERROR: 'docker compose' (Compose V2 plugin) is not available." >&2
    echo "Update Docker to a version that bundles Compose V2, then re-run." >&2
    exit 1
fi
echo "docker: $(docker --version)"
echo "compose: $(docker compose version)"

# 2. .env — create from example only if missing, never overwrite.
if [ -f "$ENV_FILE" ]; then
    echo ".env already exists at $ENV_FILE — leaving it untouched."
else
    if [ ! -f "$ENV_EXAMPLE" ]; then
        echo "ERROR: $ENV_EXAMPLE is missing; cannot create .env." >&2
        exit 1
    fi
    cp "$ENV_EXAMPLE" "$ENV_FILE"
    echo "Created $ENV_FILE from .env.example."
    echo "Fill in DEEPSEEK_API_KEY / ZOO_API_TOKEN there if you have them (optional), then re-run this script."
fi

# 3. Pull + up (builds the api and backend images from local sources).
echo "Pulling images..."
docker compose -f "$COMPOSE_FILE" pull --ignore-pull-failures || true
echo "Starting stack..."
docker compose -f "$COMPOSE_FILE" up -d --build

# 4. Wait for health endpoints (120 s each).
wait_for() {
    local url="$1" label="$2" deadline=$((SECONDS + 120))
    echo -n "Waiting for $label ($url) ..."
    while [ "$SECONDS" -lt "$deadline" ]; do
        if curl -fsS "$url" >/dev/null 2>&1; then
            echo " OK"
            return 0
        fi
        sleep 5
        echo -n "."
    done
    echo " TIMEOUT after 120s"
    echo "Check status with: docker compose -f $COMPOSE_FILE ps; docker compose -f $COMPOSE_FILE logs ${label%% *}" >&2
    return 1
}

ok=1
wait_for "http://localhost:8080/healthz" "Gen3D Cloud API" || ok=0
wait_for "http://localhost:8000/health" "Gen3D backend" || ok=0

# 5. Summary.
echo
echo "== Gen3D Cloud is up =="
echo "  Cloud API (KittyCAD/KCL):  http://localhost:8080  (GET /healthz)"
echo "  Backend (FastAPI):         http://localhost:8000  (GET /health)"
echo "  MinIO console:             http://localhost:9001  (bucket: gen3d-assets)"
echo "  Redis:                     localhost:6379"
echo
echo "Next steps:"
echo "  - Set DEEPSEEK_API_KEY and (optionally) ZOO_API_TOKEN in $ENV_FILE, then re-run ./deploy/install.sh"
echo "    (re-running is safe: it never overwrites .env and just restarts the stack)."
echo "  - GPU diffusion worker: docker compose -f $COMPOSE_FILE --profile gpu up -d   (needs an NVIDIA GPU)"
echo "  - Zoo MCP server:       docker compose -f $COMPOSE_FILE --profile mcp up -d   (needs ZOO_API_TOKEN)"
echo "  - Logs:  docker compose -f $COMPOSE_FILE logs -f"
echo "  - Stop:  docker compose -f $COMPOSE_FILE down"
if [ "$ok" -ne 1 ]; then
    echo "WARNING: one or more health checks did not pass within 120 s — see above." >&2
    exit 1
fi

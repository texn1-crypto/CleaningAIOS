#!/usr/bin/env bash
set -euo pipefail

command -v docker >/dev/null || { echo "Docker Engine with Compose v2 is required"; exit 1; }
docker compose version >/dev/null || { echo "Docker Compose v2 is required"; exit 1; }
[[ -f .env ]] || { echo "Create .env from .env.example and fill required secrets"; exit 1; }

docker compose build
docker compose up -d db
docker compose run --rm migrate
docker compose up -d web worker scheduler

# Compose reads WEB_PORT from .env even when the parent shell does not.
published_web="$(docker compose port web 8000 | tail -n 1)"
published_port="${published_web##*:}"
if [[ "$published_web" != ?*:* || ! "$published_port" =~ ^[1-9][0-9]{0,4}$ ]] || (( published_port > 65535 )); then
  echo "Could not determine the published web port" >&2
  exit 1
fi

for _ in $(seq 1 60); do
  if curl -fsS --max-time 5 "http://127.0.0.1:${published_port}/health" >/dev/null 2>&1; then
    docker compose ps
    echo "CleaningAI OS is healthy"
    exit 0
  fi
  sleep 2
done

docker compose logs --tail=100
exit 1

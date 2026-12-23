#!/usr/bin/env bash
# Bring the server up to the latest EnerVelo from GitHub:  bash deploy/update.sh
# Takes a backup first, then rebuilds; new database changes are applied on start.
# The demo data is not reloaded, so what testers entered stays.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

bash deploy/backup.sh
git pull --ff-only
docker compose -f docker-compose.prod.yml --env-file .env up -d --build
docker image prune -f > /dev/null
echo "Updated to $(git log -1 --format='%h %s')."

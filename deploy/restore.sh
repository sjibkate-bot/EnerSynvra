#!/usr/bin/env bash
# Put EnerVelo back to a backup: the database and the uploaded files.
#
#   bash deploy/restore.sh                     lists the backups
#   bash deploy/restore.sh 2026-12-24-0300     restores that one (asks you to type RESTORE first)
#
# Everything entered after that backup is lost, so take a fresh backup first if in doubt.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="${ENERVELO_BACKUP_DIR:-/var/backups/enervelo}"
COMPOSE=(docker compose -f "$ROOT/docker-compose.prod.yml" --env-file "$ROOT/.env")

if [ $# -eq 0 ]; then
  echo "Backups in $DIR:"
  found=$(find "$DIR" -maxdepth 1 -name 'db-*.dump' -printf '%f\n' 2>/dev/null | sed 's#^db-##; s#\.dump$##' | sort)
  echo "${found:-  (none yet)}"
  echo "Restore one with:  bash deploy/restore.sh <name from the list>"
  exit 0
fi

STAMP="$1"
DB="$DIR/db-$STAMP.dump"
FILES="$DIR/files-$STAMP.tar.gz"
[ -f "$DB" ] || { echo "No database backup $DB"; exit 1; }
[ -f "$FILES" ] || { echo "No files backup $FILES"; exit 1; }

if [ "${ENERVELO_RESTORE_YES:-}" != "1" ]; then
  echo "This replaces everything in EnerVelo with the backup from $STAMP."
  read -r -p "Type RESTORE to go ahead: " answer
  [ "$answer" = "RESTORE" ] || { echo "Nothing changed."; exit 1; }
fi

echo "Stopping the app..."
"${COMPOSE[@]}" stop api web

echo "Restoring the database..."
"${COMPOSE[@]}" exec -T db psql -U postgres -q -c "DROP DATABASE IF EXISTS enersynvra_restore" postgres
"${COMPOSE[@]}" exec -T db psql -U postgres -q -c "CREATE DATABASE enersynvra_restore" postgres
"${COMPOSE[@]}" exec -T db pg_restore -U postgres -d enersynvra_restore --no-owner --role=postgres < "$DB"
# Swap in the restored copy only once it loaded completely.
"${COMPOSE[@]}" exec -T db psql -U postgres -q postgres <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('enersynvra', 'enersynvra_restore') AND pid <> pg_backend_pid();
DROP DATABASE enersynvra;
ALTER DATABASE enersynvra_restore RENAME TO enersynvra;
SQL

echo "Restoring the files..."
docker run --rm -v enervelo_files:/data -v "$DIR":/backup:ro alpine \
  sh -c "find /data -mindepth 1 -delete && tar xzf /backup/files-$STAMP.tar.gz -C /data && chown -R 10001:10001 /data"

echo "Starting the app..."
"${COMPOSE[@]}" up -d api web
echo "Restored to $STAMP."

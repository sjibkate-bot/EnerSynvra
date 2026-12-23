#!/usr/bin/env bash
# Back up EnerVelo: the database and the uploaded files, into /var/backups/enervelo.
# Runs every night from cron (see setup.sh); run it by hand any time:  bash deploy/backup.sh
# Copies older than 7 days are deleted.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="${ENERVELO_BACKUP_DIR:-/var/backups/enervelo}"
KEEP_DAYS="${ENERVELO_BACKUP_DAYS:-7}"
STAMP="$(date +%Y-%m-%d-%H%M)"
COMPOSE=(docker compose -f "$ROOT/docker-compose.prod.yml" --env-file "$ROOT/.env")

mkdir -p "$DIR"
chmod 700 "$DIR"

# Database: a compressed dump that pg_restore can read.
"${COMPOSE[@]}" exec -T db pg_dump -U postgres -Fc enersynvra > "$DIR/db-$STAMP.dump.part"
mv "$DIR/db-$STAMP.dump.part" "$DIR/db-$STAMP.dump"

# Uploaded files (site photos, signed approvals, documents).
docker run --rm -v enervelo_files:/data:ro -v "$DIR":/backup alpine \
  tar czf "/backup/files-$STAMP.tar.gz.part" -C /data .
mv "$DIR/files-$STAMP.tar.gz.part" "$DIR/files-$STAMP.tar.gz"

# A dump smaller than 10 KB means something went wrong.
size=$(stat -c %s "$DIR/db-$STAMP.dump")
if [ "$size" -lt 10240 ]; then
  echo "$(date) backup $STAMP looks too small ($size bytes): check it" >&2
  exit 1
fi

find "$DIR" -name 'db-*.dump' -mtime +"$KEEP_DAYS" -delete
find "$DIR" -name 'files-*.tar.gz' -mtime +"$KEEP_DAYS" -delete
find "$DIR" -name '*.part' -mmin +60 -delete

echo "$(date) backup $STAMP done: database $(du -h "$DIR/db-$STAMP.dump" | cut -f1), files $(du -h "$DIR/files-$STAMP.tar.gz" | cut -f1)"

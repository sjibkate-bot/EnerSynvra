#!/usr/bin/env bash
# One-time setup of EnerVelo on a fresh Ubuntu 24.04 server. Run as root from the repository folder:
#
#   bash deploy/setup.sh demo.enervelo.com
#
# It installs Docker, opens only SSH, HTTP and HTTPS in the firewall, writes .env with new random
# passwords (kept on this server only), starts EnerVelo behind HTTPS, and schedules nightly backups.
# Running it again is safe: an existing .env is kept, so passwords do not change.
set -euo pipefail

DOMAIN="${1:-demo.enervelo.com}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

if [ "$(id -u)" -ne 0 ]; then echo "Run this as root (you log in as root on the droplet)."; exit 1; fi

say "1/6  Installing Docker and tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q docker.io docker-compose-v2 ufw cron curl openssl
systemctl enable --now docker cron

say "2/6  Firewall: only SSH, HTTP and HTTPS"
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable

say "3/6  Passwords and keys (.env, readable by root only)"
if [ -f .env ]; then
  echo "Keeping the existing .env."
else
  rand() { openssl rand -hex "$1"; }
  # A demo password people can type: 12 letters and digits, no look-alikes (0/O, 1/l/I).
  # (openssl output is finite, so no part of this pipe is cut short, which strict mode would stop on)
  demo="Ev-$(openssl rand -base64 48 | tr -dc 'ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789' | cut -c1-12)"
  umask 077
  cat > .env <<EOF
DOMAIN=$DOMAIN
POSTGRES_PASSWORD=$(rand 24)
APP_DB_PASSWORD=$(rand 24)
JWT_SECRET=$(rand 32)
DEMO_PASSWORD=$demo
EOF
  echo "Written."
fi
chmod 600 .env
grep -q "^DOMAIN=$DOMAIN$" .env || sed -i "s/^DOMAIN=.*/DOMAIN=$DOMAIN/" .env

say "4/6  Building and starting EnerVelo (the first build takes a few minutes)"
docker compose -f docker-compose.prod.yml --env-file .env up -d --build

say "5/6  Waiting for https://$DOMAIN (Caddy is getting the certificate)"
ok=""
for _ in $(seq 1 60); do
  if curl -fsS "https://$DOMAIN/api/health" > /dev/null 2>&1; then ok=1; break; fi
  sleep 5
done
if [ -n "$ok" ]; then
  echo "https://$DOMAIN is answering."
else
  echo "https://$DOMAIN is not answering yet. Check that the domain points at this server, then:"
  echo "  docker compose -f docker-compose.prod.yml logs caddy api"
fi

say "6/6  Nightly backups at 03:00 India time, 7 days kept"
chmod +x deploy/*.sh
cat > /etc/cron.d/enervelo-backup <<EOF
# EnerVelo nightly backup (21:30 UTC is 03:00 IST)
30 21 * * * root $ROOT/deploy/backup.sh >> /var/log/enervelo-backup.log 2>&1
EOF
chmod 644 /etc/cron.d/enervelo-backup

say "Done"
echo "Site:      https://$DOMAIN"
echo "Sign in:   demo@iniksa.com (and the other demo users)"
echo "Password:  $(grep '^DEMO_PASSWORD=' .env | cut -d= -f2)"
echo "Keep this password private; it is stored in $ROOT/.env on this server only."

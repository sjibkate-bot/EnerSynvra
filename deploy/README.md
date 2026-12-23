# Running EnerVelo on a server

For the public demo at `demo.enervelo.com` on a DigitalOcean droplet (Ubuntu 24.04, 4 GB).

## First time

1. Point the domain at the server: an **A** record, name `demo`, value the droplet's IP.
2. Log in: `ssh root@<droplet IP>`
3. Get the code and run the setup:

   ```
   git clone https://github.com/sjibkate-bot/EnerSynvra /opt/enervelo
   cd /opt/enervelo
   bash deploy/setup.sh demo.enervelo.com
   ```

   It installs Docker, opens only SSH, HTTP and HTTPS, writes `.env` with new random passwords,
   starts EnerVelo behind HTTPS, and schedules a nightly backup. At the end it prints the demo
   password. Every demo user (demo@, sales@, finance@ and so on) signs in with it.

## Everyday commands (from /opt/enervelo)

| To | Run |
|---|---|
| Update to the latest code | `bash deploy/update.sh` (takes a backup first) |
| Take a backup now | `bash deploy/backup.sh` |
| List backups | `bash deploy/restore.sh` |
| Restore a backup | `bash deploy/restore.sh 2026-12-24-0300` |
| See the demo password | `grep DEMO_PASSWORD .env` |
| Change the demo password | edit `DEMO_PASSWORD` in `.env`, then `docker compose -f docker-compose.prod.yml --env-file .env run --rm setup python scripts/db.py set-passwords` |
| See what is running | `docker compose -f docker-compose.prod.yml ps` |
| Read the logs | `docker compose -f docker-compose.prod.yml logs --tail 100 api caddy` |
| Restart | `docker compose -f docker-compose.prod.yml --env-file .env restart` |

## What protects it

- HTTPS from Let's Encrypt, renewed by Caddy by itself.
- Only ports 22, 80 and 443 are open; the database is not reachable from outside.
- Passwords and the signing key live only in `.env` on the server (readable by root only, never in Git).
  The API refuses to start with the laptop defaults.
- The sign-in page shows no demo password.
- After 5 wrong passwords for one email, that email waits 15 minutes; one connection that keeps
  failing across many emails is paused too.
- Backups every night at 03:00 India time in `/var/backups/enervelo`, 7 days kept.
  They sit on the same server, so they protect against mistakes, not against losing the server;
  copying them to another place is the next step.

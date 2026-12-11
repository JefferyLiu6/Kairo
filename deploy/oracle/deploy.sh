#!/usr/bin/env bash
# Pull the latest code and rebuild/restart the backend on the Oracle VM.
# User data lives in Docker volumes, so it is kept across every redeploy.
#
#   cd ~/kairo && bash deploy/oracle/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/../.."

git pull --ff-only
bash deploy/oracle/dc.sh up -d --build backend caddy

# The Caddyfile is mounted as one file, and a running container keeps the copy it started
# with. Restart Caddy when the two differ, so a change to the file takes effect. This drops
# connections for a second or two, and only on a deploy that changed the file.
if ! bash deploy/oracle/dc.sh exec -T caddy cat /etc/caddy/Caddyfile | cmp -s - deploy/oracle/Caddyfile; then
  echo "Caddyfile changed: restarting Caddy"
  bash deploy/oracle/dc.sh restart caddy
fi
docker image prune -f >/dev/null
bash deploy/oracle/dc.sh ps

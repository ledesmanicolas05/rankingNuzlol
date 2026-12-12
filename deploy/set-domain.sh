#!/usr/bin/env bash
# Serve the app on a new domain (e.g. a DuckDNS name) and send the old
# sslip.io address there with a permanent redirect, so old links keep working.
# Usage: bash /opt/nuzlol/deploy/set-domain.sh rankingnuzlol.duckdns.org
set -euo pipefail

NEW="${1:?Usage: set-domain.sh <new-domain>}"
PUBLIC_IP="$(curl -fsS https://api.ipify.org)"
OLD="${PUBLIC_IP//./-}.sslip.io"

# The new name must already point at this server, or Caddy cannot get its HTTPS certificate.
RESOLVED="$(getent hosts "$NEW" | awk '{print $1}' | head -1 || true)"
if [ "$RESOLVED" != "$PUBLIC_IP" ]; then
  echo "ERROR: $NEW points to '${RESOLVED:-nothing}', not to this server ($PUBLIC_IP)."
  echo "Set the IP in DuckDNS first, wait a minute and run this again."
  exit 1
fi

cd /opt/nuzlol
{
  sed "s|{DOMAIN}|$NEW|" deploy/Caddyfile
  printf '\n%s {\n    redir https://%s{uri} permanent\n}\n' "$OLD" "$NEW"
} | sudo tee /etc/caddy/Caddyfile >/dev/null

sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
echo "Done! The app is now at https://$NEW (and $OLD redirects there)."

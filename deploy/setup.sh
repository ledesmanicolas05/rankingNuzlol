#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 22.04/24.04 VM (Oracle Cloud Always Free).
# Usage: bash /opt/nuzlol/deploy/setup.sh  (see DEPLOY.md for the deploy key step)
set -euo pipefail

REPO_URL="${REPO_URL:-git@github.com:ledesmanicolas05/rankingNuzlol.git}"
BRANCH="${BRANCH:-main}"
APP_DIR=/opt/nuzlol

echo "==> Installing system packages"
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip git curl debian-keyring debian-archive-keyring apt-transport-https
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
  sudo apt-get update -y && sudo apt-get install -y caddy
fi

echo "==> Opening ports 80/443 in the VM firewall (Oracle images block them by default)"
# Insert before the image's catch-all REJECT rule; skip if already allowed.
for port in 80 443; do
  if ! sudo iptables -C INPUT -m state --state NEW -p tcp --dport "$port" -j ACCEPT 2>/dev/null; then
    reject_line=$(sudo iptables -L INPUT --line-numbers -n | awk '$2=="REJECT"{print $1; exit}')
    sudo iptables -I INPUT "${reject_line:-1}" -m state --state NEW -p tcp --dport "$port" -j ACCEPT
  fi
done
sudo apt-get install -y iptables-persistent || true
sudo netfilter-persistent save || true

echo "==> Fetching the code"
sudo mkdir -p "$APP_DIR" && sudo chown "$USER" "$APP_DIR"
if [ ! -d "$APP_DIR/.git" ]; then
  git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
python3 -m venv venv
venv/bin/pip install --upgrade pip
venv/bin/pip install -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')|" .env
  echo
  echo "!! Edit $APP_DIR/.env now (DATABASE_URL and RIOT_API_KEY), then run this script again."
  exit 1
fi

echo "==> Database migrations"
FLASK_APP=run.py venv/bin/flask db upgrade
FLASK_APP=run.py venv/bin/flask seed-shop

echo "==> Services"
sudo cp deploy/nuzlol-web.service deploy/nuzlol-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nuzlol-web nuzlol-worker

PUBLIC_IP=$(curl -s https://api.ipify.org)
DOMAIN="${DOMAIN:-${PUBLIC_IP//./-}.sslip.io}"
echo "==> Caddy (HTTPS) for $DOMAIN"
sed "s|{DOMAIN}|$DOMAIN|" deploy/Caddyfile | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl reload caddy || sudo systemctl restart caddy

echo
echo "Done! Open: https://$DOMAIN"

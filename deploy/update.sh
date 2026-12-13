#!/usr/bin/env bash
# Pull the latest code and restart. Usage: bash /opt/nuzlol/deploy/update.sh
set -euo pipefail
cd /opt/nuzlol
git pull --ff-only
venv/bin/pip install -r requirements.txt
FLASK_APP=run.py venv/bin/flask db upgrade
FLASK_APP=run.py venv/bin/flask seed-shop   # adds new shop items, never duplicates
sudo systemctl restart nuzlol-web nuzlol-worker
echo "Updated."

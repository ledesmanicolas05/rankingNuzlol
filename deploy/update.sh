#!/usr/bin/env bash
# Pull the latest code and restart. Usage: bash /opt/nuzlol/deploy/update.sh
# The braces make bash read the whole file before running it, so the git pull below cannot
# change the script mid-run; after pulling, it re-runs itself so the *new* steps always apply.
{
set -euo pipefail
cd /opt/nuzlol

if [ -z "${NUZLOL_PULLED:-}" ]; then
    git pull --ff-only
    NUZLOL_PULLED=1 exec bash deploy/update.sh "$@"
fi

venv/bin/pip install -r requirements.txt
FLASK_APP=run.py venv/bin/flask db upgrade
FLASK_APP=run.py venv/bin/flask seed-shop   # adds new shop items, never duplicates
sudo systemctl restart nuzlol-web nuzlol-worker
echo "Updated."
exit 0
}

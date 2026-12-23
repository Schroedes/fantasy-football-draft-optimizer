#!/bin/sh
set -e

# One-time import: a database dropped in the app's config folder replaces the
# current one. It is moved, not copied, because it holds ESPN login cookies.
if [ -f /config/ffdo.db ]; then
    if [ -f /data/ffdo.db ]; then
        mv /data/ffdo.db /data/ffdo.db.before-import
    fi
    mv /config/ffdo.db /data/ffdo.db
    echo "Imported ffdo.db"
fi

# An empty host listens on both IPv4 and IPv6. Home Assistant gives apps an IPv6
# address, and homeassistant.local often resolves to IPv6 first.
exec /app/.venv/bin/uvicorn ffdo.api.app:app --host "" --port 8000 --no-access-log

#!/usr/bin/env bash
# Start the desktop app from this checkout (system Python: it has GTK).
exec /usr/bin/python3 "$(dirname "$(readlink -f "$0")")/app.py" "$@"

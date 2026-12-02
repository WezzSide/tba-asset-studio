#!/usr/bin/env bash
# Install everything needed to render and print TBA labels on a NIIMBOT D110.
# User-space only (no sudo). Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")"

# The venv must use the system Python: standalone builds (uv, pyenv) ship
# without AF_BLUETOOTH, which breaks Bluetooth printing.
PY=/usr/bin/python3
"$PY" -c 'import socket; socket.AF_BLUETOOTH' 2>/dev/null \
  || { echo "!! $PY has no Bluetooth socket support"; exit 1; }

if command -v uv >/dev/null; then
  uv venv .venv -q --allow-existing --python "$PY"
  uv pip install -q -p .venv -r requirements.txt
else
  "$PY" -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
echo "ok  python driver (niimprint) in .venv"

# Optional second driver: niimblue-cli (BLE / serial)
if command -v npm >/dev/null; then
  npm ls -g @mmote/niimblue-node >/dev/null 2>&1 || npm install -g @mmote/niimblue-node
  echo "ok  niimblue-cli"
else
  echo "--  npm not found, skipping niimblue-cli (optional)"
fi

.venv/bin/python tba_labels.py render

# Desktop app: launcher + icon for this user. It runs from this folder: re-run after moving it.
if /usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")' 2>/dev/null; then
  ID=io.github.wezzside.TbaLabelStudio
  DATA=${XDG_DATA_HOME:-$HOME/.local/share}
  install -Dm644 packaging/$ID.svg "$DATA/icons/hicolor/scalable/apps/$ID.svg"
  install -d "$DATA/applications"
  sed "s|^Exec=.*|Exec=\"$PWD/app.sh\"|" packaging/$ID.desktop > "$DATA/applications/$ID.desktop"
  echo "ok  desktop app 'TBA Label Studio' added to the app menu"
else
  echo "--  desktop app needs: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
fi

echo
command -v bluetoothctl >/dev/null \
  && echo "ok  bluetoothctl" || echo "!!  bluetoothctl missing: sudo apt install bluez"
id -nG | grep -qw dialout \
  && echo "ok  dialout group (USB printing)" \
  || echo "--  USB printing needs: sudo usermod -aG dialout \$USER  (then log out and in)"
echo
echo "Next: switch the D110 on, close the phone app, then:"
echo "  .venv/bin/python tba_labels.py scan"

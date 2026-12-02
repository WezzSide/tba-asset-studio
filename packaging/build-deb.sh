#!/usr/bin/env bash
# Build dist/tba-label-studio_<version>_all.deb. No sudo needed; run ./setup.sh first.
#   packaging/build-deb.sh [version]
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=${1:-1.0.0}
PKG=tba-label-studio
ID=io.github.wezzside.TbaLabelStudio
ROOT=$(mktemp -d)
trap 'rm -rf "$ROOT"' EXIT
APP=$ROOT/usr/share/$PKG
chmod 755 "$ROOT"

install -d "$ROOT/DEBIAN" "$ROOT/usr/bin" "$APP/niimprint" "$ROOT/usr/share/doc/$PKG" \
  "$ROOT/usr/share/applications" "$ROOT/usr/share/icons/hicolor/scalable/apps"
install -m644 app.py studio.py studio.html tba_labels.py templates.json labels.example.json "$APP"

# niimprint is not in the Ubuntu archive, so ship the copy setup.sh installed (MIT licence).
NP=$(.venv/bin/python -c 'import niimprint, os; print(os.path.dirname(niimprint.__file__))')
install -m644 "$NP"/*.py "$APP/niimprint"
install -m644 "$NP"/../niimprint-*.dist-info/licenses/LICENSE "$ROOT/usr/share/doc/$PKG/niimprint-LICENSE"

printf '#!/bin/sh\nexec /usr/bin/python3 /usr/share/%s/app.py "$@"\n' "$PKG" > "$ROOT/usr/bin/$PKG"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/share/%s/studio.py "$@"\n' "$PKG" > "$ROOT/usr/bin/$PKG-web"
chmod 755 "$ROOT/usr/bin/$PKG" "$ROOT/usr/bin/$PKG-web"
install -m644 packaging/$ID.desktop "$ROOT/usr/share/applications"
install -m644 packaging/$ID.svg "$ROOT/usr/share/icons/hicolor/scalable/apps"

cat > "$ROOT/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0 (>= 4.12), gir1.2-adw-1 (>= 1.5), python3-pil (>= 10.1), python3-qrcode, python3-serial, fonts-dejavu-core, bluez
Maintainer: The Black Agency <WezzSide@users.noreply.github.com>
Description: Label studio for the NIIMBOT D110
 Design and print asset tags, cable flags, office signs, QR codes and shop
 labels with EAN barcodes on a NIIMBOT D110, over Bluetooth or USB.
 Installs the desktop app (tba-label-studio) and the browser version
 (tba-label-studio-web).
EOF

mkdir -p dist
dpkg-deb --build --root-owner-group "$ROOT" "dist/${PKG}_${VERSION}_all.deb"

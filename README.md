# TBA Label Studio

Design and print labels on a NIIMBOT D110 from Ubuntu, without the NIIMBOT phone app:
asset tags, cable flags, office and shop labels, QR codes and EAN barcodes.

![label sheet](docs/preview.png)

## Install the app
Download `tba-label-studio_1.0.0_all.deb` from the
[latest release](https://github.com/WezzSide/tba-asset-studio/releases/latest), then:
```bash
sudo apt install ./tba-label-studio_1.0.0_all.deb
```
Needs Ubuntu 24.04 or newer (GTK 4.12, libadwaita 1.5). This installs **TBA Label Studio**
in the app menu (`tba-label-studio`) and the browser version (`tba-label-studio-web`).
It starts with two example labels and no printer; your labels and printer setting live in
`~/.config/tba-label-studio/labels.json`.

## Connect the printer
1. Switch the D110 on and close the NIIMBOT app on your phone (the printer serves one
   device at a time).
2. In the studio press **Printer**, then **Scan**, pick the entry marked "use this one"
   and save. No pairing is needed.

Bluetooth is the tested connection. USB (`/dev/ttyACM0`, needs the `dialout` group and a
data cable) is supported by the driver but has not been tested on a real printer.
If printing fails, see [docs/d110.md](docs/d110.md).

## Work from a checkout
```bash
./setup.sh        # user-space only, no sudo, safe to re-run
```
This also adds a launcher to your app menu that starts the checkout; it takes priority
over the installed package's launcher. A checkout keeps its labels in its own
`labels.json`, separate from the installed app's.

| Piece | What | Where |
|---|---|---|
| `niimprint` + `pyserial` | Python driver (Bluetooth RFCOMM + USB serial) | `.venv/` |
| `pillow`, `qrcode` | Label rendering | `.venv/` |
| `@mmote/niimblue-node` | `niimblue-cli` (BLE/serial CLI, alternative driver) | npm global |
| `tba_labels.py` + `labels.json` | Label generator/printer | here |
| `studio.py` + `templates.json` | Label studio engine and browser server | here |
| `app.py` / `studio.html` | Desktop and browser interface | here |
| `packaging/` | Icon, launcher and `.deb` build script | here |

## Label studio
```bash
./app.sh          # desktop app (also in the app menu as "TBA Label Studio" after ./setup.sh)
./studio.sh       # the same studio in the browser: http://127.0.0.1:8110
```
Both are the same studio: `studio.py` holds the logic, `app.py` (GTK 4 / libadwaita) and
`studio.html` are two interfaces on top of it, in the same dark style. The **Printer**
button scans for the D110 and stores its address.
Pick a label type, type, watch the live preview, press **Print**. For asset tags, the
device type is detected from the name and the next free `AST-CCNNNNNN` ID is proposed
(same scheme as Asset Label Studio v1.2.2). **Save to set** stores the label in
`labels.json`; saved labels can be edited, reprinted or printed all at once.

**Start from a template** offers ready-made labels for offices, IT management and shops;
add your own in `templates.json`. The **Shop product** type prints a name, a price and an
EAN-13/EAN-8 barcode (12-digit UPC-A is accepted too); a wrong check digit is refused. The
**QR code** type takes a link, a Wi-Fi code or any short text.

The printer address lives under `"printer"` in `labels.json`. The next free ID only looks
at labels saved in the studio: if you also issue IDs elsewhere, check there first.

## Build the package
```bash
packaging/build-deb.sh                      # -> dist/tba-label-studio_1.0.0_all.deb
```

## Limits in 1.0
- Labels are 40 × 12 mm. Another roll size means editing `label_mm` in `labels.json`;
  there is no setting for it in the app.
- EAN bars are 0.25 mm wide, slightly under the official minimum. Scan a printed label
  before printing a batch.

## Tests
```bash
./test.sh         # engine + web server, then the desktop app with a fake printer
```
The tests use a throwaway label file and never touch the printer.

## Command line
```bash
.venv/bin/python tba_labels.py render            # -> out/*.png, out/_sheet.png
.venv/bin/python tba_labels.py scan              # find the D110 (close the phone app first)
.venv/bin/python tba_labels.py print brand -a <MAC>          # one test label
.venv/bin/python tba_labels.py print all -a <MAC>            # whole set
.venv/bin/python tba_labels.py print asset-002 -a /dev/ttyACM0 -c usb   # over USB
```

`labels.json` holds your own labels and printer address. It is created from
`labels.example.json` on first run and is not in git. Edit it to add labels by hand; types: `brand`, `property`, `asset`, `cable`, `text`, `qr`, `product`.

Printer facts, connecting and troubleshooting: [docs/d110.md](docs/d110.md).

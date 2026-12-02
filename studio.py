#!/usr/bin/env python3
"""Local label studio for the NIIMBOT D110.

  studio.py            # serve http://127.0.0.1:8110 and open it in the browser
  studio.py --no-open  # serve only
  studio.py --port N   # another port

Asset IDs and device-type detection follow Asset Label Studio v1.2.2
(AST-CCNNNNNN: two-digit device class + six-digit sequence).
"""
import csv, io, json, re, sys, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import qrcode

import tba_labels as tl

PORT = 8110
CFG = tl.CFG
PAGE = tl.HERE / "studio.html"
TEMPLATES = tl.HERE / "templates.json"
LOCK = threading.Lock()         # guards labels.json and the printer's single connection

# kind: (label, class code) -- Asset Label Studio "Smart Asset ID v1"
KINDS = {
    "laptop": ("Laptop", "11"), "desktop": ("Desktop", "12"), "server": ("Server", "21"),
    "vm": ("Virtual machine", "22"), "sbc": ("Single-board computer", "23"), "nas": ("NAS", "24"),
    "firewall": ("Firewall", "31"), "router": ("Router", "32"), "switch": ("Switch", "33"),
    "ap": ("Access point", "34"), "mobile": ("Mobile device", "41"), "iot": ("IoT device", "42"),
    "printer": ("Printer", "51"), "storage": ("Storage device", "52"), "other": ("Other device", "90"),
}
SMART_ID = re.compile(r"^AST-(\d{2})(\d{6})$")
KIND_RULES = [(k, re.compile(rx, re.I)) for k, rx in [
    ("sbc", r"\b(?:raspberry[\s_-]*pi|rpi[\s_-]*\d+[a-z]*|rb[\s_-]*0*\d+[a-z]*|pi[\s_-]*[0-9][a-z]*|jetson[\w-]*|rock[\s_-]*pi|orangepi|sbc)\b"),
    ("firewall", r"\b(?:firewall|opnsense|pfsense|fw[\s_-]*\d+)\b"),
    ("nas", r"\b(?:nas[\s_-]*\d*|synology|qnap|truenas)\b"),
    ("laptop", r"\b(?:laptop[\s_-]*\d*|notebook|probook|elitebook|zbook|thinkpad|macbook|zenbook|latitude|ideapad|lpt[\s_-]*\d+)\b"),
    ("desktop", r"\b(?:desktop[\s_-]*\d*|prodesk|elitedesk|thinkcentre|optiplex|imac|ws[\s_-]*\d+|pc[\s_-]*\d+)\b"),
    ("vm", r"\b(?:virtual[\s_-]*machine|vm[\s_-]*\d+|vm|vps[\s_-]*\d*)\b"),
    ("server", r"\b(?:server[\s_-]*\d*|proliant|poweredge|microserver|srv[\s_-]*\d+|hypervisor)\b"),
    ("router", r"\b(?:router[\s_-]*\d*|fritz[!\s_-]*box|rtr[\s_-]*\d+)\b"),
    ("switch", r"\b(?:switch[\s_-]*\d*|sw[\s_-]*\d+)\b"),
    ("ap", r"\b(?:access[\s_-]*point|ap[\s_-]*\d+|uap[\s_-]*\d*)\b"),
    ("mobile", r"\b(?:iphone|ipad|pixel[\s_-]*\d*|galaxy|smartphone|tablet|mobile[\s_-]*\d*)\b"),
    ("iot", r"\b(?:iot[\s_-]*\d*|esp32|esp8266|arduino|sensor[\s_-]*\d*)\b"),
    ("printer", r"\b(?:printer[\s_-]*\d*|laserjet|deskjet|ecotank)\b"),
    ("storage", r"\b(?:ssd[\s_-]*\d*|hdd[\s_-]*\d*|nvme|external[\s_-]*drive|storage[\s_-]*device)\b"),
]]
# type -> (required fields, optional fields)
FIELDS = {
    "asset": (("tag", "name"), ("role",)), "cable": (("text",), ("note",)),
    "qr": (("data",), ("title", "sub")), "product": ((), ("name", "price", "ean")),
    "text": (("title",), ("sub",)), "brand": (("title",), ("sub",)), "property": (("title",), ("sub",)),
}
# What the interfaces show; shared by the web page and the desktop app so they cannot drift.
UI = {
    "types": {"asset": "Asset tag", "cable": "Cable flag", "text": "Text", "brand": "Banner",
              "property": "Framed", "qr": "QR code", "product": "Shop product"},
    "forms": {      # type -> [field, caption]; "kind" is the device-type chooser, not a label field
        "asset": [["name", "Device name or hostname"], ["kind", "Device type"],
                  ["tag", "Asset ID"], ["role", "Role (small line)"]],
        "cable": [["text", "Text"], ["note", "Note (small line)"]],
        "text": [["title", "Text"], ["sub", "Second line (optional)"]],
        "brand": [["title", "Title"], ["sub", "Subtitle"]],
        "property": [["title", "Top line"], ["sub", "Main line"]],
        "qr": [["data", "QR content (link, Wi-Fi code or text)"], ["title", "Title"],
               ["sub", "Second line (optional)"]],
        "product": [["name", "Product name"], ["price", "Price"],
                    ["ean", "EAN-13 / EAN-8 barcode number"]],
    },
    "defaults": {"cable": {"note": "TBA"},
                 "brand": {"title": "THE BLACK AGENCY", "sub": "INTELLIGENT SYSTEMS"},
                 "property": {"title": "PROPERTY OF", "sub": "THE BLACK AGENCY"}},
}


class Bad(Exception):
    """Request the user can fix; shown as-is in the page."""


def infer_kind(name):
    """Device type from a name/hostname/model, or None when unknown or ambiguous."""
    s = re.sub(r"[_.]", "-", name.lower())
    found = [k for k, rx in KIND_RULES if rx.search(s)]
    return found[0] if len(found) == 1 else None


def next_id(kind, labels):
    """One higher than the largest AST id of this class among the saved labels."""
    code, highest = KINDS[kind][1], 0
    for s in labels:
        m = SMART_ID.match(s.get("tag", ""))
        if m and m[1] == code:
            highest = max(highest, int(m[2]))
    return f"AST-{code}{highest + 1:06d}"


def read_cfg():
    return json.loads(CFG.read_text())


def write_cfg(cfg):
    """Keep labels.json hand-editable: one label per line."""
    head = {k: v for k, v in cfg.items() if k != "labels"}
    rows = ",\n".join("    " + json.dumps(s, ensure_ascii=False) for s in cfg["labels"])
    CFG.write_text(json.dumps(head, indent=2, ensure_ascii=False)[:-2]
                   + ',\n  "labels": [\n' + rows + "\n  ]\n}\n")


def clean(raw):
    """Validate a label spec from the page and give it an id."""
    kind = raw.get("type")
    if kind not in FIELDS:
        raise Bad("Choose a label type.")
    required, optional = FIELDS[kind]
    spec = {"type": kind}
    for f in required + optional:
        v = " ".join(str(raw.get(f, "")).split())
        if len(v) > (200 if f == "data" else 60):
            raise Bad(f"'{f}' is too long.")
        if not v and f in required:
            raise Bad(f"Fill in '{f}'.")
        spec[f] = v
    if kind == "asset":
        spec["tag"] = spec["tag"].upper()
    if kind == "qr":                      # modules under 2 px do not scan reliably off thermal paper
        q = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
        q.add_data(spec["data"])
        q.make(fit=True)
        if q.modules_count * 2 > tl.HEAD_PX - 12:
            raise Bad("QR content is too long to scan from a 12 mm label: shorten it.")
    if kind == "product":
        if not spec["name"] and not spec["ean"]:
            raise Bad("Fill in a product name or an EAN.")
        if spec["ean"]:
            try:
                spec["ean"] = tl.ean_normalize(spec["ean"])
            except ValueError as e:
                raise Bad(str(e))
    base = {"asset": spec.get("tag"), "cable": "cable-" + spec.get("text", ""),
            "qr": spec.get("title") or spec.get("data"),
            "product": spec.get("ean") or spec.get("name")}.get(kind) or spec["title"]
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or kind
    return {"id": str(raw.get("id") or slug), **spec}


def png(spec, cfg):
    w_mm, h_mm = cfg["label_mm"]
    buf = io.BytesIO()
    tl.render(spec, w_mm * tl.DPMM, h_mm * tl.DPMM).save(buf, "PNG")
    return buf.getvalue()


def models():
    """Distinct device models from the Google Workspace export, for name suggestions."""
    out = set()
    for f in (f for d in {tl.HERE.parent, CFG.parent} for f in d.glob("*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            out.update(r.get("Model", "").strip() for r in csv.DictReader(fh))
    return sorted(out - {""})


def state():
    cfg = read_cfg()
    return {"label_mm": cfg["label_mm"], "labels": cfg["labels"], "printer": cfg.get("printer", {}),
            "kinds": [{"key": k, "label": v[0], "code": v[1]} for k, v in KINDS.items()],
            "models": models(), "templates": json.loads(TEMPLATES.read_text()), "ui": UI}


def api(path, body):
    cfg = read_cfg()
    if path == "/api/suggest":           # name -> device type, next free id, default role
        kind = body.get("kind") or infer_kind(str(body.get("name", "")))
        if kind not in KINDS:
            return {"kind": None}
        return {"kind": kind, "tag": next_id(kind, cfg["labels"]), "role": KINDS[kind][0].upper()}
    if path == "/api/save":
        spec = clean(body)
        png(spec, cfg)                    # must render before it is stored
        cfg["labels"] = [s for s in cfg["labels"] if s["id"] != spec["id"]] + [spec]
        write_cfg(cfg)
        return {"id": spec["id"], **state()}
    if path == "/api/delete":
        cfg["labels"] = [s for s in cfg["labels"] if s["id"] != body.get("id")]
        write_cfg(cfg)
        return state()
    if path == "/api/printer":            # {"addr": MAC or serial port, "conn": bluetooth|usb}
        addr, conn = str(body.get("addr", "")).strip(), body.get("conn", "bluetooth")
        ok = re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}", addr) if conn == "bluetooth" else addr.startswith("/dev/")
        if conn not in ("bluetooth", "usb") or not ok:
            raise Bad("Enter a Bluetooth address like AA:BB:CC:DD:EE:FF, or a USB port like /dev/ttyACM0.")
        cfg["printer"] = {"density": 3, "rotate": 90, **cfg.get("printer", {}), "addr": addr.upper() if conn == "bluetooth" else addr, "conn": conn}
        write_cfg(cfg)
        return state()
    if path == "/api/print":              # {"ids": [...]} saved labels, or {"spec": {...}} unsaved
        pr = cfg.get("printer", {})
        if not pr.get("addr"):
            raise Bad("No printer set: choose one under Printer.")
        saved = {s["id"]: s for s in cfg["labels"]}
        specs = [clean(body["spec"])] if "spec" in body else [saved[i] for i in body.get("ids", []) if i in saved]
        if not specs:
            raise Bad("Nothing to print.")
        copies = max(1, min(20, int(body.get("copies", 1))))
        w_mm, h_mm = cfg["label_mm"]
        images = [tl.render(s, w_mm * tl.DPMM, h_mm * tl.DPMM) for s in specs]
        try:
            tl.send(images, pr["addr"], pr.get("conn", "bluetooth"), copies,
                    pr.get("density", 3), pr.get("rotate", 90))
        except OSError as e:
            raise Bad(f"Printing failed ({e}). Is the printer on, loaded with labels, and the phone app closed?")
        return {"printed": len(specs) * copies}
    raise Bad("Unknown action.")


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, data, ctype="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            return self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state":
            return self.reply(200, state())
        m = re.fullmatch(r"/api/label/(.+)\.png", path)
        cfg = read_cfg()
        spec = m and next((s for s in cfg["labels"] if s["id"] == m[1]), None)
        if spec:
            return self.reply(200, png(spec, cfg), "image/png")
        self.reply(404, {"error": "Not found."})

    def do_POST(self):
        # Requiring JSON keeps other websites from triggering prints via a plain form post.
        if self.headers.get("Content-Type") != "application/json":
            return self.reply(415, {"error": "JSON only."})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/preview":
                return self.reply(200, png(clean(body), read_cfg()), "image/png")
            if self.path == "/api/scan":         # slow, and needs neither the file nor the printer
                return self.reply(200, {"printers": tl.scan()})
            with LOCK:
                self.reply(200, api(self.path, body))
        except (Bad, ValueError, KeyError) as e:
            self.reply(400, {"error": str(e) if isinstance(e, Bad) else f"Invalid request: {e}"})
        except Exception as e:               # printer/driver failures: report, keep serving
            self.reply(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if "--port" in sys.argv:
        PORT = int(sys.argv[sys.argv.index("--port") + 1])
    url = f"http://127.0.0.1:{PORT}"
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"TBA label studio on {url}  (Ctrl+C to stop)")
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass

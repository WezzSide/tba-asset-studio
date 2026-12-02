#!/usr/bin/env python3
"""TBA label tool for the NIIMBOT D110 (203 dpi, 12 mm / 96 px printhead).

  tba_labels.py render                 # labels.json -> out/*.png + out/_sheet.png
  tba_labels.py scan                   # list nearby Bluetooth devices (find the D110)
  tba_labels.py print asset-002 -a AA:BB:CC:DD:EE:FF        # Bluetooth (classic addr)
  tba_labels.py print all -a /dev/ttyACM0 -c usb            # USB serial
"""
import argparse, json, os, shutil, subprocess, sys, time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"


def config_path():
    """labels.json beside the code in a checkout, per-user when installed read-only.

    It holds your own labels and printer address, so it is not in git: the first run
    starts it from labels.example.json.
    """
    cfg = HERE / "labels.json"
    if not os.access(HERE, os.W_OK):
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "tba-label-studio" / "labels.json"
    if not cfg.exists():
        cfg.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / "labels.example.json", cfg)
    return cfg


CFG = config_path()
DPMM = 8            # 203 dpi ~= 8 dots/mm
HEAD_PX = 96        # D110 printhead width
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
             "/Library/Fonts", "C:/Windows/Fonts", str(HERE / "fonts")]


def font(size, name="DejaVuSans-Bold.ttf"):
    for d in FONT_DIRS:
        p = Path(d) / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def fit(draw, text, max_w, max_h, name="DejaVuSans-Bold.ttf", start=80):
    """Largest font size at which `text` fits in max_w x max_h."""
    for size in range(start, 5, -1):
        f = font(size, name)
        l, t, r, b = draw.textbbox((0, 0), text, font=f)
        if r - l <= max_w and b - t <= max_h:
            return f
    return font(6, name)


def put(draw, box, text, f, fill=0, align="l"):
    """Draw text inside box (x0,y0,x1,y1), vertically centred."""
    x0, y0, x1, y1 = box
    l, t, r, b = draw.textbbox((0, 0), text, font=f)
    w, h = r - l, b - t
    x = x0 if align == "l" else (x0 + (x1 - x0 - w) // 2 if align == "c" else x1 - w)
    draw.text((x - l, y0 + (y1 - y0 - h) // 2 - t), text, font=f, fill=fill)


def qr(data, size):
    import qrcode
    q = qrcode.QRCode(border=0, box_size=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(data)
    q.make(fit=True)
    img = q.make_image().convert("L")
    scale = max(1, size // img.width)            # integer scaling keeps modules crisp
    return img.resize((img.width * scale, img.height * scale), Image.NEAREST)


EAN_L = ["0001101", "0011001", "0010011", "0111101", "0100011",
         "0110001", "0101111", "0111011", "0110111", "0001011"]
EAN_PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
              "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]   # by first EAN-13 digit


def ean_check(body):
    """Check digit for an EAN/UPC number without its last digit."""
    return str(-sum(int(c) * (3, 1)[i % 2] for i, c in enumerate(reversed(body))) % 10)


def ean_normalize(raw):
    """Validated EAN-13 or EAN-8 digits; a 12-digit UPC-A becomes EAN-13 with a leading 0."""
    code = "".join(raw.split()).replace("-", "")
    if not (code.isascii() and code.isdigit()) or len(code) not in (8, 12, 13):
        raise ValueError("EAN must be 13 or 8 digits (or a 12-digit UPC-A).")
    if ean_check(code[:-1]) != code[-1]:
        raise ValueError(f"EAN check digit is wrong: the last digit should be {ean_check(code[:-1])}.")
    return "0" + code if len(code) == 12 else code


def ean_bits(code):
    """Module pattern ('1' = bar) of a valid EAN-13 or EAN-8."""
    L = lambda c: EAN_L[int(c)]
    R = lambda c: L(c).translate(str.maketrans("01", "10"))
    G = lambda c: R(c)[::-1]
    if len(code) == 8:
        left, right = "".join(map(L, code[:4])), code[4:]
    else:
        left = "".join((L if p == "L" else G)(c) for p, c in zip(EAN_PARITY[int(code[0])], code[1:7]))
        right = code[7:]
    return "101" + left + "01010" + "".join(map(R, right)) + "101"


def render(spec, W, H):
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    m = 6                                         # safe margin (die-cut tolerance)
    kind = spec["type"]

    if kind == "brand":                           # inverted bar: white on black
        d.rounded_rectangle((m, m, W - m, H - m), radius=10, fill=0)
        put(d, (m, m + 8, W - m, m + 52), spec["title"],
            fit(d, spec["title"], W - 2 * m - 24, 34), fill=255, align="c")
        put(d, (m, H - m - 30, W - m, H - m - 8), spec["sub"],
            fit(d, spec["sub"], W - 2 * m - 60, 14, "DejaVuSans.ttf"), fill=255, align="c")

    elif kind == "property":
        d.rounded_rectangle((m, m, W - m, H - m), radius=10, outline=0, width=3)
        put(d, (m, m + 8, W - m, m + 30), spec["title"],
            fit(d, spec["title"], W - 80, 15, "DejaVuSans.ttf"), align="c")
        put(d, (m, m + 32, W - m, H - m - 8), spec["sub"],
            fit(d, spec["sub"], W - 2 * m - 24, 34), align="c")

    elif kind == "asset":                         # QR | tag / hostname / role
        code = qr(f'{spec["tag"]} {spec["name"]}', H - 2 * m)
        img.paste(code, (m, (H - code.height) // 2))
        x = m + code.width + 10
        d.rectangle((x, m, W - m, m + 34), fill=0)
        put(d, (x + 6, m, W - m - 6, m + 34), spec["tag"],
            fit(d, spec["tag"], W - m - x - 12, 24), fill=255)
        put(d, (x, m + 38, W - m, m + 64), spec["name"],
            fit(d, spec["name"], W - m - x, 20))
        put(d, (x, m + 66, W - m, H - m), spec["role"],
            fit(d, spec["role"], W - m - x, 13, "DejaVuSans.ttf"))

    elif kind == "cable":                         # same text twice -> readable when wrapped as a flag
        half = W // 2
        for x0 in (m, half + 2):
            x1 = x0 + half - m - 2
            put(d, (x0, m, x1, H - m - 22), spec["text"],
                fit(d, spec["text"], x1 - x0 - 8, 44), align="c")
            put(d, (x0, H - m - 20, x1, H - m), spec.get("note", ""),
                fit(d, spec.get("note", "") or " ", x1 - x0, 13, "DejaVuSans.ttf"), align="c")
        for y in range(m, H - m, 8):              # dashed fold line
            d.line((half, y, half, y + 4), fill=0)
    elif kind == "qr":                            # QR (URL, Wi-Fi, any text) | title / sub
        code = qr(spec["data"], H - 2 * m)
        img.paste(code, (m, (H - code.height) // 2))
        x = m + code.width + 10
        title, sub = spec.get("title", ""), spec.get("sub", "")
        if sub:
            put(d, (x, m, W - m, H - m - 28), title, fit(d, title or " ", W - m - x, 40))
            put(d, (x, H - m - 26, W - m, H - m), sub, fit(d, sub, W - m - x, 18, "DejaVuSans.ttf"))
        elif title:
            put(d, (x, m, W - m, H - m), title, fit(d, title, W - m - x, H - 2 * m))

    elif kind == "product":                       # shop: name + price over an EAN barcode
        name, price, ean = (spec.get(k, "") for k in ("name", "price", "ean"))
        if ean:
            bits = ean_bits(ean)                  # 2 px modules; the white either side is the quiet zone
            row = 28 if name or price else 0
            x, y0, y1 = (W - 2 * len(bits)) // 2, m + row + (4 if row else 0), H - m - 15
            for i, b in enumerate(bits):
                if b == "1":
                    d.rectangle((x + 2 * i, y0, x + 2 * i + 1, y1), fill=0)
            put(d, (m, y1 + 2, W - m, H - m + 2), ean, font(13, "DejaVuSans.ttf"), align="c")
            pw = 0
            if price:
                pf = fit(d, price, 130, row - 4)
                pw = d.textlength(price, font=pf) + 12
                put(d, (m, m, W - m, m + row), price, pf, align="r")
            if name:
                put(d, (m, m, W - m - pw, m + row), name, fit(d, name, W - 2 * m - pw, row - 6))
        elif price:
            put(d, (m, m, W - m, m + 30), name, fit(d, name or " ", W - 2 * m, 22, "DejaVuSans.ttf"), align="c")
            put(d, (m, m + 32, W - m, H - m), price, fit(d, price, W - 2 * m, 46), align="c")
        else:
            put(d, (m, m, W - m, H - m), name, fit(d, name, W - 2 * m, H - 2 * m), align="c")

    elif kind == "text":                          # free text, optional small second line
        sub = spec.get("sub", "")
        if sub:
            put(d, (m, m, W - m, H - m - 26), spec["title"],
                fit(d, spec["title"], W - 2 * m, 50), align="c")
            put(d, (m, H - m - 24, W - m, H - m), sub,
                fit(d, sub, W - 2 * m, 18, "DejaVuSans.ttf"), align="c")
        else:
            put(d, (m, m, W - m, H - m), spec["title"],
                fit(d, spec["title"], W - 2 * m, H - 2 * m), align="c")
    else:
        raise SystemExit(f"unknown label type: {kind}")

    return img.point(lambda p: 0 if p < 128 else 255).convert("1")   # hard 1-bit for thermal


def load():
    cfg = json.loads(CFG.read_text())
    w_mm, h_mm = cfg["label_mm"]
    if h_mm * DPMM > HEAD_PX:
        raise SystemExit(f"label is {h_mm} mm wide; the D110 head prints 12 mm max")
    return cfg["labels"], w_mm * DPMM, h_mm * DPMM


def cmd_render(_):
    labels, W, H = load()
    OUT.mkdir(exist_ok=True)
    imgs = []
    for s in labels:
        im = render(s, W, H)
        im.save(OUT / f'{s["id"]}.png')
        imgs.append(im)
    cols, pad = 2, 14
    rows = -(-len(imgs) // cols)
    sheet = Image.new("L", (cols * (W + pad) + pad, rows * (H + pad) + pad), 200)
    for i, im in enumerate(imgs):
        sheet.paste(im, (pad + (i % cols) * (W + pad), pad + (i // cols) * (H + pad)))
    sheet.resize((sheet.width * 2, sheet.height * 2), Image.NEAREST).save(OUT / "_sheet.png")
    print(f"rendered {len(imgs)} labels ({W}x{H}px) -> {OUT}")


def scan(seconds=12):
    """Nearby NIIMBOT printers as {addr, name, classic}; print with the classic address."""
    bt = lambda *a: subprocess.run(["bluetoothctl", *a], capture_output=True, text=True).stdout
    bt("--timeout", str(seconds), "scan", "on")
    hits = []
    for line in bt("devices").splitlines():
        _, addr, name = (line.split(" ", 2) + ["", ""])[:3]
        if "D110" in name.upper() or "NIIMBOT" in name.upper():
            hits.append({"addr": addr, "name": name, "classic": "Class:" in bt("info", addr)})
    return sorted(hits, key=lambda h: not h["classic"])


def cmd_scan(_):
    hits = scan()
    if not hits:
        raise SystemExit("no D110 found - is it switched on and not connected to the phone app?")
    for h in hits:
        print(f'{h["addr"]}  {h["name"]}  {"classic - use this one" if h["classic"] else "BLE"}')


def print_page(printer, im, density):
    """niimprint's print_image, but giving up when the printer never reports the label done."""
    printer.set_label_density(density)
    printer.set_label_type(1)
    printer.start_print()
    printer.start_page_print()
    printer.set_dimension(im.height, im.width)
    for pkt in printer._encode_image(im):
        printer._send(pkt)
    printer.end_page_print()
    time.sleep(0.3)
    for _ in range(150):                          # about 15 s
        if printer.end_print():
            return
        time.sleep(0.1)
    raise TimeoutError("the label did not finish printing")


def send(images, addr, conn="bluetooth", copies=1, density=3, rotate=90):
    """Print rendered label images; one connection for the whole batch."""
    from niimprint import PrinterClient, BluetoothTransport, SerialTransport
    transport = SerialTransport(port=addr) if conn == "usb" else BluetoothTransport(addr)
    if conn != "usb":
        transport._sock.settimeout(10)            # a silent printer must not hang the caller
    try:
        printer = PrinterClient(transport)
        for im in images:
            im = im.convert("L").rotate(rotate, expand=True)   # landscape design -> 96 px wide strip
            assert im.width <= HEAD_PX, f"{im.width}px wider than the {HEAD_PX}px head"
            for _ in range(copies):
                print_page(printer, im, density)
                time.sleep(0.5)
    except (AttributeError, ValueError, NotImplementedError):   # niimprint on a missing or refused reply
        raise OSError("the printer gave no valid reply")
    finally:
        getattr(transport, "_sock", None) and transport._sock.close()
        getattr(transport, "_serial", None) and transport._serial.close()


def cmd_print(a):
    labels, W, H = load()
    ids = [s["id"] for s in labels] if a.ids == ["all"] else a.ids
    specs = {s["id"]: s for s in labels}
    missing = [i for i in ids if i not in specs]
    if missing:
        raise SystemExit(f"unknown label id(s): {missing}; have: {list(specs)}")
    send([render(specs[i], W, H) for i in ids], a.addr, a.conn, a.copies, a.density, a.rotate)
    print(f"printed {', '.join(ids)} x{a.copies}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("render").set_defaults(fn=cmd_render)
    sub.add_parser("scan").set_defaults(fn=cmd_scan)
    pp = sub.add_parser("print")
    pp.add_argument("ids", nargs="+", help="label ids from labels.json, or 'all'")
    pp.add_argument("-a", "--addr", required=True, help="Bluetooth MAC or serial port")
    pp.add_argument("-c", "--conn", choices=["bluetooth", "usb"], default="bluetooth")
    pp.add_argument("-n", "--copies", type=int, default=1)
    pp.add_argument("-d", "--density", type=int, default=3, choices=[1, 2, 3], help="D110 max is 3")
    pp.add_argument("-r", "--rotate", type=int, default=90, choices=[90, 270], help="flip to 270 if upside down")
    pp.set_defaults(fn=cmd_print)
    a = p.parse_args()
    a.fn(a)

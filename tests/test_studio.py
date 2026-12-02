"""Engine and web server tests. Nothing here touches the real labels.json or the printer.

  .venv/bin/python -m unittest discover tests
"""
import io, json, sys, tempfile, threading, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image

import studio
import tba_labels as tl

PRINTER = {"addr": "AA:BB:CC:DD:EE:FF", "conn": "bluetooth", "density": 3, "rotate": 90}
ASSET = {"type": "asset", "tag": "AST-11000001", "name": "zbook", "role": "LAPTOP"}


class Case(unittest.TestCase):
    def setUp(self):
        """Point the engine at a throwaway labels.json."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Path(tmp.name) / "labels.json"
        patcher = mock.patch.object(studio, "CFG", self.cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        studio.write_cfg({"label_mm": [40, 12], "printer": dict(PRINTER), "labels": [
            {"id": "brand", "type": "brand", "title": "THE BLACK AGENCY", "sub": "INTELLIGENT SYSTEMS"}]})

    def bad(self, fn, *args):
        with self.assertRaises(studio.Bad) as c:
            fn(*args)
        return str(c.exception)


class Ean(unittest.TestCase):
    def test_accepts_ean13_ean8_and_upca(self):
        self.assertEqual(tl.ean_normalize("4006381333931"), "4006381333931")
        self.assertEqual(tl.ean_normalize("4006 3813-33931"), "4006381333931")
        self.assertEqual(tl.ean_normalize("96385074"), "96385074")
        self.assertEqual(tl.ean_normalize("036000291452"), "0036000291452")

    def test_refuses_wrong_check_digit_and_says_which(self):
        with self.assertRaisesRegex(ValueError, "should be 1"):
            tl.ean_normalize("4006381333932")

    def test_refuses_other_lengths_and_non_digits(self):
        for raw in ("", "123", "40063813339", "abcdefgh", "４００６３８１３３３９３１"):
            with self.assertRaises(ValueError, msg=raw):
                tl.ean_normalize(raw)

    def test_module_pattern(self):
        bits13, bits8 = tl.ean_bits("4006381333931"), tl.ean_bits("96385074")
        self.assertEqual((len(bits13), len(bits8)), (95, 67))
        for bits, mid in ((bits13, 45), (bits8, 31)):
            self.assertTrue(bits.startswith("101") and bits.endswith("101"))
            self.assertEqual(bits[mid:mid + 5], "01010")
        # first data digit of 4006381333931 is 0 with odd (L) parity
        self.assertEqual(bits13[3:10], "0001101")

    def test_printed_barcodes_decode(self):
        """Read the rendered labels back with an independent decoder, when one is installed."""
        try:
            import zxingcpp
        except ImportError:
            self.skipTest("zxing-cpp not installed")
        def read(spec):
            im = tl.render(spec, 320, 96).convert("L")
            return {r.text for r in zxingcpp.read_barcodes(im.resize((960, 288), Image.NEAREST))}
        for ean in ("4006381333931", "96385074", "0036000291452"):
            self.assertIn(ean, read({"type": "product", "name": "Thing", "price": "€ 1,00", "ean": ean}))
        self.assertIn("https://example.com", read({"type": "qr", "data": "https://example.com", "title": "X"}))
        self.assertIn("AST-11000001 zbook", read(ASSET))


class Ids(Case):
    def test_device_type_from_name(self):
        for name, kind in {"rpi4": "sbc", "HP ProBook 450": "laptop", "fw-01": "firewall", "Pixel 10 Pro": "mobile",
                           "srv_02": "server", "mystery": None, "nas-switch": None}.items():
            self.assertEqual(studio.infer_kind(name), kind, name)

    def test_next_id_counts_per_device_class(self):
        labels = [{"tag": "AST-11000007"}, {"tag": "AST-23000002"}, {"tag": "TBA-001"}, {"type": "text"}]
        self.assertEqual(studio.next_id("laptop", labels), "AST-11000008")
        self.assertEqual(studio.next_id("sbc", labels), "AST-23000003")
        self.assertEqual(studio.next_id("nas", labels), "AST-24000001")

    def test_suggest(self):
        self.assertEqual(studio.api("/api/suggest", {"name": "zbook-fury"}),
                         {"kind": "laptop", "tag": "AST-11000001", "role": "LAPTOP"})
        self.assertEqual(studio.api("/api/suggest", {"name": "mystery", "kind": "nas"})["tag"], "AST-24000001")
        self.assertEqual(studio.api("/api/suggest", {"name": "mystery"}), {"kind": None})


class Clean(Case):
    def test_normalises_and_names(self):
        spec = studio.clean({"type": "asset", "tag": " ast-11000001 ", "name": "z  book", "role": ""})
        self.assertEqual(spec, {"id": "ast-11000001", "type": "asset", "tag": "AST-11000001", "name": "z book", "role": ""})
        self.assertEqual(studio.clean({"type": "cable", "text": "USB-C"})["id"], "cable-usb-c")
        self.assertEqual(studio.clean({"type": "product", "ean": "96385074"})["id"], "96385074")
        self.assertEqual(studio.clean({"type": "text", "title": "A", "id": "keep"})["id"], "keep")

    def test_refusals(self):
        self.assertIn("type", self.bad(studio.clean, {"type": "nope"}))
        self.assertIn("'tag'", self.bad(studio.clean, {"type": "asset", "name": "x"}))
        self.assertIn("too long", self.bad(studio.clean, {"type": "text", "title": "x" * 61}))
        self.assertIn("name or an EAN", self.bad(studio.clean, {"type": "product", "price": "1"}))
        self.assertIn("should be 1", self.bad(studio.clean, {"type": "product", "ean": "4006381333932"}))
        self.assertIn("too long to scan", self.bad(studio.clean, {"type": "qr", "data": "x" * 150}))


class Rendering(Case):
    def test_every_template_renders_at_label_size(self):
        templates = [t for group in studio.state()["templates"].values() for t in group]
        self.assertGreaterEqual(len(templates), 40)
        for t in templates:
            spec = {**t["spec"], **(ASSET if t["spec"]["type"] == "asset" else {})}
            im = Image.open(io.BytesIO(studio.png(studio.clean(spec), studio.read_cfg())))
            self.assertEqual((im.size, im.mode), ((320, 96), "1"), t["name"])
            self.assertGreater(im.histogram()[0], 50, t["name"])     # something was drawn

    def test_every_type_has_a_form_matching_its_fields(self):
        ui = studio.UI
        self.assertEqual(set(ui["types"]), set(ui["forms"]))
        self.assertEqual(set(ui["types"]), set(studio.FIELDS))
        for kind, form in ui["forms"].items():
            required, optional = studio.FIELDS[kind]
            self.assertEqual({name for name, _ in form} - {"kind"}, set(required + optional), kind)


class Library(Case):
    def test_save_edit_delete(self):
        state = studio.api("/api/save", dict(ASSET))
        self.assertEqual(state["id"], "ast-11000001")
        self.assertEqual([s["id"] for s in state["labels"]], ["brand", "ast-11000001"])
        studio.api("/api/save", {**ASSET, "id": "ast-11000001", "name": "renamed"})
        labels = studio.read_cfg()["labels"]
        self.assertEqual((len(labels), labels[-1]["name"]), (2, "renamed"))
        self.assertEqual(studio.api("/api/suggest", {"name": "zbook"})["tag"], "AST-11000002")
        self.assertEqual([s["id"] for s in studio.api("/api/delete", {"id": "ast-11000001"})["labels"]], ["brand"])

    def test_bad_label_is_not_stored(self):
        self.bad(studio.api, "/api/save", {"type": "product", "ean": "123"})
        self.assertEqual(len(studio.read_cfg()["labels"]), 1)

    def test_file_stays_hand_editable(self):
        studio.api("/api/save", {"type": "text", "title": "Café €"})
        lines = self.cfg.read_text().splitlines()
        self.assertEqual(sum(line.startswith('    {"id"') for line in lines), 2)
        self.assertIn("Café €", self.cfg.read_text())
        self.assertEqual(json.loads(self.cfg.read_text())["printer"], PRINTER)


class Printer(Case):
    def test_set_printer(self):
        self.assertEqual(studio.api("/api/printer", {"addr": "a1:b2:c3:d4:e5:f6", "conn": "bluetooth"})["printer"],
                         {**PRINTER, "addr": "A1:B2:C3:D4:E5:F6"})
        self.assertEqual(studio.api("/api/printer", {"addr": "/dev/ttyACM0", "conn": "usb"})["printer"]["conn"], "usb")
        for body in ({"addr": "nope"}, {"addr": "/dev/ttyACM0"}, {"addr": "A1:B2:C3:D4:E5:F6", "conn": "usb"},
                     {"addr": "A1:B2:C3:D4:E5:F6", "conn": "wifi"}):
            self.bad(studio.api, "/api/printer", body)

    def test_print_saved_and_unsaved(self):
        with mock.patch.object(tl, "send") as send:
            self.assertEqual(studio.api("/api/print", {"ids": ["brand", "missing"], "copies": 3}), {"printed": 3})
            images, addr, conn, copies, density, rotate = send.call_args.args
            self.assertEqual((len(images), images[0].size, addr, conn, copies, density, rotate),
                             (1, (320, 96), PRINTER["addr"], "bluetooth", 3, 3, 90))
            self.assertEqual(studio.api("/api/print", {"spec": dict(ASSET), "copies": 99}), {"printed": 20})
        self.assertEqual(len(studio.read_cfg()["labels"]), 1)       # printing does not save

    def test_print_refusals(self):
        with mock.patch.object(tl, "send", side_effect=OSError("Host is down")) as send:
            self.assertIn("Host is down", self.bad(studio.api, "/api/print", {"ids": ["brand"]}))
            self.assertIn("Nothing to print", self.bad(studio.api, "/api/print", {"ids": ["missing"]}))
            self.bad(studio.api, "/api/print", {"spec": {"type": "text"}})
            cfg = studio.read_cfg()
            del cfg["printer"]
            studio.write_cfg(cfg)
            self.assertIn("No printer set", self.bad(studio.api, "/api/print", {"ids": ["brand"]}))
            self.assertEqual(send.call_count, 1)


class FakePrinter:
    """Stands in for niimprint.PrinterClient; finishes each label after `polls` status checks."""
    polls = 2

    def __init__(self, transport):
        self.pages, self.left = [], 0

    def __getattr__(self, name):                 # set_label_density, start_print, ...
        return lambda *a: None

    def set_dimension(self, h, w):
        self.pages.append((w, h))
        self.left = self.polls

    def _encode_image(self, im):
        return [b"row"] * im.height

    def end_print(self):
        self.left -= 1
        return self.left <= 0


class Send(unittest.TestCase):
    def send(self, printer_cls=FakePrinter, **kw):
        sock = mock.Mock()
        with mock.patch("niimprint.BluetoothTransport", return_value=mock.Mock(_sock=sock, _serial=None)), \
             mock.patch("niimprint.PrinterClient", side_effect=lambda t: self.made.append(printer_cls(t)) or self.made[-1]), \
             mock.patch.object(tl.time, "sleep"):
            self.made = []
            try:
                tl.send([Image.new("1", (320, 96), 1)] * 2, "AA:BB:CC:DD:EE:FF", **kw)
            finally:
                self.sock = sock

    def test_rotates_to_the_head_and_repeats_copies(self):
        self.send(copies=2)
        self.assertEqual(self.made[0].pages, [(96, 320)] * 4)
        self.sock.settimeout.assert_called_once_with(10)
        self.sock.close.assert_called_once()

    def test_gives_up_when_the_label_never_finishes(self):
        class Stalled(FakePrinter):
            polls = 10 ** 9
        with self.assertRaisesRegex(TimeoutError, "did not finish"):
            self.send(Stalled)
        self.sock.close.assert_called_once()

    def test_silent_printer_is_an_oserror(self):
        class Silent(FakePrinter):
            def end_print(self):
                return None.data                 # what niimprint does when no reply arrives
        with self.assertRaisesRegex(OSError, "no valid reply"):
            self.send(Silent)


class Web(Case):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), studio.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, ctype="application/json"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}",
                                     None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": ctype} if body is not None else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.headers["Content-Type"], r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers["Content-Type"], e.read()

    def test_page_state_and_thumbnails(self):
        status, ctype, page = self.call("/")
        self.assertEqual((status, ctype), (200, "text/html; charset=utf-8"))
        self.assertIn(b"TBA LABEL STUDIO", page)
        state = json.loads(self.call("/api/state")[2])
        self.assertEqual(set(state), {"label_mm", "labels", "printer", "kinds", "models", "templates", "ui"})
        self.assertEqual(self.call("/api/label/brand.png")[:2], (200, "image/png"))
        self.assertEqual(self.call("/api/label/missing.png")[0], 404)

    def test_preview_save_and_errors(self):
        status, ctype, data = self.call("/api/preview", ASSET)
        self.assertEqual((status, ctype, data[:4]), (200, "image/png", b"\x89PNG"))
        self.assertEqual(json.loads(self.call("/api/save", ASSET)[2])["id"], "ast-11000001")
        status, _, data = self.call("/api/preview", {"type": "product", "ean": "4006381333932"})
        self.assertEqual((status, "should be 1" in json.loads(data)["error"]), (400, True))
        self.assertEqual(self.call("/api/nope", {})[0], 400)

    def test_only_json_posts_are_accepted(self):
        """A form on another website cannot make the printer print."""
        with mock.patch.object(tl, "send") as send:
            self.assertEqual(self.call("/api/print", {"ids": ["brand"]}, "text/plain")[0], 415)
            self.assertEqual(self.call("/api/print", {"ids": ["brand"]}, "application/x-www-form-urlencoded")[0], 415)
            send.assert_not_called()
            self.assertEqual(self.call("/api/print", {"ids": ["brand"]})[0], 200)
            send.assert_called_once()


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/python3
"""TBA Label Studio: native GNOME app for the NIIMBOT D110.

Same engine as the web studio (studio.py); this file is only the GTK interface.
Runs on the system Python, which is the one that has GTK (python3-gi).
"""
import io, sys, threading, warnings
from pathlib import Path

# In a checkout, borrow the printer driver and QR library from .venv. Appended, so the system
# Pillow still wins: a Pillow wheel with its own FreeType draws no text once GTK is loaded.
sys.path += map(str, Path(__file__).resolve().parent.glob(".venv/lib/python3*/site-packages"))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango
from PIL import Image

import studio
import tba_labels as tl

APP_ID = "io.github.wezzside.TbaLabelStudio"
V, H = Gtk.Orientation.VERTICAL, Gtk.Orientation.HORIZONTAL
warnings.filterwarnings("ignore", category=DeprecationWarning)   # Gtk.EntryCompletion has no successor yet

# Black Agency dark: near-black surfaces, white type, one accent. Keep in step with studio.html.
CSS = """
@define-color accent_bg_color #ffd400;      @define-color accent_fg_color #0a0a0a;
@define-color accent_color #ffd400;
@define-color window_bg_color #0a0a0a;      @define-color window_fg_color #f5f5f5;
@define-color view_bg_color #141414;        @define-color view_fg_color #f5f5f5;
@define-color headerbar_bg_color #0a0a0a;   @define-color headerbar_fg_color #f5f5f5;
@define-color headerbar_backdrop_color #0a0a0a;
@define-color popover_bg_color #1c1c1c;     @define-color dialog_bg_color #141414;
window, .library { background: #0a0a0a; }
headerbar { border-bottom: 1px solid #2a2a2a; box-shadow: none; }
button.suggested-action { background: #ffd400; color: #0a0a0a; }
button.suggested-action:hover { background: #ffe14d; }
.tabs button { font-weight: 600; }
.tabs button:checked { background: #f5f5f5; color: #0a0a0a; }
headerbar .subtitle { font-size: 12px; color: #8a8a8a; }
button, entry, spinbutton, dropdown > button { border-radius: 4px; }
.stage { background: #050505; border-bottom: 1px solid #2a2a2a; padding: 28px 24px 14px; }
.tape { background: #fff; padding: 14px 18px; border-radius: 3px; box-shadow: 0 10px 34px rgba(0,0,0,.7); }
.status { color: #8a8a8a; }
.status.error { color: #ff6b5e; }
.status.success { color: #6fd08c; }
.editor { background: #101010; border-right: 1px solid #2a2a2a; padding: 22px; }
.library { padding: 22px; }
.caps { font-size: 11px; font-weight: 800; letter-spacing: 2px; color: #8a8a8a; }
.field { font-size: 11px; font-weight: 700; letter-spacing: 1px; color: #8a8a8a; }
.print { font-weight: 800; letter-spacing: 2px; padding: 6px 22px; }
.card { background: #161616; border: 1px solid #2a2a2a; border-radius: 4px; padding: 8px; }
.card.selected { border-color: #ffd400; }
.card .thumb { padding: 6px; background: #fff; border-radius: 2px; }
.card .thumb:hover { background: #fff; outline: 2px solid #ffd400; }
.id { font-family: monospace; font-size: 12px; color: #b5b5b5; }
"""


def texture(spec, cfg, scale=1):
    """A label as a GTK texture, enlarged without smoothing so the dots stay sharp."""
    im = Image.open(io.BytesIO(studio.png(spec, cfg)))
    buf = io.BytesIO()
    im.resize((im.width * scale, im.height * scale), Image.NEAREST).save(buf, "PNG")
    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(buf.getvalue()))


def caption(text, css="field"):
    return Gtk.Label(label=text.upper(), xalign=0, css_classes=[css])


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="TBA Label Studio", default_width=1280, default_height=880)
        self.state = studio.state()
        self.ui = self.state["ui"]
        self.type, self.editing, self.fields, self.auto = "asset", None, {}, set()
        self.loading, self.timer, self.busy, self.kind, self.printers = False, 0, False, "", []

        # Spacing set in Pango, not CSS: CSS letter-spacing is left out of the width and clips the title
        self.heading = Gtk.Label(css_classes=["subtitle"])
        title = Gtk.Box(orientation=V, valign=Gtk.Align.CENTER)
        title.append(Gtk.Label(use_markup=True, label='<span weight="800" letter_spacing="3072">TBA LABEL STUDIO</span>'))
        title.append(self.heading)
        header = Adw.HeaderBar(title_widget=title)
        printer = Gtk.Button(label="Printer")
        printer.connect("clicked", self.printer_dialog)
        header.pack_end(printer)

        # Stage: the label at twice its size, as it will print
        self.picture = Gtk.Picture(can_shrink=False)
        self.tape = Gtk.Box(css_classes=["tape"], halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.tape.append(self.picture)
        self.status = Gtk.Label(css_classes=["status"], wrap=True)
        stage = Gtk.CenterBox(orientation=V, css_classes=["stage"], height_request=300)
        stage.set_center_widget(self.tape)
        stage.set_end_widget(self.status)

        # Editor
        self.mode = caption("New label", "caps")
        self.specs = [t["spec"] for group in self.state["templates"].values() for t in group]
        self.templates = Gtk.DropDown.new_from_strings(["Start from a template…"] + [
            f"{g} · {t['name']}" for g, group in self.state["templates"].items() for t in group])
        self.templates.connect("notify::selected", self.on_template)
        self.tabs, self.toggles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                                              column_spacing=6, row_spacing=6, css_classes=["tabs"]), {}
        for key, text in self.ui["types"].items():
            b = Gtk.ToggleButton(label=text, group=next(iter(self.toggles.values()), None))
            b.connect("toggled", self.on_type, key)
            self.toggles[key] = b
            self.tabs.append(b)
            b.get_parent().set_focusable(False)
        self.form = Gtk.Box(orientation=V, spacing=12)
        self.print_btn = Gtk.Button(label="PRINT", css_classes=["suggested-action", "print"])
        self.print_btn.connect("clicked", lambda *_: self.print_current())
        self.copies = Gtk.SpinButton.new_with_range(1, 20, 1)
        self.copies.set_tooltip_text("Copies")
        save = Gtk.Button(label="Save to set")
        save.connect("clicked", lambda *_: self.save())
        new = Gtk.Button(label="New")
        new.connect("clicked", lambda *_: self.new())
        actions = Gtk.Box(spacing=8, margin_top=6)
        for w in (self.print_btn, self.copies, save, new):
            actions.append(w)
        editor = Gtk.Box(orientation=V, spacing=12, css_classes=["editor"], width_request=440)
        for w in (self.mode, self.templates, self.tabs, self.form, actions):
            editor.append(w)

        # Library
        self.all_btn = Gtk.Button(label="Print all")
        self.all_btn.connect("clicked", lambda *_: self.print_all())
        top = Gtk.Box(spacing=8)
        top.append(caption("Saved labels", "caps"))
        top.append(Gtk.Box(hexpand=True))
        top.append(self.all_btn)
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START,
                                column_spacing=12, row_spacing=12, max_children_per_line=6, homogeneous=False)
        library = Gtk.Box(orientation=V, spacing=14, css_classes=["library"], hexpand=True)
        library.append(top)
        library.append(Gtk.ScrolledWindow(child=self.grid, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

        columns = Gtk.Box(vexpand=True)
        columns.append(Gtk.ScrolledWindow(child=editor, hscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=False))
        columns.append(library)
        body = Gtk.Box(orientation=V)
        body.append(stage)
        body.append(columns)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.set_content(view)
        self.refresh_title()
        self.build_form()

    # ---- editor -------------------------------------------------------------------------

    def refresh_title(self):
        pr, (w, h) = self.state["printer"], self.state["label_mm"]
        self.heading.set_label(f"{w} × {h} mm · " + (f"D110 at {pr['addr']}" if pr.get("addr") else "no printer set"))

    def say(self, text, kind=""):
        self.kind = kind
        self.status.set_label(text)
        self.status.set_css_classes(["status", kind] if kind else ["status"])

    def raw(self):
        """The form as a label spec, as the web page would post it."""
        spec = {"type": self.type, **{n: w.get_text() for n, w in self.fields.items() if n != "kind"}}
        return {**spec, "id": self.editing} if self.editing else spec

    def set_text(self, name, text):
        self.loading = True
        self.fields[name].set_text(text)
        self.loading = False

    def build_form(self, values=None):
        values = values or {}
        self.loading = True
        while child := self.form.get_first_child():
            self.form.remove(child)
        self.fields, self.auto = {}, set()
        for name, text in self.ui["forms"][self.type]:
            box = Gtk.Box(orientation=V, spacing=4)
            box.append(caption(text))
            if name == "kind":
                w = Gtk.DropDown.new_from_strings(
                    ["Detect from name"] + [f"{k['label']} ({k['code']})" for k in self.state["kinds"]])
                w.connect("notify::selected", lambda *_, n=name: self.changed(n))
            else:
                w = Gtk.Entry(text=values.get(name, ""), max_length=200 if name == "data" else 60, hexpand=True)
                w.connect("changed", lambda *_, n=name: self.changed(n))
                w.connect("activate", lambda *_: self.print_current())
            if name == "name" and self.type == "asset":       # suggest known device models
                store = Gtk.ListStore(str)
                for m in self.state["models"]:
                    store.append([m])
                w.set_completion(Gtk.EntryCompletion(model=store, text_column=0))
            if name == "tag":
                row, nxt = Gtk.Box(spacing=8), Gtk.Button(label="Next free ID")
                nxt.connect("clicked", lambda *_: self.suggest(True))
                row.append(w)
                row.append(nxt)
                box.append(row)
            else:
                box.append(w)
            self.fields[name] = w
            self.form.append(box)
        self.toggles[self.type].set_active(True)
        self.mode.set_label(f"EDITING {self.editing}" if self.editing else "NEW LABEL")
        self.loading = False
        self.say("")
        self.load_cards()
        self.preview()
        next(iter(self.fields.values())).grab_focus()

    def on_type(self, button, key):
        if button.get_active() and not self.loading:
            self.type, self.editing = key, None
            self.build_form(self.ui["defaults"].get(key))

    def on_template(self, dropdown, _):
        i = dropdown.get_selected()
        if i:
            dropdown.set_selected(0)
            self.type, self.editing = self.specs[i - 1]["type"], None
            self.build_form(self.specs[i - 1])

    def new(self):
        self.editing = None
        self.build_form(self.ui["defaults"].get(self.type))

    def changed(self, name):
        """A field was edited by hand: settle for a moment, then refresh."""
        if self.loading:
            return
        self.auto.discard(name)
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(200, self.settle, name)

    def settle(self, name):
        self.timer = 0
        if self.type == "asset" and name in ("name", "kind") and not self.editing:
            self.suggest(False)
        else:
            self.preview()
        return False

    def suggest(self, force):
        """Fill the asset ID and role from the device name; never overwrite typed text unless asked."""
        f, i = self.fields, self.fields["kind"].get_selected()
        r = studio.api("/api/suggest", {"name": f["name"].get_text(), "kind": self.state["kinds"][i - 1]["key"] if i else ""})
        if r["kind"]:
            for name in ("tag", "role"):
                if (force and name == "tag") or not f[name].get_text() or name in self.auto:
                    self.set_text(name, r[name])
                    self.auto.add(name)
            self.say("")
        self.preview()
        if not r["kind"] and force:
            self.say("Type not recognised from the name: choose a device type.", "error")

    def preview(self):
        try:
            self.picture.set_paintable(texture(studio.clean(self.raw()), studio.read_cfg(), 2))
        except studio.Bad as e:                    # incomplete form: a hint, not an error
            self.tape.set_visible(False)
            return self.say(str(e))
        self.tape.set_visible(True)
        if not self.kind:
            self.say("")

    def save(self):
        try:
            self.state = studio.api("/api/save", self.raw())
        except studio.Bad as e:
            return self.say(str(e), "error")
        self.editing = self.state["id"]
        self.build_form(next(s for s in self.state["labels"] if s["id"] == self.editing))
        self.say(f"Saved as {self.editing}.", "success")

    # ---- library ------------------------------------------------------------------------

    def load_cards(self):
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        cfg, self.card_prints = studio.read_cfg(), []
        for s in self.state["labels"]:
            card = Gtk.Box(orientation=V, spacing=8, css_classes=["card", "selected"] if s["id"] == self.editing else ["card"])
            thumb = Gtk.Button(css_classes=["flat", "thumb"], tooltip_text=f"Edit {s['id']}")
            try:
                thumb.set_child(Gtk.Picture(paintable=texture(s, cfg), can_shrink=False))
            except (studio.Bad, KeyError, SystemExit):         # hand-edited label that no longer renders
                thumb.set_label("Cannot render")
            thumb.connect("clicked", lambda *_, s=s: self.edit(s))
            row = Gtk.Box(spacing=6)
            row.append(Gtk.Label(label=s["id"], xalign=0, hexpand=True, css_classes=["id"],
                                 ellipsize=Pango.EllipsizeMode.END))
            pr = Gtk.Button(label="Print", sensitive=not self.busy)
            pr.connect("clicked", lambda *_, s=s: self.send({"ids": [s["id"]]}))
            rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=f"Delete {s['id']}")
            rm.connect("clicked", lambda *_, s=s: self.delete(s["id"]))
            self.card_prints.append(pr)
            row.append(pr)
            row.append(rm)
            card.append(thumb)
            card.append(row)
            self.grid.append(card)
            card.get_parent().set_focusable(False)
            card.get_parent().set_halign(Gtk.Align.START)

    def edit(self, spec):
        self.type, self.editing = spec["type"], spec["id"]
        self.build_form(spec)

    def confirm(self, heading, action, then, destructive=False):
        d = Adw.AlertDialog(heading=heading)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", action)
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                  else Adw.ResponseAppearance.SUGGESTED)
        d.connect("response", lambda _, r: r == "ok" and then())
        d.present(self)

    def delete(self, label_id):
        self.confirm(f"Delete {label_id}?", "Delete", lambda: self.remove(label_id), destructive=True)

    def remove(self, label_id):
        self.state = studio.api("/api/delete", {"id": label_id})
        if self.editing == label_id:
            self.new()
        else:
            self.load_cards()

    # ---- printing -----------------------------------------------------------------------

    def print_current(self):
        self.send({"spec": self.raw()})

    def print_all(self):
        n = len(self.state["labels"])
        self.confirm(f"Print all {n} saved labels?", "Print", lambda: self.send({"ids": [s["id"] for s in self.state["labels"]]}))

    def set_busy(self, busy):
        self.busy = busy
        for b in (self.print_btn, self.all_btn, *self.card_prints):
            b.set_sensitive(not busy)

    def send(self, body):
        """Print off the main thread: the printer takes seconds per label."""
        if self.busy:
            return
        self.set_busy(True)
        self.say("Printing…")
        body["copies"] = self.copies.get_value_as_int()

        def work():
            try:
                n = studio.api("/api/print", body)["printed"]
                done = f"Sent {n} label{'s' if n > 1 else ''} to the printer.", "success"
            except studio.Bad as e:
                done = str(e), "error"
            except Exception as e:
                done = f"{type(e).__name__}: {e}", "error"
            GLib.idle_add(lambda: (self.set_busy(False), self.say(*done)) and False)
        threading.Thread(target=work, daemon=True).start()

    # ---- printer ------------------------------------------------------------------------

    def printer_dialog(self, *_):
        pr = self.state["printer"]
        conn = Gtk.DropDown.new_from_strings(["Bluetooth", "USB"])
        conn.set_selected(1 if pr.get("conn") == "usb" else 0)
        addr = Gtk.Entry(text=pr.get("addr", ""), placeholder_text="AA:BB:CC:DD:EE:FF or /dev/ttyACM0", hexpand=True)
        scan, found = Gtk.Button(label="Scan"), Gtk.Box(orientation=V, spacing=6)
        note = Gtk.Label(wrap=True, xalign=0, css_classes=["status"],
                         label="Switch the printer on and close the phone app before scanning.")
        save = Gtk.Button(label="Use this printer", css_classes=["suggested-action"], halign=Gtk.Align.END)
        row = Gtk.Box(spacing=8)
        row.append(addr)
        row.append(scan)
        box = Gtk.Box(orientation=V, spacing=10, margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        for w in (caption("Connection"), conn, caption("Address"), row, found, note, save):
            box.append(w)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        dialog = Adw.Dialog(title="Printer", content_width=440, child=view)

        def show(printers):
            scan.set_sensitive(True)
            while child := found.get_first_child():
                found.remove(child)
            note.set_label("" if printers else "No D110 found. Is it switched on, and the phone app closed?")
            for p in printers:
                b = Gtk.Button(label=f"{p['name']}  ·  {p['addr']}" + ("  ·  use this one" if p["classic"] else "  ·  BLE"))
                b.connect("clicked", lambda *_, p=p: (addr.set_text(p["addr"]), conn.set_selected(0)))
                found.append(b)

        def on_scan(*_):
            scan.set_sensitive(False)
            note.set_label("Scanning for about 12 seconds…")
            threading.Thread(target=lambda: GLib.idle_add(show, tl.scan()), daemon=True).start()

        def on_save(*_):
            try:
                self.state = studio.api("/api/printer", {"addr": addr.get_text(), "conn": ("bluetooth", "usb")[conn.get_selected()]})
            except studio.Bad as e:
                return note.set_label(str(e))
            self.refresh_title()
            dialog.close()

        scan.connect("clicked", on_scan)
        save.connect("clicked", on_save)
        addr.connect("activate", on_save)
        dialog.present(self)


class App(Adw.Application):
    def __init__(self, **kw):
        super().__init__(application_id=APP_ID, **kw)

    def do_activate(self):
        win = self.get_active_window()
        if not win:
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            css = Gtk.CssProvider()
            css.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            win = Window(self)
            for name, key, fn in (("print", "<Ctrl>p", win.print_current), ("save", "<Ctrl>s", win.save),
                                  ("new", "<Ctrl>n", win.new)):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda *_, fn=fn: fn())
                self.add_action(action)
                self.set_accels_for_action(f"app.{name}", [key])
        win.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))

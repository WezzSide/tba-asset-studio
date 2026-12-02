"""Desktop app test: drives the real window against a throwaway labels.json and a fake printer.

  /usr/bin/python3 -m unittest discover tests      # needs GTK and a display; skipped otherwise
"""
import sys, tempfile, traceback, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    import app
    from gi.repository import Gdk, Gio, GLib
    SKIP = None if Gdk.Display.get_default() else "no display"
except (ImportError, ValueError) as e:
    SKIP = f"GTK not available: {e}"


def cards(win):
    n, child = 0, win.grid.get_first_child()
    while child:
        n, child = n + 1, child.get_next_sibling()
    return n


@unittest.skipIf(SKIP, SKIP)
class AppFlow(unittest.TestCase):
    def test_create_save_edit_print_delete(self):
        studio, tl = app.studio, app.tl
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(studio, "CFG", Path(tmp.name) / "labels.json"), mock.patch.object(tl, "send") as send:
            studio.write_cfg({"label_mm": [40, 12], "labels": [
                {"id": "brand", "type": "brand", "title": "THE BLACK AGENCY", "sub": "INTELLIGENT SYSTEMS"}]})
            application = app.App(flags=Gio.ApplicationFlags.NON_UNIQUE)   # do not hand over to a running copy
            failure = []

            def steps():
                win = application.get_active_window()
                eq = self.assertEqual
                # starts empty: a hint, no preview, the saved label listed
                eq((win.type, win.tape.get_visible(), win.status.get_label(), cards(win)), ("asset", False, "Fill in 'tag'.", 1))
                eq(win.heading.get_label(), "40 × 12 mm · no printer set")

                # asset: the name proposes type, ID and role; typed text is kept
                win.fields["name"].set_text("zbook-fury")
                yield 400
                eq((win.fields["tag"].get_text(), win.fields["role"].get_text()), ("AST-11000001", "LAPTOP"))
                self.assertTrue(win.tape.get_visible())
                win.fields["role"].set_text("MY LAPTOP")
                win.fields["name"].set_text("rpi4")
                yield 400
                eq((win.fields["tag"].get_text(), win.fields["role"].get_text()), ("AST-23000001", "MY LAPTOP"))
                win.fields["kind"].set_selected(1 + [k["key"] for k in win.state["kinds"]].index("nas"))
                yield 400
                eq(win.fields["tag"].get_text(), "AST-24000001")

                # save, then it is listed, selected and being edited
                win.save()
                eq((win.editing, cards(win), win.status.get_label()), ("ast-24000001", 2, "Saved as ast-24000001."))
                eq(studio.read_cfg()["labels"][-1]["name"], "rpi4")

                # printing without a printer is refused in words
                win.print_current()
                yield 300
                eq((win.status.get_label(), win.busy, win.print_btn.get_sensitive()), ("No printer set: choose one under Printer.", False, True))
                win.state = studio.api("/api/printer", {"addr": "AA:BB:CC:DD:EE:FF", "conn": "bluetooth"})
                win.refresh_title()
                eq(win.heading.get_label(), "40 × 12 mm · D110 at AA:BB:CC:DD:EE:FF")

                # print the label on screen, with copies
                win.copies.set_value(2)
                win.print_current()
                self.assertTrue(win.busy)
                yield 300
                eq((win.status.get_label(), win.busy), ("Sent 2 labels to the printer.", False))
                eq((len(send.call_args.args[0]), send.call_args.args[3]), (1, 2))
                win.copies.set_value(1)
                win.send({"ids": [s["id"] for s in win.state["labels"]]})       # what "Print all" sends
                yield 300
                eq(len(send.call_args.args[0]), 2)

                # templates and every label type fill the form and preview
                for i, spec in enumerate(win.specs):
                    win.templates.set_selected(i + 1)
                    eq((win.type, win.editing, win.templates.get_selected()), (spec["type"], None, 0))
                    if spec["type"] != "asset":
                        self.assertTrue(win.tape.get_visible(), spec)
                for key in win.ui["types"]:
                    win.toggles[key].set_active(True)
                    eq((win.type, set(win.fields)), (key, {name for name, _ in win.ui["forms"][key]}))

                # shop label: a wrong EAN is explained, a right one previews and saves
                win.toggles["product"].set_active(True)
                win.fields["name"].set_text("Thing")
                win.fields["ean"].set_text("4006381333932")
                yield 400
                eq((win.tape.get_visible(), win.status.get_label()), (False, "EAN check digit is wrong: the last digit should be 1."))
                win.fields["ean"].set_text("4006381333931")
                yield 400
                self.assertTrue(win.tape.get_visible())
                win.save()
                eq((win.editing, cards(win)), ("4006381333931", 3))

                # edit a saved label, then delete it while editing
                win.edit(studio.read_cfg()["labels"][0])
                eq((win.type, win.editing, win.fields["title"].get_text()), ("brand", "brand", "THE BLACK AGENCY"))
                win.fields["sub"].set_text("LABEL STUDIO")
                win.save()
                eq(([s["id"] for s in studio.read_cfg()["labels"]].count("brand"), cards(win)), (1, 3))
                win.remove("brand")
                eq((win.editing, cards(win), len(studio.read_cfg()["labels"])), (None, 2, 2))
                win.new()
                eq((win.editing, win.mode.get_label()), (None, "NEW LABEL"))

                # the dialogs open
                win.delete("4006381333931")
                win.print_all()
                win.printer_dialog()
                yield 300

            def drive(gen):
                try:
                    GLib.timeout_add(next(gen), drive, gen)
                except StopIteration:
                    application.quit()
                except Exception:
                    failure.append(traceback.format_exc())
                    application.quit()
                return False

            application.connect("activate", lambda *_: GLib.timeout_add(600, drive, steps()))
            application.run([])
            self.assertFalse(failure, failure and failure[0])

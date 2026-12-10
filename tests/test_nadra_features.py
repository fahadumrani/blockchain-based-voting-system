"""Tests for the NADRA app features added 2026-10-31 (owner's picks):
1. citizen photos are taken LIVE (never from storage),
2. the NADRA Card view,
3. the duplicate-face warning,
4. CNIC/mobile checking - the CNIC is canonical (hyphenated)
   everywhere, and hyphen/no-hyphen are the same citizen.

Run from the project root:
    xvfb-run -a python tests/test_nadra_features.py
Uses temporary databases. Camera and face engine are stubbed.
"""
import inspect
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="nadra_features_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")

from database import init_db, nadra_db  # noqa: E402
from services import face_service  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def db_tests():
    print("== Canonical CNIC / mobile (feature 4 + the hyphen rule) ==")
    init_db.init_all()
    check("hyphenated CNIC stays canonical",
          nadra_db.normalize_cnic("35202-0000023-5") == "35202-0000023-5")
    check("plain 13 digits become hyphenated",
          nadra_db.normalize_cnic("3520200000235") == "35202-0000023-5")
    check("spaces are ignored too",
          nadra_db.normalize_cnic("54401 5555555 5") == "35202-0000023-5")
    check("short/garbage CNIC is rejected",
          nadra_db.normalize_cnic("12345") is None
          and nadra_db.normalize_cnic("54401-55555-5") is None)
    check("mobile: +92 form becomes the 03 form",
          nadra_db.normalize_mobile("+92 319 2606424") == "0300-0000035")
    check("mobile: hyphenated 03 form stays",
          nadra_db.normalize_mobile("0300-0000034") == "0300-0000035")
    check("mobile: junk is rejected",
          nadra_db.normalize_mobile("12345") is None)

    ok, _ = nadra_db.add_citizen("3520200000021", "Test Citizen",
                                 "1990-05-01", "+92 300 1234567", "NA-254")
    check("add with plain-digit CNIC + intl mobile succeeds", ok)
    row = nadra_db.get_citizen("35202-0000002-1")
    check("stored CNIC is hyphenated, mobile is the 03 form",
          row is not None and row["cnic"] == "35202-0000002-1"
          and row["mobile_number"] == "0300-0000012")
    check("lookup by plain digits finds the same citizen",
          nadra_db.get_citizen("3520200000021")["id"] == row["id"])
    ok, msg = nadra_db.add_citizen("35202-0000002-1", "Duplicate Person",
                                   "1991-01-01", "0300-0000012", "NA-254")
    check("the same CNIC in the OTHER format is a duplicate - blocked",
          not ok and "already exists" in msg)
    ok, msg = nadra_db.add_citizen("123", "Bad CNIC", "1990-01-01",
                                   "0300-0000012", "NA-254")
    check("invalid CNIC cannot be saved", not ok and "CNIC" in msg)
    ok, msg = nadra_db.add_citizen("35202-0000003-9", "Bad Mobile",
                                   "1990-01-01", "12345", "NA-254")
    check("invalid mobile cannot be saved", not ok and "Mobile" in msg)
    check("the CNIC hash is identical with and without hyphens",
          nadra_db.hash_cnic("3520200000021")
          == nadra_db.hash_cnic("35202-0000002-1"))
    found = nadra_db.get_all_citizens("3520212345")
    check("search by plain CNIC digits finds the record",
          len(found) == 1 and found[0]["cnic"] == "35202-0000002-1")

    proj_root = os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(proj_root, "templates", "login.html"),
              encoding="utf-8") as fh:
        html = fh.read()
    check("website CNIC field auto-hyphens while typing",
          "cnicField.addEventListener('input'" in html
          and "d.slice(5, 12)" in html)


def _all_widgets(root):
    out, stack = [], [root]
    while stack:
        w = stack.pop()
        out.append(w)
        stack.extend(w.winfo_children())
    return out


def _label_texts(root):
    return " | ".join(str(w.cget("text")) for w in _all_widgets(root)
                      if w.winfo_class() == "Label")


def _set_form(app, cnic, name, dob, mobile, halqa):
    values = (cnic, name, dob, mobile, halqa)
    for entry, value in zip(app.entries.values(), values):
        entry.delete(0, "end")
        entry.insert(0, value)


def gui_tests():
    print("== NADRA app features (needs a display) ==")
    import tkinter as tk

    import nadra_desktop as nd

    try:
        probe = tk.Tk()
        probe.destroy()
    except tk.TclError:
        print("  [SKIP] no display - GUI checks skipped")
        return

    app = nd.NadraApp()

    # Feature 4 at the form: bad CNIC is refused, nothing is saved.
    before = len(nadra_db.get_all_citizens())
    _set_form(app, "999", "Form Bad", "1990-01-01", "0300-0000012",
              "NA-254")
    app.add_record()
    check("form refuses an invalid CNIC and saves nothing",
          len(nadra_db.get_all_citizens()) == before
          and "CNIC" in app.msg.cget("text"))

    # Feature 4 + hyphen rule at the form: plain digits save hyphenated.
    _set_form(app, "3520200000411", "Form Citizen", "1985-03-03",
              "0300-0000036", "NA-254")
    app.add_record()
    app.refresh()
    shown = [app.tree.item(i)["values"][1]
             for i in app.tree.get_children()]
    check("form saves plain-digit CNIC in hyphenated form",
          "35202-0000041-1" in shown)

    # Feature 1: the citizen photo comes from the live capture only.
    src = inspect.getsource(nd.NadraApp.choose_photo)
    check("citizen photo flow never opens a file picker",
          "askopenfilename" not in src
          and "_capture_face_photo" in src)
    orig_capture = nd._capture_face_photo
    nd._capture_face_photo = lambda parent: b"live-jpeg-bytes"
    try:
        _set_form(app, "3520200000422", "Photo Citizen", "1992-07-07",
                  "0300-0000036", "PB-13")
        app.choose_photo()
        check("live capture stages the photo for the new record",
              app.pending_photo is not None
              and "live" in app.photo_status.cget("text"))
        app.add_record()
    finally:
        nd._capture_face_photo = orig_capture
    saved = nadra_db.get_citizen("35202-0000042-2")
    check("saving attaches the live photo to the record",
          saved is not None and bool(saved["photo_path"]))

    # Feature 3: a face that matches another citizen warns first.
    orig_verify = face_service.verify_against_nadra_photo
    orig_ask = nd.messagebox.askyesno
    nd._capture_face_photo = lambda parent: b"another-live-photo"
    face_service.verify_against_nadra_photo = (
        lambda path, data: (True, "match:distance=0.1000"))
    try:
        nd.messagebox.askyesno = lambda *a, **k: False
        app.loaded_id = None
        app.choose_photo()
        check("duplicate face + officer says NO -> photo not staged",
              app.pending_photo is None)
        nd.messagebox.askyesno = lambda *a, **k: True
        app.choose_photo()
        check("duplicate face + officer says YES -> photo staged",
              app.pending_photo is not None)
        app._discard_pending_photo()
    finally:
        face_service.verify_against_nadra_photo = orig_verify
        nd.messagebox.askyesno = orig_ask
        nd._capture_face_photo = orig_capture

    # Feature 2: the card shows the citizen, CNIC and the 18+ badge.
    app.refresh()
    target = None
    for item in app.tree.get_children():
        if app.tree.item(item)["values"][1] == "35202-0000041-1":
            target = item
    app.tree.selection_set(target)
    app.show_card()
    cards = [w for w in app.winfo_children()
             if w.winfo_class() == "Toplevel"]
    check("the NADRA Card window opens", len(cards) == 1)
    texts = _label_texts(cards[0])
    check("card shows name, hyphenated CNIC and the 18+ YES badge",
          "Form Citizen" in texts and "35202-0000041-1" in texts
          and "Eligible to Vote (18+): YES" in texts)
    cards[0].destroy()

    # Photo preview in the form: live capture and loaded records.
    sentinel = tk.PhotoImage(width=4, height=4)
    orig_from_bytes = nd._photo_image_from_bytes
    orig_from_path = nd._photo_image
    orig_capture = nd._capture_face_photo
    nd._photo_image_from_bytes = lambda data, **kw: sentinel
    nd._capture_face_photo = lambda parent: b"preview-bytes"
    try:
        app.clear_form()
        app.choose_photo()
        check("live capture shows the photo in the form preview",
              str(app.photo_preview.cget("image")) == str(sentinel))
        app._discard_pending_photo()
    finally:
        nd._photo_image_from_bytes = orig_from_bytes
        nd._capture_face_photo = orig_capture
    nd._photo_image = lambda path, **kw: sentinel
    try:
        for item in app.tree.get_children():
            if app.tree.item(item)["values"][1] == "35202-0000042-2":
                app.tree.selection_set(item)
        app.load_selected()
        check("loading a record shows its photo in the preview",
              str(app.photo_preview.cget("image")) == str(sentinel))
        for item in app.tree.get_children():
            if app.tree.item(item)["values"][1] == "35202-0000041-1":
                app.tree.selection_set(item)
        app.load_selected()
        check("a record without a photo shows the placeholder",
              str(app.photo_preview.cget("image")) == ""
              and "No\nPhoto" in str(app.photo_preview.cget("text")))
        app.refresh()
        row_images = {}
        for item in app.tree.get_children():
            img = app.tree.item(item, "image")
            if isinstance(img, tuple):  # ttk returns image names as a tuple
                img = img[0] if img else ""
            row_images[app.tree.item(item)["values"][1]] = str(img)
        check("the records list shows the photo directly in the row",
              row_images.get("35202-0000042-2") == str(sentinel))
        check("a photoless record's row stays blank in the list",
              row_images.get("35202-0000041-1") == "")
    finally:
        nd._photo_image = orig_from_path

    # Auto-hyphen typing: digits go in, hyphens appear by themselves.
    cnic_entry = app.entries["CNIC (35202-0000005-1):"]
    check("the CNIC field is bound to auto-hyphen on key release",
          "<KeyRelease>" in cnic_entry.bind())
    cnic_entry.delete(0, "end")
    cnic_entry.insert(0, "3520200000433")
    nd.NadraApp._autohyphen_entry(cnic_entry)
    check("typing plain digits auto-hyphens the CNIC field",
          cnic_entry.get() == "35202-0000043-3")
    cnic_entry.delete(0, "end")
    cnic_entry.insert(0, "611013")
    nd.NadraApp._autohyphen_entry(cnic_entry)
    check("partial typing puts the first hyphen in place by itself",
          cnic_entry.get() == "61101-3")
    app.destroy()


def run_tests():
    db_tests()
    gui_tests()
    print(f"\nAll {len(PASSED)} NADRA feature checks passed.")


if __name__ == "__main__":
    try:
        run_tests()
    finally:
        shutil.rmtree(_tmp, ignore_errors=True)

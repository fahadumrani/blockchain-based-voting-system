"""Tests for the NADRA desktop app's officer face login.

Run from the project root:
    xvfb-run -a python tests/test_nadra_face_login.py
Uses temporary databases. The face engine and the webcam step are
stubbed - the real DeepFace engine is verified separately and no
camera exists on this machine. There is NO password login anymore
(owner's decision): the window is face-only, with one-time officer
enrollment on a fresh database.
"""
import os
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="nadra_face_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")
_OLD_DB = os.path.join(_tmp, "old_nadra.db")
_EMPTY_DB = os.path.join(_tmp, "empty_nadra.db")

from database import init_db, nadra_db  # noqa: E402
from services import face_service  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def _dummy_image(name):
    src = os.path.join(_tmp, name)
    with open(src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")  # content irrelevant: stubbed
    return src


def _officer_cols():
    return [r[1] for r in nadra_db.get_connection().execute(
        "PRAGMA table_info(nadra_officer)")]


def db_tests():
    print("== Officer table (migration, upsert, photo) ==")
    # A database from before the officer table existed:
    conn = sqlite3.connect(_OLD_DB)
    conn.executescript(nadra_db.SCHEMA)  # citizens only
    conn.commit()
    conn.close()
    main_db = config.NADRA_DB_PATH
    config.NADRA_DB_PATH = _OLD_DB
    try:
        nadra_db.ensure_officer_table()
        check("officer table migrates into a pre-existing database",
              _officer_cols() == ["id", "name", "photo_path"])
        check("migration adds no officer record",
              nadra_db.get_officer() is None)
        nadra_db.ensure_officer_table()
        rows = nadra_db.get_connection().execute(
            "SELECT COUNT(*) FROM nadra_officer").fetchone()[0]
        check("ensure_officer_table is idempotent (still no rows)",
              rows == 0)
    finally:
        config.NADRA_DB_PATH = main_db

    init_db.init_all()
    check("officer table exists after init",
          _officer_cols() == ["id", "name", "photo_path"])
    check("abspath None with no officer record",
          nadra_db.officer_photo_abspath() is None)

    nadra_db.set_officer("Test Officer", "")
    officer = nadra_db.get_officer()
    check("set_officer stores the row",
          officer is not None and officer["name"] == "Test Officer")
    check("abspath None when photo_path is empty",
          nadra_db.officer_photo_abspath() is None)

    nadra_db.set_officer("Test Officer", "ghost.jpg")
    check("abspath None when the photo file is missing",
          nadra_db.officer_photo_abspath() is None)

    ok, _msg = nadra_db.attach_officer_photo(_dummy_image("src_a.jpg"))
    officer = nadra_db.get_officer()
    check("attach_officer_photo succeeds", ok)
    check("photo stored under the fixed name officer.jpg",
          officer["photo_path"] == "officer.jpg")
    check("attach preserves the recorded name",
          officer["name"] == "Test Officer")
    path = nadra_db.officer_photo_abspath()
    check("abspath resolves to an existing file",
          path is not None and os.path.isfile(path)
          and path.endswith("officer.jpg"))

    ok, _msg = nadra_db.attach_officer_photo(_dummy_image("src_b.png"))
    officer = nadra_db.get_officer()
    rows = nadra_db.get_connection().execute(
        "SELECT COUNT(*) FROM nadra_officer").fetchone()[0]
    check("re-attach replaces photo (officer.png), still one row",
          ok and officer["photo_path"] == "officer.png" and rows == 1)
    check("stale officer.jpg removed on replace",
          not os.path.exists(os.path.join(config.NADRA_PHOTOS_DIR,
                                          "officer.jpg")))
    ok, _msg = nadra_db.attach_officer_photo(
        os.path.join(_tmp, "does_not_exist.jpg"))
    check("attach of a missing file is refused", not ok)


def _all_widgets(root):
    found = [root]
    for child in root.winfo_children():
        found.extend(_all_widgets(child))
    return found


class _MsgBox:
    """Records messagebox calls instead of showing dialogs."""

    def __init__(self, module):
        self.module = module
        self.calls = []
        self._orig = {}

    def __enter__(self):
        for kind in ("showinfo", "showerror", "showwarning"):
            self._orig[kind] = getattr(self.module, kind)
            setattr(self.module, kind, self._make(kind))
        return self

    def _make(self, kind):
        def record(title, message, **_kw):
            self.calls.append((kind, title, message))
        return record

    def __exit__(self, *exc):
        for kind, fn in self._orig.items():
            setattr(self.module, kind, fn)
        return False

    def texts(self):
        return " | ".join(f"{t} {m}" for _k, t, m in self.calls)


def gui_tests():
    print("== NADRA login window: face option (needs a display) ==")
    import tkinter as tk

    import nadra_desktop as nd

    try:
        probe = tk.Tk()
        probe.destroy()
    except tk.TclError:
        print("  [SKIP] no display - GUI checks skipped")
        return

    login = nd.NadraLogin()
    buttons = [w.cget("text") for w in _all_widgets(login)
               if w.winfo_class() == "Button"]
    check("login window has a 'Log In with Face Recognition' button",
          "Log In with Face Recognition" in buttons)
    entries = [w for w in _all_widgets(login)
               if w.winfo_class() == "Entry"]
    check("login window has NO username/password fields (face-only)",
          not entries and "Login" not in buttons)
    check("NadraLogin has no password login method anymore",
          not hasattr(nd.NadraLogin, "_login"))
    login.destroy()

    # No officer photo anywhere: the window switches to first-run
    # SETUP mode (enrollment) - there is no password to fall back on.
    main_db = config.NADRA_DB_PATH
    config.NADRA_DB_PATH = _EMPTY_DB
    try:
        login = nd.NadraLogin()
        buttons = [w.cget("text") for w in _all_widgets(login)
                   if w.winfo_class() == "Button"]
        check("empty database puts the login window in setup mode",
              login._setup_mode is True
              and "Record Officer Photograph (Setup)" in buttons)
        captured = []
        orig_capture = nd._capture_face_photo
        nd._capture_face_photo = lambda parent: captured.append(1) or b"x"
        try:
            with _MsgBox(nd.messagebox) as box:
                login._face_login()
        finally:
            nd._capture_face_photo = orig_capture
        check("face login with no officer photo explains the setup",
              "No Officer Photograph" in box.texts())
        check("that path never asks for a live photo", not captured)
        check("that path keeps the login window open",
              bool(login.winfo_exists()))
        login.destroy()
    finally:
        config.NADRA_DB_PATH = main_db

    # Stubbed engine: a match opens the app, a no-match does not.
    opened = []

    class FakeApp:
        def __init__(self):
            opened.append(True)

        def mainloop(self):
            pass

    orig_app = nd.NadraApp
    orig_verify = face_service.verify_against_nadra_photo
    orig_capture = nd._capture_face_photo
    nd.NadraApp = FakeApp
    nd._capture_face_photo = lambda parent: b"live-bytes"
    try:
        seen = {}

        def verify(path, data):
            seen["path"] = path
            seen["data"] = data
            return True, "match:distance=0.1000"

        face_service.verify_against_nadra_photo = verify
        login = nd.NadraLogin()
        destroyed = []
        real_destroy = login.destroy
        login.destroy = lambda: (destroyed.append(True), real_destroy())
        login._face_login()
        check("face match takes the normal success path into the app",
              opened == [True] and destroyed == [True])
        check("engine got the officer photo path and the live bytes",
              seen.get("data") == b"live-bytes"
              and seen.get("path") == nadra_db.officer_photo_abspath())
        login = None

        face_service.verify_against_nadra_photo = (
            lambda path, data: (False, "no_match:distance=0.9900"))
        login = nd.NadraLogin()
        with _MsgBox(nd.messagebox) as box:
            login._face_login()
        check("face no-match is refused, naming the real reason",
              "does not match" in box.texts())
        check("no-match does not open the app and keeps login open",
              opened == [True] and bool(login.winfo_exists()))
        login.destroy()

        face_service.verify_against_nadra_photo = (
            lambda path, data: (False, "too_dark:brightness=12"))
        login = nd.NadraLogin()
        with _MsgBox(nd.messagebox) as box:
            login._face_login()
        check("too-dark live photo is explained as roshni kam hai",
              "Insufficient Lighting" in box.texts())
        check("too-dark does not open the app and keeps login open",
              opened == [True] and bool(login.winfo_exists()))
        login.destroy()
    finally:
        face_service.verify_against_nadra_photo = orig_verify
        nd._capture_face_photo = orig_capture
        nd.NadraApp = orig_app

    # First-run enrollment end-to-end: capture -> photo stored ->
    # automatic verify against it -> the app opens.
    config.NADRA_DB_PATH = _EMPTY_DB
    nd.NadraApp = FakeApp
    nd._capture_face_photo = lambda parent: b"live-bytes"
    opened.clear()
    try:
        face_service.verify_against_nadra_photo = (
            lambda path, data: (True, "match:distance=0.1000"))
        login = nd.NadraLogin()
        # Enrolment also prompts for a recovery code through
        # simpledialog.askstring (audit-4 fix 3) - a real modal
        # prompt would block this suite forever, so stub it the
        # same way the audit-4 suite does.
        class _FakeDialog:
            @staticmethod
            def askstring(*_a, **_kw):
                return "12345678"

        orig_dialog = nd.simpledialog
        nd.simpledialog = _FakeDialog
        try:
            with _MsgBox(nd.messagebox):
                login._face_button()
        finally:
            nd.simpledialog = orig_dialog
        check("enrollment stores the officer photo",
              nadra_db.officer_photo_abspath() is not None)
        check("enrollment verifies the face and opens the app",
              opened == [True])
    finally:
        face_service.verify_against_nadra_photo = orig_verify
        nd._capture_face_photo = orig_capture
        nd.NadraApp = orig_app
        config.NADRA_DB_PATH = main_db

    # --- Live capture window: never storage, always the camera ---
    import inspect
    src = inspect.getsource(nd._capture_face_photo)
    check("login capture never offers a storage/file picker",
          "askopenfilename(" not in src and ".imshow(" not in src
          and not hasattr(nd, "_capture_from_webcam"))

    # Camera unusable -> plain message + None (never a crash, never a
    # file picker). Works with a genuinely missing cv2 as well.
    login = nd.NadraLogin()
    try:
        import cv2 as _real_cv2
    except ImportError:
        _real_cv2 = None
    if _real_cv2 is not None:
        class _DeadCap:
            def isOpened(self):
                return False

            def release(self):
                pass
        _orig_vc = _real_cv2.VideoCapture
        _real_cv2.VideoCapture = lambda *_a, **_k: _DeadCap()
    try:
        with _MsgBox(nd.messagebox) as box:
            got = nd._capture_face_photo(login)
    finally:
        if _real_cv2 is not None:
            _real_cv2.VideoCapture = _orig_vc
    check("unusable camera returns None with a plain message",
          got is None and "Camera" in box.texts())
    login.destroy()

    # Fake camera end-to-end: the app's own window opens, the live
    # frame is captured by the button, bytes come back, camera freed.
    try:
        import numpy as _np
        _have_cam_stack = True
    except ImportError:
        _have_cam_stack = False
    if not _have_cam_stack:
        print("  [SKIP] fake-camera check (needs numpy)")
    else:
        import types as _types
        fake = _types.ModuleType("cv2")
        released = []

        class _FakeCap:
            def isOpened(self):
                return True

            def read(self):
                return True, _np.zeros((240, 320, 3), dtype=_np.uint8)

            def release(self):
                released.append(True)

        fake.VideoCapture = lambda *_a, **_k: _FakeCap()
        fake.flip = lambda f, _c: f
        fake.resize = lambda f, _size: f

        def _fake_encode(ext, _f):
            payload = (b"\xff\xd8FAKEJPEG" if ext == ".jpg"
                       else b"P6\n2 2\n255\n" + b"\x00" * 12)
            return True, _np.frombuffer(payload, dtype=_np.uint8)

        fake.imencode = _fake_encode
        _saved_cv2 = sys.modules.get("cv2")
        sys.modules["cv2"] = fake
        login = nd.NadraLogin()

        def _press():
            for w in login.winfo_children():
                if w.winfo_class() == "Toplevel":
                    for b in w.winfo_children():
                        for c in b.winfo_children():
                            if (c.winfo_class() == "Button"
                                    and c.cget("text")
                                    in ("Capture Photo", "Photo lein")):
                                c.invoke()
                                return
                    for c in w.winfo_children():
                        if (c.winfo_class() == "Button"
                                and c.cget("text")
                                in ("Capture Photo", "Photo lein")):
                            c.invoke()
                            return

        login.after(600, _press)
        try:
            data = nd._capture_face_photo(login)
        finally:
            if _saved_cv2 is None:
                sys.modules.pop("cv2", None)
            else:
                sys.modules["cv2"] = _saved_cv2
        check("live window captures the camera frame as JPEG bytes",
              data == b"\xff\xd8FAKEJPEG")
        check("camera is released after the capture", released == [True])
        login.destroy()

    # The officer photo control inside the main window.
    app = nd.NadraApp()
    check("main window shows the officer photo as recorded (hai)",
          app.officer_status.cget("text") == "Photo: Available")
    orig_dialog = nd.filedialog.askopenfilename
    nd.filedialog.askopenfilename = (
        lambda **_kw: _dummy_image("officer_new.jpg"))
    try:
        app.choose_officer_photo()
    finally:
        nd.filedialog.askopenfilename = orig_dialog
    check("choosing an officer photo records it (officer.jpg, hai)",
          app.officer_status.cget("text") == "Photo: Available"
          and nadra_db.get_officer()["photo_path"] == "officer.jpg")
    app.destroy()


def run_tests():
    db_tests()
    gui_tests()
    print(f"\nAll {len(PASSED)} NADRA face-login checks passed.")


if __name__ == "__main__":
    try:
        run_tests()
    finally:
        shutil.rmtree(_tmp, ignore_errors=True)

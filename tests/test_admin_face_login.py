"""Tests for the Admin app's face-only login.

The administrator asked for Admin access by face, exactly like the
NADRA application (2026-10-31): the password login (admin/admin123)
is removed; the live face is matched against the NADRA officer
photograph, with the same precise failure reasons as the NADRA
login. Enrollment is NOT part of this app (audit fix H8): it happens
in the NADRA application only, and the Admin app can never create
or overwrite the officer photograph.

Run from the project root:
    xvfb-run -a python tests/test_admin_face_login.py
Uses temporary databases. The face engine and the webcam step are
stubbed - the real DeepFace engine is verified separately and no
camera exists on this machine.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="admin_face_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")

import admin_desktop as ad  # noqa: E402
from database import nadra_db  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


class Box:
    """Records messagebox calls instead of showing dialogs."""

    def __init__(self):
        self.calls = []

    def _rec(self, kind):
        def f(title, message=""):
            self.calls.append((kind, title, message))
        return f

    def install(self):
        ad.msg.showinfo = self._rec("info")
        ad.msg.showerror = self._rec("error")
        ad.msg.showwarning = self._rec("warning")
        ad.msg.askyesno = lambda t, m: True

    def texts(self):
        return " | ".join(f"{t} {m}" for _, t, m in self.calls)


class DummyApp:
    built = 0

    def __init__(self):
        DummyApp.built += 1

    def mainloop(self):
        pass


def button_texts(win):
    found = []

    def walk(w):
        for child in w.winfo_children():
            if child.winfo_class() == "Button":
                found.append(child.cget("text"))
            walk(child)
    walk(win)
    return found


def main():
    print("Admin face-login checks:")
    nadra_db.init_db()
    box = Box()
    box.install()
    ad.AdminApp = DummyApp
    verify_result = {"value": (True, "match:distance=0.10")}
    verify_calls = {"n": 0}

    def fake_verify(path, data):
        verify_calls["n"] += 1
        return verify_result["value"]
    ad.face_service.verify_against_nadra_photo = fake_verify
    ad._capture_face_photo = lambda parent: b"\xff\xd8\xff\xd9"

    # --- fresh database: no officer enrolled yet (H8) ---
    check("no officer photo exists yet",
          nadra_db.officer_photo_abspath() is None)
    check("the officer table is empty", nadra_db.get_officer() is None)
    login = ad.AdminLogin()
    login.withdraw()
    check("login window notes the missing enrollment",
          login._setup_mode is True)
    check("no enrollment button is offered in the Admin app",
          "Record Officer Photograph (Setup)" not in button_texts(login))
    check("there is no username/password field any more",
          not hasattr(login, "user") and not hasattr(login, "pwd"))
    login._face_button()
    check("the button explains enrollment happens in the NADRA app",
          "NADRA" in box.texts())
    check("the Admin app did NOT enroll or open",
          nadra_db.officer_photo_abspath() is None
          and DummyApp.built == 0)
    login.destroy()
    box.calls.clear()

    # --- enrollment happens on the NADRA side (what the NADRA app
    # does): the officer row + photo appear without the Admin app ---
    _src = os.path.join(_tmp, "officer_src.jpg")
    with open(_src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    _ok_enroll, _msg_enroll = nadra_db.attach_officer_photo(_src)
    check("NADRA-side enrollment saved the officer photograph",
          _ok_enroll and nadra_db.officer_photo_abspath() is not None)

    # --- normal mode: match opens, stranger refused ---
    box.calls.clear()
    login2 = ad.AdminLogin()
    login2.withdraw()
    check("with a photo on record, setup mode is off",
          login2._setup_mode is False)
    check("face login button is offered",
          "Log In with Face Recognition" in button_texts(login2))
    built_before = DummyApp.built
    login2._face_button()
    check("a matching face opens the Admin app",
          DummyApp.built == built_before + 1)

    login3 = ad.AdminLogin()
    login3.withdraw()
    box.calls.clear()
    verify_result["value"] = (False, "no_match:distance=0.71")
    login3._face_button()
    check("a different face is refused, naming the reason",
          "does not match" in box.texts()
          and DummyApp.built == built_before + 1)
    check("the refused attempt keeps the login window open",
          bool(login3.winfo_exists()))

    box.calls.clear()
    verify_result["value"] = (False, "too_dark:brightness=8")
    login3._face_button()
    check("a dark frame is refused as insufficient lighting",
          "Insufficient Lighting" in box.texts())

    # --- cancelled capture is silent ---
    box.calls.clear()
    calls_before = verify_calls["n"]
    ad._capture_face_photo = lambda parent: None
    login3._face_button()
    check("cancelling the camera asks for no verification "
          "and shows no error",
          verify_calls["n"] == calls_before and not box.calls)
    login3.destroy()

    print(f"\nAll {len(PASSED)} admin face-login checks passed.")


if __name__ == "__main__":
    main()

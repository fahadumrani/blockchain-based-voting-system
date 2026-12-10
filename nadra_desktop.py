"""NADRA Chief Executive Desktop Application (Tkinter).

Manages ONLY the NADRA citizen database (data/nadra.db):
add, view, search, edit and delete citizen records.

This app deliberately contains NO election management and NO access to
voting data or results. Login is face-only: the
officer's face, matched against the photo stored in the NADRA
database - there is no password at all.
"""
# --- Automatic library installation -------------------------------------
# If a required library is missing, it is installed with pip and the
# application restarts itself once, so this file can be run directly
# on a fresh computer. Python itself must be installed beforehand.
def _ensure_libraries(required):
    import importlib.util
    import os
    import subprocess
    import sys

    missing = [pkg for module, pkg in required
               if importlib.util.find_spec(module) is None]
    if not missing:
        return
    if os.environ.get("_VOTING_LIBS_OK") == "1":
        print("The following required libraries are still missing: "
              + ", ".join(missing))
        print("Please install them manually:")
        print("    python -m pip install " + " ".join(missing))
        raise SystemExit(1)
    print("Installing the required libraries: " + ", ".join(missing))
    print("This one-time download may take several minutes...")
    try:
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", *missing])
    except Exception:
        print("The automatic installation failed. Please check the")
        print("internet connection and install manually:")
        print("    python -m pip install " + " ".join(missing))
        raise SystemExit(1)
    os.environ["_VOTING_LIBS_OK"] = "1"
    raise SystemExit(subprocess.call([sys.executable] + sys.argv))


if __name__ == "__main__":
    _ensure_libraries([
        ("cv2", "opencv-python"),
        ("PIL", "Pillow"),
        ("deepface", "deepface"),
        ("numpy", "numpy")
    ])
import base64
import sys
import os
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from database import nadra_db, init_db
from services import face_service
from services import security_log as _sl

# Warm earthy palette - visually distinct from the voter website (teal)
# and from the Admin app (navy).
APP_BG = "#f5f1e8"
HEADER_BG = "#7b3f00"
BTN_BG = "#7b3f00"
BTN_OK = "#2e7d32"


def _capture_face_photo(parent):
    """Take ONE live photo for face login and return its JPEG bytes.

    A NEW window of this app opens with the live camera picture; the
    photo is captured from that live feed and compared by the caller.
    A photo is NEVER picked from storage at login time (the owner's
    rule, 2026-10-31) - a stored photo could be anyone's old picture,
    which would defeat the whole point of face login.

    The preview is drawn inside a Tk window instead of cv2.imshow,
    because imshow does not exist in headless OpenCV builds - which
    is exactly why the old webcam window silently failed on the
    owner's machine and dropped to a file picker. Frames are read
    with cv2.VideoCapture and shown as Tk PhotoImages (PNG-encoded
    by OpenCV itself), so the ONLY library this window needs is
    OpenCV - which the owner's machine provably has, because
    DeepFace runs on it. (An earlier version also asked for Pillow's
    ImageTk here; that import failed on the owner's machine, so the
    Pillow requirement was removed from this path entirely.)

    Returns None when the user cancels or the camera cannot be used;
    the caller then simply stays on the login window.
    """
    try:
        import cv2
    except ImportError as exc:
        messagebox.showerror(
            "Camera Not Available",
            "OpenCV is required for live photo capture. Please run: "
            f"pip install opencv-python.\nError: {exc}")
        return None
    cap = None
    if os.name == "nt" and hasattr(cv2, "CAP_DSHOW"):
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)  # opens faster on Windows
        if not cap.isOpened():
            cap.release()
            cap = None
    if cap is None:
        cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        cap.release()
        messagebox.showerror(
            "Camera Could Not Be Opened",
            "The camera could not be opened. It may be switched off, "
            "or another application may be using it. Please release "
            "the camera and try again.")
        return None

    state = {"frame": None, "data": None, "closed": False}
    win = tk.Toplevel(parent)
    win.title("Live Photo - Face Login")
    win.resizable(False, False)
    win.configure(bg=APP_BG)
    try:
        win.transient(parent)
        win.grab_set()
    except tk.TclError:
        pass
    tk.Label(win, text="Please look directly at the camera. The "
                       "photograph will be captured live.",
             bg=APP_BG, font=("Segoe UI", 10, "bold")).pack(pady=(10, 6))
    view = tk.Label(win, bg="black", width=62, height=22)
    view.pack(padx=12)
    status = tk.Label(win, text="", bg=APP_BG, fg="#b00020",
                      font=("Segoe UI", 9, "bold"), wraplength=460)
    status.pack(pady=(6, 0))
    row = tk.Frame(win, bg=APP_BG)
    row.pack(pady=10)

    def _close():
        state["closed"] = True
        try:
            win.destroy()
        except tk.TclError:
            pass

    def _shoot():
        frame = state["frame"]
        if frame is None:
            return
        try:
            encoded, buf = cv2.imencode(".jpg", frame)
        except Exception:
            encoded = False
        if encoded:
            state["data"] = buf.tobytes()
        _close()

    tk.Button(row, text="Capture Photo", bg=BTN_OK, fg="white", width=14,
              command=_shoot).pack(side="left", padx=6)
    tk.Button(row, text="Close", bg=BTN_BG, fg="white", width=14,
              command=_close).pack(side="left", padx=6)
    win.bind("<space>", lambda _e: _shoot())
    win.protocol("WM_DELETE_WINDOW", _close)

    def _tick():
        if state["closed"]:
            return
        try:
            read_ok, frame = cap.read()
        except Exception:
            read_ok, frame = False, None
        good = bool(read_ok and frame is not None
                    and getattr(frame, "size", 0)
                    and float(frame.mean()) > 2.0)
        if good:
            state["fails"] = 0
            if status.cget("text"):
                status.config(text="")
        else:
            state["fails"] = state.get("fails", 0) + 1
            if state["fails"] == 60:
                status.config(
                    text="No picture is coming from the camera. It "
                         "may be in use by another application. "
                         "Close that application, then close this "
                         "window and try again.")
        if read_ok and frame is not None:
            state["frame"] = frame
            try:
                shown = cv2.flip(frame, 1)  # mirror: natural preview
                shown = cv2.resize(shown, (480, 360))
                encoded, buf = cv2.imencode(".png", shown)
                if encoded:
                    photo = tk.PhotoImage(
                        master=win,
                        data=base64.b64encode(buf.tobytes())
                        .decode("ascii"))
                    view.configure(image=photo, width=480, height=360)
                    view.image = photo
            except Exception as exc:
                if not state.get("display_warned"):
                    state["display_warned"] = True
                    print(f"[camera] preview display failed: {exc}")
                    try:
                        status.config(
                            text="The live preview could not be "
                                 "shown, but the camera is working - "
                                 "press Capture Photo to continue.")
                    except Exception:
                        pass
        try:
            win.after(30, _tick)
        except tk.TclError:
            pass

    _tick()
    try:
        parent.wait_window(win)
    finally:
        try:
            cap.release()
        except Exception:
            pass
    return state["data"]


def _age_years(dob):
    """Age in whole years from a YYYY-MM-DD date of birth, or None."""
    try:
        from datetime import date
        year, month, day = (int(p) for p in str(dob).split("-"))
        born = date(year, month, day)
    except (ValueError, TypeError):
        return None
    today = date.today()
    years = today.year - born.year
    if (today.month, today.day) < (born.month, born.day):
        years -= 1
    return years


def _photo_image(path, width=150, height=185):
    """Load a stored photo as a Tk PhotoImage (PNG via OpenCV, with a
    Pillow fallback), or None when it cannot be rendered here."""
    if not path or not os.path.isfile(path):
        return None
    try:
        import cv2
        frame = cv2.imread(path)
        if frame is not None:
            frame = cv2.resize(frame, (width, height))
            encoded, buf = cv2.imencode(".png", frame)
            if encoded:
                return tk.PhotoImage(
                    data=base64.b64encode(buf.tobytes()).decode("ascii"))
    except Exception:
        pass
    try:
        import io
        from PIL import Image
        img = Image.open(path)
        img.thumbnail((width, height))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return tk.PhotoImage(
            data=base64.b64encode(out.getvalue()).decode("ascii"))
    except Exception:
        return None


def _photo_image_from_bytes(data, width=110, height=135):
    """Render raw image bytes as a Tk PhotoImage (PNG via OpenCV,
    Pillow fallback), or None when they cannot be rendered here."""
    if not data:
        return None
    try:
        import cv2
        import numpy as np
        frame = cv2.imdecode(
            np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is not None:
            frame = cv2.resize(frame, (width, height))
            encoded, buf = cv2.imencode(".png", frame)
            if encoded:
                return tk.PhotoImage(
                    data=base64.b64encode(buf.tobytes()).decode("ascii"))
    except Exception:
        pass
    try:
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.thumbnail((width, height))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return tk.PhotoImage(
            data=base64.b64encode(out.getvalue()).decode("ascii"))
    except Exception:
        return None


def _prompt_new_recovery_code(parent) -> bool:
    """Ask the officer to choose a recovery code, entered twice
    (audit-4 fix 3).

    The dialogs explain the one thing the officer must understand:
    the code is used ONLY to restore a lost officer photograph -
    it is not a login password (login stays face-only) - and it
    should be kept written down somewhere safe. The code is stored
    only as a salted hash (nadra_db.set_officer_recovery_code).
    Returns True when a code was set; False when the officer
    cancelled (no code set by this call).
    """
    while True:
        code = simpledialog.askstring(
            "Recovery Code",
            "Choose a recovery code (at least 8 characters).\n\n"
            "It is used ONLY if your officer photograph is ever "
            "lost, so the photograph can be restored. It is NOT a "
            "login password - login stays face-only. Keep it "
            "written down somewhere safe.",
            show="*", parent=parent)
        if code is None:
            return False
        again = simpledialog.askstring(
            "Recovery Code", "Enter the recovery code again to "
            "confirm:", show="*", parent=parent)
        if again is None:
            return False
        if code != again:
            messagebox.showerror(
                "Recovery Code",
                "The two entries do not match. Please try again.",
                parent=parent)
            continue
        ok, msg = nadra_db.set_officer_recovery_code(code)
        if not ok:
            messagebox.showerror("Recovery Code", msg,
                                 parent=parent)
            continue
        return True


class NadraLogin(tk.Tk):
    """Face-only login window: the officer's face IS the credential.

    There is deliberately NO username/password here (the owner's
    decision, 2026-10-31 - same rule as the voter website). The one
    officer photo lives in the NADRA database (nadra_officer row).

    First-run bootstrap: while the officer TABLE is empty (audit
    fix H8 - a persistent marker, not merely a missing photo file),
    the window switches to SETUP mode and offers one-time enrollment
    (record the photo, then verify against it). Once an officer row
    exists, enrollment can never reopen from a deleted photo file.

    Recovery (audit-3 fix 8): when the officer row EXISTS but its
    photograph file is missing, face login can never pass - so the
    window offers a guarded 'Recover Officer Photo' path instead
    (officer CNIC must match the record + a fresh live capture; the
    attempt is written to the Security & Log either way).

    Recovery code (audit-4 fix 3): enrollment also asks the officer
    to set a recovery code (stored only as a hash). When a code is
    set, recovery requires it as well as the CNIC; legacy records
    without a code recover once with the CNIC alone and must set a
    code before continuing. The code is never a login credential.
    """

    def __init__(self):
        super().__init__()
        self.title("NADRA Chief Executive - Login")
        self.geometry("360x250")
        self.resizable(False, False)
        self.configure(bg=APP_BG)
        tk.Label(self, text="NADRA Citizen Data Management",
                 font=("Segoe UI", 13, "bold"), fg="white", bg=HEADER_BG,
                 pady=10).pack(fill="x")
        self._setup_mode = nadra_db.get_officer() is None
        self._recovery_mode = (
            not self._setup_mode
            and nadra_db.officer_photo_abspath() is None)
        if self._setup_mode:
            tk.Label(self, bg=APP_BG, wraplength=320, justify="center",
                     text="First-time setup: no photograph has been "
                          "recorded for the officer yet. Please use the "
                          "button below to record your photograph; "
                          "access to this application will thereafter "
                          "be granted by face recognition.").pack(pady=(16, 4))
            text = "Record Officer Photograph (Setup)"
        elif self._recovery_mode:
            tk.Label(self, bg=APP_BG, wraplength=320, justify="center",
                     text="The officer's photograph file is missing, "
                          "so face login cannot be completed. Use the "
                          "recovery option below: it asks for the "
                          "officer's CNIC, the recovery code (when "
                          "one is set) and a fresh live photograph, "
                          "and the attempt is recorded.").pack(pady=(16, 4))
            text = "Log In with Face Recognition"
        else:
            tk.Label(self, bg=APP_BG, wraplength=320, justify="center",
                     text="Access to this application is granted "
                          "solely through the officer's face "
                          "recognition. No password is used.")\
                .pack(pady=(16, 4))
            text = "Log In with Face Recognition"
        tk.Button(self, text=text, bg=BTN_BG, fg="white", width=32,
                  command=self._face_button).pack(pady=12)
        if self._recovery_mode:
            self.geometry("360x340")
            tk.Label(self, bg=APP_BG, wraplength=320, justify="center",
                     text="Officer CNIC (only for photograph "
                          "recovery):").pack()
            self._recovery_cnic = tk.Entry(self, width=24,
                                           justify="center")
            self._recovery_cnic.pack(pady=4)
            if nadra_db.officer_recovery_code_is_set():
                self.geometry("360x400")
                tk.Label(self, bg=APP_BG, wraplength=320,
                         justify="center",
                         text="Officer Recovery Code (required):"
                         ).pack()
                self._recovery_code = tk.Entry(self, width=24,
                                               justify="center",
                                               show="*")
                self._recovery_code.pack(pady=4)
            else:
                tk.Label(self, bg=APP_BG, wraplength=320,
                         justify="center",
                         text="No recovery code is set yet: after "
                              "this recovery you will be asked to "
                              "set one.").pack(pady=2)
            tk.Button(self, text="Recover Officer Photo", bg=BTN_BG,
                      fg="white", width=32,
                      command=self._recover_officer_photo).pack(pady=6)

    def _open_main_app(self):
        """The one success path into the app (a face match)."""
        self.destroy()
        NadraApp().mainloop()

    def _face_button(self):
        if self._setup_mode:
            self._enroll_officer()
        else:
            self._face_login()

    def _enroll_officer(self):
        """One-time first-run enrollment of the officer's face photo.

        Captures a photo, stores it as the officer photo, then runs
        the normal face login against it - the officer proves the
        loop end-to-end before entering. Any failure keeps the login
        window open with a plain message.
        """
        try:
            live = _capture_face_photo(self)
            if live is None:
                return  # cancelled - stay on the login window
            fd, tmp = tempfile.mkstemp(suffix=".jpg",
                                       prefix="officer_setup_")
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(live)
                ok, msg = nadra_db.attach_officer_photo(tmp)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if not ok:
                messagebox.showerror(
                    "Setup", f"The photograph could not be saved: {msg}")
                return
        except Exception:
            messagebox.showerror(
                "Setup",
                "The photograph could not be recorded. Please try again.")
            return
        # Audit-4 fix 3: enrollment also asks the officer to set
        # the recovery code (used ONLY if this photograph is ever
        # lost). Skipping it is possible here - the legacy CNIC-only
        # recovery then stays in force, loudly logged - and the
        # code can be set later from the main app after face login.
        if _prompt_new_recovery_code(self):
            messagebox.showinfo(
                "Recovery Code Set",
                "Your recovery code has been recorded. Keep it "
                "written down somewhere safe - it is the only way "
                "to restore your photograph if the file is ever "
                "lost.")
        else:
            messagebox.showwarning(
                "No Recovery Code",
                "No recovery code was set. You can set one later "
                "from the main window (Set / Change Recovery Code) "
                "after logging in with your face.")
        messagebox.showinfo(
            "Setup Complete",
            "The officer's photograph has been recorded successfully. "
            "Your face will now be verified once to confirm the "
            "enrollment.")
        self._setup_mode = False
        self._face_login()

    def _recover_officer_photo(self):
        """Guarded recovery of a missing officer photograph file.

        Only offered when an officer record exists but its photo
        file is gone. The typed CNIC must match the officer record
        (checked inside nadra_db.recover_officer_photo, which also
        writes the attempt to the Security & Log), and the new
        photograph is a fresh LIVE camera capture - the same capture
        path as enrollment. It can never create an officer or
        replace a photograph that is present.
        """
        cnic = self._recovery_cnic.get().strip() \
            if hasattr(self, "_recovery_cnic") else ""
        if not cnic:
            messagebox.showerror(
                "Recovery", "Please enter the officer's CNIC first.")
            return
        code = self._recovery_code.get() \
            if hasattr(self, "_recovery_code") else None
        if nadra_db.officer_recovery_code_is_set() and not code:
            messagebox.showerror(
                "Recovery",
                "Please enter the officer's recovery code - it is "
                "required now that a code has been set.")
            return
        live = _capture_face_photo(self)
        if live is None:
            return  # cancelled - stay on the login window
        fd, tmp = tempfile.mkstemp(suffix=".jpg",
                                   prefix="officer_recovery_")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(live)
            ok, msg = nadra_db.recover_officer_photo(cnic, tmp, code)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        if not ok:
            messagebox.showerror("Recovery Refused", msg)
            return
        self._recovery_mode = False
        if not nadra_db.officer_recovery_code_is_set():
            # Audit-4 fix 3: that was a LEGACY (CNIC-only) recovery -
            # the officer must set a recovery code before this flow
            # continues to face login, so CNIC-only recovery never
            # happens twice.
            messagebox.showinfo(
                "Set a Recovery Code",
                "The photograph has been recovered. Before "
                "continuing, you must now set a recovery code - "
                "from now on, recovery will require it as well as "
                "your CNIC.")
            if not _prompt_new_recovery_code(self):
                messagebox.showwarning(
                    "Recovery Code Still Not Set",
                    "The photograph is restored, but no recovery "
                    "code was set. You can set one from the main "
                    "window (Set / Change Recovery Code) after "
                    "logging in with your face.")
                return
        messagebox.showinfo(
            "Photograph Recovered",
            msg + " Your face will now be verified once to log in.")
        self._face_login()

    def _face_login(self):
        """Log in by matching the live face with the officer's photo.

        Every failure shows a plain message - this must never crash
        the login window or leave the camera device open.
        """
        try:
            officer_path = nadra_db.officer_photo_abspath()
            if officer_path is None:
                if nadra_db.get_officer() is not None:
                    messagebox.showinfo(
                        "Officer Photograph Missing",
                        "The officer's photograph file is missing. "
                        "Use the 'Recover Officer Photo' option on "
                        "this window - it asks for the officer's "
                        "CNIC and a fresh live photograph - to "
                        "restore it.")
                else:
                    messagebox.showinfo(
                        "No Officer Photograph",
                        "No photograph has been recorded for the "
                        "officer. Please record one first by using "
                        "the setup button.")
                return
            live = _capture_face_photo(self)
            if live is None:
                return  # cancelled - back to the login window
            ok, detail = face_service.verify_against_nadra_photo(
                officer_path, live)
        except Exception:
            messagebox.showerror(
                "Face Login",
                "Face login could not be completed. Please try again.")
            return
        if ok:
            try:
                _sl.log("NADRA", "nadra_login",
                        "NADRA officer face login successful.",
                        status="ok")
            except Exception:
                pass
            self._open_main_app()
        elif detail.startswith("too_dark"):
            try:
                _sl.log("NADRA", "nadra_login_too_dark",
                        "NADRA officer face login refused: "
                        "insufficient lighting.",
                        status="warn")
            except Exception:
                pass
            messagebox.showwarning(
                "Insufficient Lighting",
                "The lighting is insufficient. Please move to a "
                "well-lit place, keep your face clearly lit, and "
                "try again.")
        elif detail.startswith("no_photo"):
            messagebox.showerror(
                "No Photograph on Record",
                "No photograph exists in the officer's record. Please "
                "record one through the setup option.")
        elif detail.startswith("no_match"):
            try:
                _sl.log("NADRA", "nadra_login_no_match",
                        "NADRA officer face login refused: face "
                        "does not match the recorded photograph.",
                        status="warn")
            except Exception:
                pass
            messagebox.showerror(
                "Face Login Failed",
                "Access denied. This face does not match the officer's "
                "recorded photograph.")
        elif detail.startswith("no_face"):
            try:
                _sl.log("NADRA", "nadra_login_no_face",
                        "NADRA officer face login refused: no face "
                        "detected clearly.",
                        status="warn")
            except Exception:
                pass
            messagebox.showwarning(
                "Face Login",
                "No face was detected clearly. Please face the "
                "camera directly in adequate lighting and try again.")
        elif detail.startswith("not_configured"):
            messagebox.showerror(
                "Face Login Not Available",
                "Face login is not available on this machine. DeepFace "
                f"is not installed in this Python interpreter:\n{sys.executable}\n\n"
                "Please launch the application through start_nadra.bat, "
                "which uses the correct Python installation.")
        else:
            try:
                _sl.log("NADRA", "nadra_login_failed",
                        "NADRA officer face login refused. "
                        f"Detail: {detail}",
                        status="warn")
            except Exception:
                pass
            messagebox.showerror(
                "Face Login",
                "Face login could not be completed. Please try again.")


class NadraApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("NADRA Chief Executive - Citizen Records")
        self.geometry("900x620")
        self.configure(bg=APP_BG)
        nadra_db.init_db()
        self._build_ui()
        self.refresh()
        self.refresh_officer_status()
        self.loaded_id = None
        self.pending_photo = None

    # ---------- UI ----------
    def _build_ui(self):
        header = tk.Label(self, text="NADRA: Citizen Records",
                          font=("Segoe UI", 14, "bold"), fg="white",
                          bg=HEADER_BG, pady=10)
        header.pack(fill="x")
        officer_bar = tk.Frame(self, bg=APP_BG)
        officer_bar.pack(fill="x", padx=10, pady=(6, 0))
        tk.Label(officer_bar, bg=APP_BG,
                 text="Officer (meri) photo — face login ke liye:")\
            .pack(side="left")
        self.officer_status = tk.Label(officer_bar, text="Photo: Not Available",
                                       bg=APP_BG)
        self.officer_status.pack(side="left", padx=(4, 8))
        tk.Button(officer_bar, text="Set or Change Officer Photo",
                  command=self.choose_officer_photo).pack(side="left")
        tk.Button(officer_bar, text="Set / Change Recovery Code",
                  command=self.set_change_recovery_code)\
            .pack(side="left", padx=(6, 0))
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tab_records = ttk.Frame(nb)
        self.tab_add_edit = ttk.Frame(nb)
        nb.add(self.tab_records, text="  View / Search / Delete  ")
        nb.add(self.tab_add_edit, text="  Add / Edit Citizen  ")
        self._build_records_tab()
        self._build_form_tab()
        footer = tk.Label(self,
                          text="This app manages NADRA citizen data ONLY."
                               " It has no election or voting controls.",
                          fg="#555", bg=APP_BG, font=("Segoe UI", 9))
        footer.pack(side="bottom", pady=4)

    def _build_records_tab(self):
        f = self.tab_records
        search = tk.Frame(f, bg=APP_BG)
        search.pack(fill="x", padx=10, pady=8)
        tk.Label(search, text="Search (CNIC / name / constituency):",
                 bg=APP_BG).pack(side="left")
        self.search_var = tk.StringVar()
        tk.Entry(search, textvariable=self.search_var, width=32)\
            .pack(side="left", padx=6)
        tk.Button(search, text="Search", bg=BTN_BG, fg="white",
                  command=self.refresh).pack(side="left", padx=2)
        tk.Button(search, text="Show All",
                  command=lambda: (self.search_var.set(""), self.refresh())
                  ).pack(side="left", padx=2)

        cols = ("id", "cnic", "name", "dob", "mobile", "constituency")
        ttk.Style().configure("Citizen.Treeview", rowheight=58)
        self.tree = ttk.Treeview(f, columns=cols, style="Citizen.Treeview",
                                 show="tree headings", height=8)
        self.tree.heading("#0", text="Photo")
        self.tree.column("#0", width=64, anchor="center")
        for i, (text, w) in enumerate((("ID", 40), ("CNIC", 130),
                                       ("Full Name", 180),
                                       ("Date of Birth", 100),
                                       ("Mobile", 130),
                                       ("Constituency", 100))):
            self.tree.heading(f"#{i + 1}", text=text)
            self.tree.column(f"#{i + 1}", width=w)
        self.tree.pack(fill="both", expand=True, padx=10, pady=4)
        self.tree.bind("<Double-1>", self.load_selected)

        btns = tk.Frame(f, bg=APP_BG)
        btns.pack(fill="x", padx=10, pady=6)
        tk.Button(btns, text="Load Selected -> Edit Form",
                  command=self.load_selected).pack(side="left", padx=4)
        tk.Button(btns, text="Delete Selected", bg="#b91c1c", fg="white",
                  command=self.delete_selected).pack(side="left", padx=4)
        tk.Button(btns, text="View NADRA Card", bg=BTN_BG, fg="white",
                  command=self.show_card).pack(side="left", padx=4)
        self.msg = tk.Label(f, text="", bg=APP_BG, anchor="w")
        self.msg.pack(fill="x", padx=12)

    def _build_form_tab(self):
        f = self.tab_add_edit
        box = ttk.LabelFrame(f, text="Citizen details")
        box.pack(padx=20, pady=20, fill="x")
        self.entries = {}
        for i, label in enumerate(("CNIC (35202-0000005-1):",
                                   "Full Name:",
                                   "Date of Birth (YYYY-MM-DD):",
                                   "Mobile Number:",
                                   "National Constituency (NA):",
                                   "Provincial Constituency (PB):")):
            tk.Label(box, text=label).grid(row=i, column=0, sticky="w",
                                           padx=10, pady=6)
            e = tk.Entry(box, width=34)
            e.grid(row=i, column=1, pady=6, sticky="w")
            self.entries[label] = e
        tk.Label(box, text="Photo (NADRA record):").grid(
            row=6, column=0, sticky="w", padx=10, pady=6)
        photo_row = tk.Frame(box)
        photo_row.grid(row=6, column=1, pady=6, sticky="w")
        self.photo_status = tk.Label(photo_row, text="Photo: Not Available")
        self.photo_status.pack(side="left", padx=(0, 8))
        tk.Button(photo_row, text="Capture Live Photo (Camera)",
                  command=self.choose_photo).pack(side="left")
        self.photo_preview = tk.Label(
            photo_row, text="No\nPhoto", bg="#eeeeee",
            relief="solid", bd=1, width=18, height=10)
        self.photo_preview.pack(side="left", padx=(12, 0))
        self._preview_img = None
        self._bind_cnic_autohyphen(
            self.entries["CNIC (35202-0000005-1):"])
        self.form_id = tk.Label(box, text="Mode: ADD NEW", fg="#555")
        self.form_id.grid(row=7, column=0, columnspan=2, sticky="w")
        btns = tk.Frame(box, bg="#f0f0f0")
        btns.grid(row=8, column=0, columnspan=2, pady=10)
        tk.Button(btns, text="Save New Record", bg=BTN_OK, fg="white",
                  command=self.add_record).pack(side="left", padx=4)
        tk.Button(btns, text="Update Loaded Record", bg=BTN_BG, fg="white",
                  command=self.update_record).pack(side="left", padx=4)
        tk.Button(btns, text="Clear Form", command=self.clear_form)\
            .pack(side="left", padx=4)

    # ---------- Actions ----------
    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self._thumb_refs = []
        for c in nadra_db.get_all_citizens(self.search_var.get()):
            thumb = None
            if "photo_path" in c.keys() and c["photo_path"]:
                thumb = _photo_image(
                    nadra_db.photo_abspath(c["photo_path"]),
                    width=44, height=52)
            if thumb is not None:
                self._thumb_refs.append(thumb)
            self.tree.insert(
                "", "end", image=thumb if thumb is not None else "",
                values=(c["id"], c["cnic"], c["full_name"],
                        c["date_of_birth"], c["mobile_number"],
                        c["constituency"] + (
                            " / " + c["provincial_constituency"]
                            if "provincial_constituency" in c.keys()
                            and c["provincial_constituency"] else "")))

    def _selected_citizen(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning(
                "No selection", "Select a citizen record in the table first.")
            return None
        return self.tree.item(selection[0])["values"][0]

    def load_selected(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning(
                "No selection", "Select a citizen record in the table first.")
            return
        cid = self.tree.item(selection[0])["values"][0]
        citizen = nadra_db.get_connection().execute(
            "SELECT * FROM citizens WHERE id=?", (cid,)).fetchone()
        if not citizen:
            return
        self.loaded_id = cid
        values = (citizen["cnic"], citizen["full_name"],
                  citizen["date_of_birth"], citizen["mobile_number"],
                  citizen["constituency"],
                  citizen["provincial_constituency"]
                  if "provincial_constituency" in citizen.keys() else "")
        for label, value in zip(self.entries.keys(), values):
            e = self.entries[label]
            e.delete(0, "end")
            e.insert(0, value)
        self.form_id.config(text=f"Mode: EDIT RECORD #{cid}",
                            fg=HEADER_BG)
        self.pending_photo = None
        has_photo = ("photo_path" in citizen.keys()
                     and bool(citizen["photo_path"]))
        self.photo_status.config(
            text="Photo: Available" if has_photo else "Photo: Not Available")
        self._set_photo_preview(self._preview_for_citizen(citizen))

    def _bind_cnic_autohyphen(self, entry):
        """Auto-hyphen the CNIC field while typing: the officer types
        digits only and the hyphens appear by themselves
        (35202-0000023-5) - nobody has to type a hyphen (owner's
        rule, 2026-10-31). The value is rebuilt from its digits on
        every key release, so backspace and paste behave too.
        """
        entry.bind("<KeyRelease>",
                   lambda _event: self._autohyphen_entry(entry))

    @staticmethod
    def _autohyphen_entry(entry):
        """Rebuild one CNIC entry's text from its digits, hyphenated."""
        digits = "".join(
            ch for ch in entry.get() if ch.isdigit())[:13]
        text = digits[:5]
        if len(digits) > 5:
            text += "-" + digits[5:12]
        if len(digits) > 12:
            text += "-" + digits[12:]
        if entry.get() != text:
            entry.delete(0, "end")
            entry.insert(0, text)
            entry.icursor("end")

    def _set_photo_preview(self, img):
        """Show img in the form's preview box (None = placeholder)."""
        self._preview_img = img
        if img is not None:
            self.photo_preview.config(image=img, text="",
                                      width=150, height=185)
        else:
            self.photo_preview.config(image="", text="No\nPhoto",
                                      width=18, height=10)

    def _preview_for_citizen(self, citizen):
        if (citizen is not None and "photo_path" in citizen.keys()
                and citizen["photo_path"]):
            return _photo_image(
                nadra_db.photo_abspath(citizen["photo_path"]),
                width=150, height=185)
        return None

    def _form_values(self):
        return tuple(self.entries[k].get() for k in self.entries.keys())

    def add_record(self):
        cnic, name, dob, mobile, constituency, prov = self._form_values()
        ok, msg = nadra_db.add_citizen(cnic, name, dob, mobile, constituency,
                                       prov)
        if ok and self.pending_photo:
            citizen = nadra_db.get_citizen(cnic.strip())
            if citizen:
                pok, pmsg = nadra_db.attach_photo(citizen["id"],
                                                  self.pending_photo)
                if pok:
                    msg = msg + " " + pmsg
            self._discard_pending_photo()
        self._flash(ok, msg)
        if ok:
            self.clear_form()
            self.refresh()

    def _discard_pending_photo(self):
        if self.pending_photo:
            try:
                os.remove(self.pending_photo)
            except OSError:
                pass
            self.pending_photo = None

    def _find_duplicate_face(self, photo_bytes, exclude_id=None):
        """The first OTHER citizen whose stored photo matches this
        face, or None. A broken/unavailable engine simply means 'no
        duplicate found' - this check must never block a save alone.
        """
        try:
            citizens = nadra_db.get_all_citizens()
        except Exception:
            return None
        for citizen in citizens:
            if exclude_id is not None and citizen["id"] == exclude_id:
                continue
            if ("photo_path" not in citizen.keys()
                    or not citizen["photo_path"]):
                continue
            path = nadra_db.photo_abspath(citizen["photo_path"])
            if not path:
                continue
            try:
                ok, _detail = face_service.verify_against_nadra_photo(
                    path, photo_bytes)
            except Exception:
                return None
            if ok:
                return citizen
        return None

    def choose_photo(self):
        """Take the citizen's photo LIVE from the camera.

        Registration photos are never picked from storage (the
        owner's rule): the citizen is standing at the NADRA desk.
        EDIT mode attaches the photo to the loaded record at once;
        ADD mode stages it and add_record attaches it after saving.

        Before anything is stored, the face is checked against every
        other citizen's photo: a match means the same person may
        already hold a record under another CNIC, so the officer
        gets a warning and the choice to stop.
        """
        data = _capture_face_photo(self)
        if data is None:
            return
        self.msg.config(text="Verifying the face against existing "
                             "records...", fg="#555")
        self.update_idletasks()
        duplicate = self._find_duplicate_face(
            data, exclude_id=self.loaded_id)
        if duplicate is not None:
            proceed = messagebox.askyesno(
                "Duplicate Face Detected",
                "This face matches the photograph of an existing record:\n"
                f"{duplicate['full_name']} (CNIC {duplicate['cnic']})"
                "\n\nOne person holding two NADRA records may constitute "
                "fraud.\nDo you still wish to attach this photograph?")
            if not proceed:
                self._flash(False, "The photograph was not attached: "
                                   "duplicate face detected.")
                return
        self._set_photo_preview(_photo_image_from_bytes(
            data, width=150, height=185))
        fd, tmp = tempfile.mkstemp(suffix=".jpg",
                                   prefix="citizen_live_")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if self.loaded_id:
            ok, msg = nadra_db.attach_photo(self.loaded_id, tmp)
            try:
                os.remove(tmp)
            except OSError:
                pass
            self._flash(ok, msg)
            if ok:
                self.photo_status.config(text="Photo: Available")
        else:
            self._discard_pending_photo()
            self.pending_photo = tmp
            self.photo_status.config(
                text="Photo: live li gayi (Save par attach hogi)")

    def show_card(self):
        """Feature: the NADRA Card - one citizen as an ID-card view
        (photo, CNIC, constituency, age and the 18+ voting badge)."""
        cid = self._selected_citizen()
        if cid is None:
            return
        citizen = nadra_db.get_connection().execute(
            "SELECT * FROM citizens WHERE id=?", (cid,)).fetchone()
        if not citizen:
            return
        win = tk.Toplevel(self)
        win.title(f"NADRA Card - {citizen['full_name']}")
        win.resizable(False, False)
        win.configure(bg="white")
        tk.Label(win, text="NADRA - CITIZEN RECORD CARD (DEMO)",
                 font=("Segoe UI", 12, "bold"), fg="white",
                 bg=HEADER_BG, pady=8).pack(fill="x")
        body = tk.Frame(win, bg="white")
        body.pack(fill="both", expand=True, padx=14, pady=12)
        photo_path = None
        if ("photo_path" in citizen.keys() and citizen["photo_path"]):
            photo_path = nadra_db.photo_abspath(citizen["photo_path"])
        img = _photo_image(photo_path) if photo_path else None
        if img is not None:
            lbl = tk.Label(body, image=img, bg="white",
                           relief="solid", bd=1)
            lbl.pack(side="left", padx=(0, 14))
            win._card_photo = img
        else:
            tk.Label(body, text="No\nPhoto", bg="#eeeeee", width=16,
                     height=9, relief="solid",
                     bd=1).pack(side="left", padx=(0, 14))
        info = tk.Frame(body, bg="white")
        info.pack(side="left", fill="both", expand=True)
        tk.Label(info, text=citizen["full_name"],
                 font=("Segoe UI", 15, "bold"), bg="white",
                 anchor="w").pack(fill="x", pady=(0, 6))
        age = _age_years(citizen["date_of_birth"])
        rows = (("CNIC:", citizen["cnic"]),
                ("National:", citizen["constituency"]),
                ("Provincial:", citizen["provincial_constituency"]
                 if "provincial_constituency" in citizen.keys()
                 and citizen["provincial_constituency"] else "-"),
                ("Date of Birth:", citizen["date_of_birth"]),
                ("Age:", f"{age} years" if age is not None else "-"),
                ("Mobile:", citizen["mobile_number"]))
        for label, value in rows:
            row = tk.Frame(info, bg="white")
            row.pack(fill="x", pady=2)
            tk.Label(row, text=label, font=("Segoe UI", 10, "bold"),
                     bg="white", width=14,
                     anchor="w").pack(side="left")
            tk.Label(row, text=str(value), font=("Segoe UI", 10),
                     bg="white", anchor="w").pack(side="left")
        eligible = age is not None and age >= 18
        tk.Label(win, text=("Eligible to Vote (18+): YES"
                            if eligible else
                            "Eligible to Vote (18+): NO"),
                 font=("Segoe UI", 10, "bold"), fg="white",
                 bg=BTN_OK if eligible else "#b91c1c",
                 pady=5).pack(fill="x", padx=14, pady=(0, 6))
        tk.Label(win, text="This is a demonstration record card. "
                           "It is not an official NADRA identity card.",
                 font=("Segoe UI", 8), fg="#666",
                 bg="white").pack(pady=(0, 10))

    def set_change_recovery_code(self):
        """Set or change the officer recovery code (audit-4 fix 3).

        This action only exists here, AFTER a successful face
        login. When a code is already set, the CURRENT code must
        be entered before a new one is accepted. The code is used
        solely for officer-photograph recovery - it never logs
        anyone in.
        """
        if nadra_db.officer_recovery_code_is_set():
            current = simpledialog.askstring(
                "Recovery Code",
                "Enter the CURRENT recovery code first:",
                show="*", parent=self)
            if current is None:
                return
            if not nadra_db.verify_officer_recovery_code(current):
                try:
                    _sl.log("NADRA",
                            "officer_recovery_code_change_failed",
                            "A recovery-code change was refused: "
                            "the current code entered was incorrect.",
                            status="warn")
                except Exception:
                    pass
                messagebox.showerror(
                    "Recovery Code",
                    "The current recovery code entered is "
                    "incorrect. The code was not changed.",
                    parent=self)
                return
        if _prompt_new_recovery_code(self):
            try:
                _sl.log("NADRA", "officer_recovery_code_changed",
                        "The officer recovery code was set/changed "
                        "from the NADRA app after a face login.",
                        status="ok")
            except Exception:
                pass
            messagebox.showinfo(
                "Recovery Code",
                "The recovery code has been recorded. Keep it "
                "written down somewhere safe.", parent=self)

    def refresh_officer_status(self):
        has = nadra_db.officer_photo_abspath() is not None
        self.officer_status.config(
            text="Photo: Available" if has else "Photo: Not Available")

    def choose_officer_photo(self):
        """Record or change the officer's (the owner's) face photo.

        This photo is what the login window's face option matches
        against, so only the authorized officer should set it - which
        is why it lives behind the login, inside the app.
        """
        path = filedialog.askopenfilename(
            title="Select the Officer's Photograph",
            filetypes=(("Image files", "*.jpg *.jpeg *.png *.bmp *.webp"),
                       ("All files", "*.*")))
        if not path:
            return
        ok, msg = nadra_db.attach_officer_photo(path)
        self._flash(ok, msg)
        if ok:
            self.refresh_officer_status()

    def update_record(self):
        if not self.loaded_id:
            messagebox.showinfo("No record loaded",
                                "Load a record from the table first "
                                "(double-click a row).")
            return
        cnic = self.entries["CNIC (35202-0000005-1):"].get()
        name = self.entries["Full Name:"].get()
        dob = self.entries["Date of Birth (YYYY-MM-DD):"].get()
        mobile = self.entries["Mobile Number:"].get()
        const = self.entries["National Constituency (NA):"].get()
        prov = self.entries["Provincial Constituency (PB):"].get()
        ok, msg = nadra_db.update_citizen(self.loaded_id, cnic, name, dob,
                                          mobile, const, prov)
        self._flash(ok, msg)
        if ok:
            self.refresh()

    def delete_selected(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("No selection",
                                   "Select a record in the table first.")
            return
        cid, cnic = (self.tree.item(selection[0])["values"][0],
                     self.tree.item(selection[0])["values"][1])
        if messagebox.askyesno(
                "Confirm deletion",
                f"Delete NADRA record #{cid} for CNIC {cnic}?\n"
                "This cannot be undone."):
            ok, msg = nadra_db.delete_citizen(cid)
            self._flash(ok, msg)
            self.refresh()

    def clear_form(self):
        for e in self.entries.values():
            e.delete(0, "end")
        self.loaded_id = None
        self._discard_pending_photo()
        self.photo_status.config(text="Photo: Not Available")
        self._set_photo_preview(None)
        self.form_id.config(text="Mode: ADD NEW", fg="#555")

    def _flash(self, ok, msg):
        self.msg.config(text=msg, fg=BTN_OK if ok else "#b91c1c")


if __name__ == "__main__":
    init_db.init_all()
    NadraLogin().mainloop()

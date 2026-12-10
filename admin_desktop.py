"""Admin Desktop Application V2.

V1: elections, candidates, results, ledger verification.
V2: Sepolia contract controls, voter wallet registration,
    Reveal & Count, persistent Security & Log.
Login: the administrator's face, verified against the NADRA
officer photograph (read-only). NADRA records are never changed
from this application. NO vote alteration."""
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
        ("web3", "web3"),
        ("solcx", "py-solc-x"),
        ("cv2", "opencv-python"),
        ("PIL", "Pillow"),
        ("deepface", "deepface"),
        ("numpy", "numpy"),
        ("cryptography", "cryptography")
    ])
import base64, json, os, queue, sys, tempfile, threading, tkinter as tk
from tkinter import messagebox as msg, ttk
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
from database import init_db, nadra_db, voting_db
from services import face_service
from services import election_service as es, results_service as rs, security_log as sl
from services.reveal_service import list_pending as lp, reveal_all as ra, incomplete_status as istatus

APP_BG="#eef2f7"; HEADER="#1e3a5f"; BTN_BG="#1e3a5f"; BTN_OK="#2e7d32"; BTN_WARN="#b45309"; BTN_RED="#b91c1c"
PNAMES=("Setup","Voting","Reveal","Closed")

# Persistent admin config (contract address survives restarts).
_ADMIN_CFG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "admin_config.json")

def _load_admin_cfg():
    try:
        with open(_ADMIN_CFG, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}

def _save_admin_cfg(data):
    import os as _os
    _os.makedirs(_os.path.dirname(_ADMIN_CFG), exist_ok=True)
    with open(_ADMIN_CFG, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def guide_steps(election, cand_count=0, voters_total=0, wallets_ready=0,
                unrevealed=0):
    """Ordered steps for running ONE election, with live states.

    Returns a list of dicts: key, label, state ("done" / "current" /
    "todo"), hint (what to do while this step is current) and tab
    (where the step lives). Exactly one step is "current" - the
    first one not yet done - so the admin always has a single next
    action. Pure function: every input is passed in, which keeps it
    testable without a GUI.
    """
    if election is None:
        return [dict(key="create", label="Create Election",
                     state="current", tab="elec",
                     hint="No election yet. In the Elections tab, enter "
                          "a title, choose the ballot and mode, and "
                          "click Create Election.")]
    mode = config.normalize_mode(election["mode"]) or "local"
    status = election["status"]
    steps = []

    def add(key, label, done, hint, tab):
        steps.append(dict(key=key, label=label, done=done,
                          hint=hint, tab=tab))

    if mode == "sepolia":
        onchain = ("onchain_id" in election.keys()
                   and election["onchain_id"] is not None)
        add("create", "Create Election", bool(onchain),
            "This Sepolia election has no Onchain ID yet - its "
            "creation did not reach the blockchain. Create it again "
            "from the Elections tab.", "elec")
        add("candidates", "Add Candidates", cand_count >= 1,
            "No candidates yet. Go to the Candidates tab, select this "
            "election, and add at least one candidate (name, photo, "
            "party, symbol, constituency). Candidates cannot be "
            "added after voting starts.", "cand")
        prov_done = voters_total > 0 and wallets_ready >= voters_total
        if voters_total == 0:
            ph = ("Provision syncs the voters from NADRA, creates and "
                  "funds their wallets, and registers them on-chain. "
                  "Do this BEFORE starting voting - registration "
                  "closes once voting starts.")
        elif not prov_done:
            ph = (f"Only {wallets_ready} of {voters_total} voters are "
                  "prepared. Run Provision Wallets in Blockchain "
                  "Controls until every voter is ready.")
        else:
            ph = ""
        add("provision", "Provision Voters", prov_done, ph, "bc")
        add("start", "Start Voting",
            status in ("active", "reveal", "closed"),
            "In Blockchain Controls: click Connect, select this "
            "election, and press Start Voting.", "bc")
        add("stop_reveal", "Stop & Reveal", status == "closed",
            "In Blockchain Controls press 'Stop -> Reveal', then open "
            "the Reveal & Count tab and run the count, so every "
            "committed vote is revealed and counted.", "bc")
        add("finalize", "Finalize", status == "closed",
            "In Blockchain Controls press 'Finalize -> Closed'. Do "
            "this only AFTER Reveal & Count - votes that are still "
            "unrevealed can never be counted afterwards.", "bc")
        published = False
        try:
            published = bool(election["results_published"])
        except Exception:
            published = False
        add("publish", "Publish Results",
            status == "closed" and published,
            "In Blockchain Controls press 'Publish Results'. Only "
            "then do the results appear on the voter website - until "
            "you publish, voters see that the official announcement "
            "is still pending.", "bc")
    else:
        return [dict(key="unsupported", label="Local Election",
                       state="current", tab="elec",
                       hint="Local elections have been removed. "
                            "This election cannot be run - "
                            "elections are Sepolia (blockchain) "
                            "only now.")]
    current_set = False
    for s in steps:
        if s.pop("done"):
            s["state"] = "done"
        elif not current_set:
            s["state"] = "current"
            current_set = True
        else:
            s["state"] = "todo"
    return steps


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
        msg.showerror(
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
        msg.showerror(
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

class AdminLogin(tk.Tk):
    """Face-only login, exactly as in the NADRA application.

    The administrator's live face is matched against the NADRA
    officer photograph (read-only). There is no password and NO
    enrollment in this app (audit fix H8): the officer is enrolled
    once, in the NADRA application, and this app can never create
    or overwrite the officer photograph. Refused attempts are
    written to the Security & Log.
    """

    def __init__(self):
        super().__init__()
        self.title("Admin Login - Blockchain-Based Voting System")
        self.geometry("400x300")
        self.resizable(False, False)
        self.configure(bg=APP_BG)
        try:
            init_db.init_all()
        except Exception:
            pass
        tk.Label(self, text="Election Commission Admin",
                 font=("Segoe UI", 13, "bold"), fg="white", bg=HEADER,
                 pady=10).pack(fill="x")
        # H8: setup mode exists only while the officer TABLE is
        # truly empty (a deleted photo file can never reopen
        # enrollment). This app never enrolls: enrollment happens
        # in the NADRA application first.
        self._setup_mode = nadra_db.get_officer() is None
        if self._setup_mode:
            tk.Label(self, bg=APP_BG, wraplength=330, justify="center",
                     text="No officer has been enrolled yet. "
                          "Enrollment is done in the NADRA "
                          "application first: open the NADRA app, "
                          "record the officer photograph there, and "
                          "then return here to log in.").pack(pady=(16, 4))
            text = "Log In with Face Recognition"
        else:
            tk.Label(self, bg=APP_BG, wraplength=330, justify="center",
                     text="Access to this application is granted "
                          "solely through the administrator's face "
                          "recognition. No password is used.")\
                .pack(pady=(16, 4))
            text = "Log In with Face Recognition"
        tk.Button(self, text=text, bg=BTN_BG, fg="white", width=34,
                  command=self._face_button).pack(pady=12)

    def _face_button(self):
        if self._setup_mode:
            msg.showinfo(
                "Enrollment Required",
                "No officer has been enrolled yet. Enrollment is "
                "done in the NADRA application first: open the "
                "NADRA app and record the officer photograph there, "
                "then return here to log in.")
            return
        self._face_login()

    def _open_main_app(self):
        self.destroy()
        AdminApp().mainloop()

    def _log_failure(self, kind, detail=""):
        try:
            sl.log("Admin", kind,
                   "Administrator face login refused." +
                   (f" Detail: {detail}" if detail else ""),
                   status="warn")
        except Exception:
            pass

    def _face_login(self):
        try:
            officer_path = nadra_db.officer_photo_abspath()
            if officer_path is None:
                msg.showinfo(
                    "No Officer Photograph",
                    "The officer's photograph file is missing. "
                    "Recovery is done in the NADRA application: open "
                    "the NADRA app and use its 'Recover Officer "
                    "Photo' option there, then return here to log "
                    "in. This Admin app cannot restore it.")
                return
            live = _capture_face_photo(self)
            if live is None:
                return  # cancelled - back to the login window
            ok, detail = face_service.verify_against_nadra_photo(
                officer_path, live)
        except Exception:
            msg.showerror(
                "Face Login",
                "Face login could not be completed. Please try again.")
            return
        if ok:
            try:
                sl.log("Admin", "admin_login",
                       "Administrator face login successful.",
                       status="ok")
            except Exception:
                pass
            self._open_main_app()
        elif detail.startswith("too_dark"):
            self._log_failure("admin_face_login_too_dark", detail)
            msg.showwarning(
                "Insufficient Lighting",
                "The lighting is insufficient. Please move to a "
                "well-lit place, keep your face clearly lit, and "
                "try again.")
        elif detail.startswith("no_photo"):
            msg.showerror(
                "No Photograph on Record",
                "No photograph exists in the officer's record. "
                "Enrollment is managed in the NADRA application.")
        elif detail.startswith("no_match"):
            self._log_failure("admin_face_login_no_match", detail)
            msg.showerror(
                "Face Login Failed",
                "Access denied. This face does not match the officer's "
                "recorded photograph.")
        elif detail.startswith("no_face"):
            msg.showwarning(
                "Face Login",
                "No face was detected clearly. Please face the "
                "camera directly in adequate lighting and try again.")
        elif detail.startswith("not_configured"):
            msg.showerror(
                "Face Login Not Available",
                "Face login is not available on this machine. DeepFace "
                f"is not installed in this Python interpreter:\n{sys.executable}\n\n"
                "Please launch the application with the Python "
                "installation in which DeepFace is installed (the "
                "same interpreter used by the NADRA application).")
        else:
            self._log_failure("admin_face_login_failed", detail)
            msg.showerror(
                "Face Login",
                "Face login could not be completed. Please try again.")


class AdminApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Admin - Election & Blockchain Management")
        self.geometry("1100x790")
        self.configure(bg=APP_BG)
        init_db.init_all()
        self._svc=None
        self._chain_busy=False
        self._chain_op=""
        self._loading_win=None
        self._chain_results=queue.Queue()
        self.after(50,self._chain_poll)
        # Initialize _emap before _build_ui() so that after(100)
        # callbacks inside _build_candidates_tab() don't crash when
        # _emap doesn't exist yet.
        self._emap={}
        self._emap_bc={}
        self._build_ui()
        self._refresh_elections()
    def _flash(self,label,ok,msg): label.config(text=msg,fg=BTN_OK if ok else BTN_RED)
    def _busy_blocked(self,label):
        """Busy-lock check for chain handlers: while one blockchain
        operation is running on the background thread, other chain
        operations do nothing. A click queued during a wait must never
        fire a second transaction later - that is how an election once
        got Finalize clicked right after Stop and was closed before its
        votes were revealed."""
        if self._chain_busy:
            self._flash(label,False,
                        f"{self._chain_op or 'Operation'} chal raha "
                        "hai, intezar karein...")
            return True
        return False
    def _run_chain(self,work,done,op="Operation",label=None):
        """Run work() on a daemon background thread so slow Sepolia
        operations (RPC reads, transaction sends, receipt waits,
        wallet funding loops) never freeze the Tk window (Windows
        'Not Responding'). work() must NOT touch widgets; its return
        value (or exception) is put into a thread-safe queue and
        delivered to done(result,exc) on the UI thread by the
        after()-driven _chain_poll, and done() performs every widget
        update there. (The worker itself never calls Tk: an after()
        posted from a non-main thread is not delivered reliably and
        raises 'main thread is not in main loop' when the UI thread
        pumps events with update() instead of mainloop().) The
        _chain_busy lock is held until done() runs. Returns False,
        doing nothing, if an operation is already running."""
        if self._chain_busy: return False
        self._chain_busy=True
        self._chain_op=op
        self._show_loading(op)
        if label is not None:
            label.config(text=f"{op} chal raha hai, intezar karein...",fg=BTN_WARN)
        def _worker():
            result,exc=None,None
            try: result=work()
            except Exception as e: exc=e
            self._chain_results.put((done,result,exc))
        threading.Thread(target=_worker,daemon=True).start()
        return True
    def _show_loading(self,op):
        """Loading popup shown while a chain operation runs: it
        names the operation and animates until _chain_done closes
        it. Its X button is disabled - closing the popup must never
        look like cancelling the operation, which runs on anyway."""
        self._hide_loading()
        try:
            win=tk.Toplevel(self)
            win.title(op)
            win.transient(self)
            win.resizable(False,False)
            win.protocol("WM_DELETE_WINDOW",lambda: None)
            tk.Label(win,text=f"{op} chal raha hai...",font=("Segoe UI",12,"bold"),padx=24,pady=10).pack()
            tk.Label(win,text="Intezar karein - blockchain par confirm ho raha hai.",font=("Segoe UI",9),padx=24).pack()
            bar=ttk.Progressbar(win,mode="indeterminate",length=260)
            bar.pack(padx=24,pady=14)
            bar.start(12)
            win.update_idletasks()
            x=self.winfo_rootx()+(self.winfo_width()-win.winfo_width())//2
            y=self.winfo_rooty()+(self.winfo_height()-win.winfo_height())//2
            win.geometry(f"+{x}+{y}")
            self._loading_win=win
        except Exception:
            self._loading_win=None
    def _hide_loading(self):
        win=getattr(self,"_loading_win",None)
        self._loading_win=None
        if win is not None:
            try: win.destroy()
            except Exception: pass
    def _chain_done(self,done,result,exc):
        self._chain_busy=False
        self._chain_op=""
        self._hide_loading()
        done(result,exc)
    def _chain_poll(self):
        """UI-thread drain for finished chain operations, started in
        __init__ and self-rescheduling every 50 ms via after(). Each
        queued result is handed to _chain_done (which releases the
        busy lock and runs the handler's completion callback) here on
        the UI thread, never on a worker thread."""
        try:
            while True:
                done,result,exc=self._chain_results.get_nowait()
                self._chain_done(done,result,exc)
        except queue.Empty:
            pass
        try: self.after(50,self._chain_poll)
        except Exception: pass  # window already closed
    def _build_ui(self):
        tk.Label(self,text="Election Administration: Blockchain-Based Voting System",font=("Segoe UI",14,"bold"),fg="white",bg=HEADER,pady=10).pack(fill="x")
        self._build_guide()
        nb=ttk.Notebook(self); self.nb=nb; nb.pack(fill="both",expand=True,padx=8,pady=8)
        self.t_elec=ttk.Frame(nb); self.t_cand=ttk.Frame(nb); self.t_stat=ttk.Frame(nb)
        self.t_bc=ttk.Frame(nb); self.t_rev=ttk.Frame(nb); self.t_log=ttk.Frame(nb)
        nb.add(self.t_elec,text="  Elections  ")
        nb.add(self.t_cand,text="  Candidates  ")
        nb.add(self.t_stat,text="  Results & Ledger  ")
        nb.add(self.t_bc,text="  Blockchain Controls  ")
        nb.add(self.t_rev,text="  Reveal & Count  ")
        nb.add(self.t_log,text="  Security & Log  ")
        self._build_elections_tab()
        self._build_candidates_tab()
        self._build_stats_tab()
        self._build_blockchain_tab()
        self._build_reveal_tab()
        self._build_security_tab()
        tk.Label(self,text="NO vote alteration. NADRA records are read-only in this application.",fg="#555",bg=APP_BG,font=("Segoe UI",9)).pack(side="bottom",pady=4)

    # ---------- Election Guide (step-by-step panel) ----------
    def _build_guide(self):
        gf = tk.LabelFrame(self, text=" Election Guide - follow the steps in order ",
                           bg=APP_BG, fg="#333", font=("Segoe UI", 9, "bold"))
        gf.pack(fill="x", padx=8, pady=(6, 0))
        row1 = tk.Frame(gf, bg=APP_BG); row1.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(row1, text="Election:", bg=APP_BG).pack(side="left")
        self.g_sel = ttk.Combobox(row1, state="readonly", width=54)
        self.g_sel.pack(side="left", padx=6)
        self.g_sel.bind("<<ComboboxSelected>>", lambda _e: self._refresh_guide())
        tk.Button(row1, text="Refresh", command=self._refresh_guide).pack(side="left")
        tk.Button(row1, text="System Health", bg=BTN_BG, fg="white", command=self._open_health).pack(side="left", padx=6)
        self.g_steps = tk.Frame(gf, bg=APP_BG)
        self.g_steps.pack(fill="x", padx=8, pady=2)
        row3 = tk.Frame(gf, bg=APP_BG); row3.pack(fill="x", padx=8, pady=(2, 6))
        self.g_next = tk.Label(row3, text="", bg=APP_BG, anchor="w",
                               font=("Segoe UI", 9, "bold"), fg="#7c2d12")
        self.g_next.pack(side="left", fill="x", expand=True)
        self.g_go = tk.Button(row3, text="Go to Next Step", bg=BTN_OK,
                              fg="white", command=self._guide_go)
        self.g_go.pack(side="right")
        self._gmap = {}
        self._g_current = None

    # ---------- System Health Check ----------
    def _open_health(self):
        existing = getattr(self, "_health_win", None)
        if existing is not None:
            try:
                existing.lift()
                return
            except tk.TclError:
                self._health_win = None
        win = tk.Toplevel(self)
        self._health_win = win
        win.title("System Health Check")
        win.geometry("600x430")
        win.configure(bg=APP_BG)
        tk.Label(win, text="System Health Check",
                 font=("Segoe UI", 12, "bold"), fg="white", bg=HEADER,
                 pady=8).pack(fill="x")
        tk.Label(win, text="Every component this system needs, checked "
                           "live. Nothing here changes any record.",
                 bg=APP_BG, fg="#555").pack(fill="x", padx=12, pady=(8, 2))
        self._health_list = tk.Frame(win, bg=APP_BG)
        self._health_list.pack(fill="both", expand=True, padx=12, pady=6)
        self._health_summary = tk.Label(win, text="", bg=APP_BG,
                                        font=("Segoe UI", 10, "bold"),
                                        anchor="w")
        self._health_summary.pack(fill="x", padx=12)
        btns = tk.Frame(win, bg=APP_BG)
        btns.pack(fill="x", padx=12, pady=10)
        tk.Button(btns, text="Run Again", bg=BTN_BG, fg="white",
                  command=self._health_run).pack(side="left")
        tk.Button(btns, text="Close", command=win.destroy).pack(side="right")
        self._health_q = queue.Queue()
        self._health_results = []
        self._health_run()

    def _health_run(self):
        if getattr(self, "_health_win", None) is None:
            return
        for w in self._health_list.winfo_children():
            w.destroy()
        self._health_results = []
        self._health_summary.config(text="Checking...", fg="#555")
        rpc = self.bc_rpc.get().strip() if hasattr(self, "bc_rpc") else ""
        addr = self.bc_contract.get().strip() if hasattr(self, "bc_contract") else ""
        if not addr:
            try:
                for e in voting_db.get_elections():
                    if (config.normalize_mode(e["mode"]) or "") == "sepolia" \
                            and e["contract_address"]:
                        addr = e["contract_address"]
                        break
            except Exception:
                pass
        from services import health_service

        def work():
            try:
                for result in health_service.run_all(
                        rpc_url=rpc or None,
                        contract_address=addr or None):
                    self._health_q.put(result)
            except Exception as exc:
                self._health_q.put(
                    ("Health check", False,
                     f"The check itself failed: {exc}"))
            self._health_q.put(None)

        threading.Thread(target=work, daemon=True).start()
        self._health_poll()

    def _health_poll(self):
        win = getattr(self, "_health_win", None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                self._health_win = None
                return
        except tk.TclError:
            self._health_win = None
            return
        done = False
        while True:
            try:
                item = self._health_q.get_nowait()
            except queue.Empty:
                break
            if item is None:
                done = True
                break
            self._health_results.append(item)
            self._health_add_row(item)
        if done:
            self._health_finish()
        else:
            win.after(120, self._health_poll)

    def _health_add_row(self, item):
        name, ok, detail = item
        row = tk.Frame(self._health_list, bg=APP_BG)
        row.pack(fill="x", pady=3)
        tk.Label(row, text="\u2713" if ok else "\u2717", bg=APP_BG,
                 width=2, fg=BTN_OK if ok else BTN_RED,
                 font=("Segoe UI", 11, "bold")).pack(side="left")
        box = tk.Frame(row, bg=APP_BG)
        box.pack(side="left", fill="x", expand=True)
        tk.Label(box, text=name, bg=APP_BG,
                 font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(box, text=detail, bg=APP_BG, fg="#555", anchor="w",
                 wraplength=520, justify="left").pack(fill="x")

    def _health_finish(self):
        failed = [n for n, ok, _d in self._health_results if not ok]
        total = len(self._health_results)
        if failed:
            self._health_summary.config(
                text=f"{len(failed)} of {total} checks failed: "
                     f"{', '.join(failed)}. Fix the items marked "
                     "\u2717 before the demonstration.",
                fg=BTN_RED)
            try:
                sl.log("Admin", "health_check_failed",
                       "System health check failed: " + ", ".join(failed),
                       status="warn")
            except Exception:
                pass
        else:
            self._health_summary.config(
                text=f"All {total} checks passed. The system is ready.",
                fg=BTN_OK)

    def _guide_election(self):
        key = self.g_sel.get() if hasattr(self, "g_sel") else ""
        return self._gmap.get(key)

    def _refresh_guide(self):
        if not hasattr(self, "g_sel"):
            return
        try:
            elections = voting_db.get_elections()
        except Exception:
            elections = []
        prev = self._guide_election()
        self._gmap = {f"{e['id']} - {e['title']} [{(config.normalize_mode(e['mode']) or 'local')}]": e
                      for e in elections}
        self.g_sel["values"] = list(self._gmap.keys())
        election = None
        if prev is not None:
            for k, e in self._gmap.items():
                if e["id"] == prev["id"]:
                    self.g_sel.set(k); election = e; break
        if election is None and elections:
            # get_elections() returns newest first: default to the
            # most recently created election.
            election = elections[0]
            for k, e in self._gmap.items():
                if e["id"] == election["id"]:
                    self.g_sel.set(k); break
        cand = voters_total = wallets_ready = unrevealed = 0
        if election is not None:
            try:
                cand = len(voting_db.get_candidates(election["id"]))
                if (config.normalize_mode(election["mode"]) or "local") == "sepolia":
                    voters_total = len(voting_db.get_all_voters())
                    with voting_db.get_connection() as conn:
                        wallets_ready = conn.execute(
                            "SELECT COUNT(*) AS n FROM wallets "
                            "WHERE status='registered'").fetchone()["n"]
                    unrevealed = sum(
                        1 for r in lp(election["id"])
                        if r["status"] in ("committed", "reveal_failed"))
            except Exception:
                pass
        steps = guide_steps(election, cand, voters_total, wallets_ready,
                            unrevealed)
        for w in self.g_steps.winfo_children():
            w.destroy()
        self._g_current = None
        for i, s in enumerate(steps):
            if i:
                tk.Label(self.g_steps, text="\u2192", bg=APP_BG,
                         fg="#999").pack(side="left", padx=1)
            mark = {"done": "\u2713", "current": "\u25b6",
                    "todo": "\u2022"}[s["state"]]
            chip = tk.Label(self.g_steps,
                            text=f"{mark} {i + 1}. {s['label']}",
                            font=("Segoe UI", 9,
                                  "bold" if s["state"] == "current" else "normal"),
                            fg={"done": "#1e7f3e", "current": "#7c2d12",
                                "todo": "#888"}[s["state"]],
                            bg="#fde68a" if s["state"] == "current" else APP_BG,
                            padx=5, pady=2)
            chip.pack(side="left", padx=1)
            if s["state"] == "current":
                self._g_current = s
        if self._g_current is None:
            self.g_next.config(text="This election is complete - all steps are done.")
            self.g_go.config(text="Go to Next Step", state="disabled")
        else:
            self.g_next.config(text="Next step: " + self._g_current["hint"])
            self.g_go.config(text="Go to Next Step", state="normal")

    def _guide_go(self):
        s = self._g_current
        election = self._guide_election()
        if s is None or election is None:
            return
        frames = {"elec": self.t_elec, "cand": self.t_cand,
                  "stat": self.t_stat, "bc": self.t_bc, "rev": self.t_rev}
        plain = f"{election['id']} - {election['title']}"
        if s["tab"] == "cand":
            self.c_election.set(plain); self._refresh_candidates()
        elif s["tab"] == "stat":
            self.s_election.set(plain)
        elif s["tab"] == "rev":
            self.rv_sel.set(plain)
        elif s["tab"] == "bc":
            for k, e in self._emap_bc.items():
                if e["id"] == election["id"]:
                    self.bc_sel.set(k); break
            self._bc_load_fields_for_election()
        self.nb.select(frames[s["tab"]])

    def _build_elections_tab(self):
        f=self.t_elec
        top=tk.Frame(f,bg=APP_BG); top.pack(fill="x",padx=10,pady=8)
        tk.Label(top,text="Title:").pack(side="left")
        self.e_title=ttk.Entry(top,width=26); self.e_title.pack(side="left",padx=6)
        tk.Label(top,text="Ballot:").pack(side="left")
        self.e_ballot=ttk.Combobox(top,values=["NA","PA"],state="readonly",width=8)
        self.e_ballot.current(0); self.e_ballot.pack(side="left",padx=6)
        tk.Label(top,text="Mode:").pack(side="left")
        tk.Label(top,text="Sepolia (Blockchain only)",fg="#1e7f3e",font=("Segoe UI",9,"bold")).pack(side="left",padx=6)
        tk.Button(top,text="Create Election",bg=BTN_OK,fg="white",command=self._create_election).pack(side="left",padx=8)
        tk.Button(top,text="Refresh",command=self._refresh_elections).pack(side="left")
        msg_top=tk.Frame(f,bg=APP_BG); msg_top.pack(fill="x",padx=10,pady=4)
        self.e_msg=tk.Label(msg_top,text="",fg=BTN_OK,bg=APP_BG); self.e_msg.pack(side="left")
        self.elec_tree=ttk.Treeview(f,columns=("id","title","status","ballot","mode","contract","create_tx"),show="headings",height=11)
        for ci,(txt,w) in enumerate([("ID",40),("Title",170),("Status",85),("Ballot",55),("Mode",65),("Contract",145),("Create Tx",205)]):
            self.elec_tree.heading(f"#{ci+1}",text=txt); self.elec_tree.column(f"#{ci+1}",width=w)
        self.elec_tree.pack(fill="both",expand=True,padx=10,pady=4)
        self.elec_tree.bind("<<TreeviewSelect>>",self._elec_selected)
        self.elec_msg=tk.Label(f,text="",fg=BTN_OK,bg=APP_BG,anchor="w"); self.elec_msg.pack(fill="x",padx=12)
        # Status bar: shows create tx hash when a Sepolia election is selected.
        self.elec_tx_lbl=tk.Label(f,text="",fg="#555",bg=APP_BG,anchor="w",font=("Segoe UI",8))
        self.elec_tx_lbl.pack(fill="x",padx=12)
    def _refresh_elections(self):
        self.elec_tree.delete(*self.elec_tree.get_children())
        for e in voting_db.get_elections():
            ca=(e["contract_address"] or "")[:28]
            # Show first 12 + last 6 chars of create tx hash for Sepolia elections.
            tx=e["create_tx_hash"] or ""
            tx_disp=tx[:12]+("..."+tx[-6:] if len(tx)>20 else tx) if tx else ""
            self.elec_tree.insert("","end",values=(e["id"],e["title"],e["status"],e["ballot_type"],(config.normalize_mode(e["mode"]) or "local"),ca,tx_disp))
        elections=voting_db.get_elections()
        elist=[f"{e['id']} - {e['title']}" for e in elections]
        # Preserve the admin's current selections across the refresh:
        # capture them before the value lists are replaced.
        _prev_c=self.c_election.get(); _prev_rv=self.rv_sel.get()
        _prev_bc=self.bc_sel.get(); _prev_s=self.s_election.get()
        self.c_election["values"]=elist
        self.rv_sel["values"]=elist
        self.s_election["values"]=elist
        bc_list=[f"{e['id']} - {e['title']} [{(config.normalize_mode(e['mode']) or 'local')}]" for e in elections]
        self.bc_sel["values"]=bc_list
        self._emap={f"{e['id']} - {e['title']}":e for e in elections}
        self._emap_bc={f"{e['id']} - {e['title']} [{(config.normalize_mode(e['mode']) or 'local')}]":e for e in elections}
        if elections:
            for _combo,_prev,_vals in ((self.c_election,_prev_c,elist),(self.rv_sel,_prev_rv,elist),(self.bc_sel,_prev_bc,bc_list),(self.s_election,_prev_s,elist)):
                if _prev in _vals: _combo.set(_prev)
                else: _combo.current(0)
        # Restore BC contract/onchain-id fields for the initially-selected Sepolia election.
        if hasattr(self, "_emap_bc"):
            key = self.bc_sel.get()
            if key in self._emap_bc:
                self._bc_load_fields_for(self._emap_bc[key])
        if hasattr(self,"w_tree"): self._refresh_wallets()
        self._refresh_guide()
    def _elec_selected(self,event=None):
        sel=self.elec_tree.selection()
        if not sel: return
        v=self.elec_tree.item(sel[0])["values"]
        # Fill the form from the DB row fetched by id: treeview values
        # coerce numeric-looking strings, so they are not trusted.
        row=voting_db.get_election(int(v[0]))
        if row is None: return
        self.e_title.delete(0,"end"); self.e_title.insert(0,row["title"])
        self.e_ballot.set(row["ballot_type"])
        # Show full create tx hash + Etherscan link for Sepolia elections.
        tx=row["create_tx_hash"] or ""
        _mode=config.normalize_mode(row["mode"]) or "local"
        if _mode=="sepolia" and tx:
            url=f"https://sepolia.etherscan.io/tx/{tx}"
            self.elec_tx_lbl.config(
                text=f"Create tx: {tx}   https://sepolia.etherscan.io/tx/{tx}",
                fg="#1e7f3e")
        elif _mode=="sepolia":
            self.elec_tx_lbl.config(text="Create tx: pending / not yet on-chain",fg="#b45309")
        else:
            self.elec_tx_lbl.config(text="",fg="#555")
    def _create_election(self):
        title=self.e_title.get().strip(); ballot=self.e_ballot.get()
        # Local elections were removed (2026-10-31): Sepolia only.
        mode="sepolia"
        if not title: self._flash(self.e_msg,False,"Title required."); return
        if mode=="sepolia":
            addr=self.bc_contract.get().strip(); oid=self.bc_onchain_id.get().strip()
            if not addr or not oid:
                self._flash(self.e_msg,False,"Contract address + Onchain ID required for Sepolia."); return
            try: oid=int(oid)
            except: self._flash(self.e_msg,False,"Onchain ID must be an integer."); return
            # Sepolia: the SERVICE creates the election on the contract
            # first (signed by the Admin wallet); the local record (with
            # the create tx hash) is only written after on-chain success.
            # On failure ok=False -> the UI shows the reason, never
            # "Election created". The on-chain create runs on the
            # background thread (see _run_chain) so the window stays
            # responsive while the transaction is mined.
            if self._busy_blocked(self.e_msg): return
            def work():
                return es.create_election(title,ballot,mode,oid,addr)
            def done(res,exc):
                if exc is not None:
                    self._flash(self.e_msg,False,str(exc)); return
                ok,cmsg=res
                self._finish_create(ok,cmsg,mode,addr)
            self._run_chain(work,done,"Create Election",self.e_msg)
        else:
            ok,msg=voting_db.create_election(title,ballot,mode)
            self._finish_create(ok,msg,mode,None)
    def _finish_create(self,ok,msg,mode,addr_val):
        """UI-thread completion of an election create (both modes)."""
        self._flash(self.e_msg,ok,msg)
        if ok:
            self.e_title.delete(0,"end")
            # Persist contract address so it survives restarts.
            if mode=="sepolia" and addr_val:
                cfg = _load_admin_cfg()
                cfg["last_contract_address"] = addr_val
                _save_admin_cfg(cfg)
            self._refresh_elections()

    def _build_candidates_tab(self):
        f=self.t_cand
        top=tk.Frame(f,bg=APP_BG); top.pack(fill="x",padx=10,pady=8)
        tk.Label(top,text="Election:").pack(side="left")
        self.c_election=ttk.Combobox(top,state="readonly",width=44)
        self.c_election.pack(side="left",padx=6)
        tk.Button(top,text="Load",command=self._refresh_candidates).pack(side="left")
        form=tk.LabelFrame(f,text="Candidate Details",bg="#f0f0f0",padx=8,pady=6)
        form.pack(fill="x",padx=10,pady=4)
        self.c_name=ttk.Entry(form,width=28); self.c_party=ttk.Entry(form,width=28)
        self.c_symbol=ttk.Entry(form,width=14); self.c_const=ttk.Entry(form,width=18)
        labels=("Name:","Party:","Symbol:","Constituency:")
        for i,(lab,w) in enumerate(zip(labels,(self.c_name,self.c_party,self.c_symbol,self.c_const))):
            tk.Label(form,text=lab,bg="#f0f0f0").grid(row=i,column=0,padx=4,pady=3,sticky="w")
            w.grid(row=i,column=1,pady=3,sticky="w")
        self.c_photo=ttk.Entry(form,width=28)
        tk.Label(form,text="Photo:",bg="#f0f0f0").grid(row=4,column=0,padx=4,pady=3,sticky="w")
        self.c_photo.grid(row=4,column=1,pady=3,sticky="w")
        tk.Button(form,text="Browse...",command=self._cand_browse_photo).grid(row=4,column=2,padx=4,sticky="w")
        self.c_photo_preview=tk.Label(form,text="No Photo",bg="#f0f0f0",fg="#777")
        self.c_photo_preview.grid(row=4,column=3,padx=6,sticky="w")
        self.c_symbol_img=ttk.Entry(form,width=28)
        tk.Label(form,text="Symbol Image:",bg="#f0f0f0").grid(row=5,column=0,padx=4,pady=3,sticky="w")
        self.c_symbol_img.grid(row=5,column=1,pady=3,sticky="w")
        tk.Button(form,text="Browse...",command=self._cand_browse_symbol).grid(row=5,column=2,padx=4,sticky="w")
        self.c_symbol_preview=tk.Label(form,text="No Symbol",bg="#f0f0f0",fg="#777")
        self.c_symbol_preview.grid(row=5,column=3,padx=6,sticky="w")
        btns=tk.Frame(form,bg="#f0f0f0"); btns.grid(row=6,column=0,columnspan=3,pady=6)
        tk.Button(btns,text="Add",bg=BTN_OK,fg="white",command=self._add_candidate).pack(side="left",padx=4)
        tk.Button(btns,text="Update Selected",bg=BTN_BG,fg="white",command=self._update_candidate).pack(side="left",padx=4)
        tk.Button(btns,text="Remove Selected",bg=BTN_RED,fg="white",command=self._delete_candidate).pack(side="left",padx=4)
        tk.Button(btns,text="Clear",command=self._clear_candidate).pack(side="left",padx=4)
        self.c_tree=ttk.Treeview(f,columns=("id","election","name","party","symbol","const"),show="headings",height=10)
        for ci,(txt,w) in enumerate([("ID",40),("Election",210),("Name",150),("Party",140),("Symbol",80),("Const",100)]):
            self.c_tree.heading(f"#{ci+1}",text=txt); self.c_tree.column(f"#{ci+1}",width=w)
        self.c_tree.pack(fill="both",expand=True,padx=10,pady=4)
        self.c_tree.bind("<<TreeviewSelect>>",self._on_candidate_select)
        # Auto-load candidates whenever the election selection changes.
        self.c_election.bind("<<ComboboxSelected>>", lambda _: self._refresh_candidates())
        self.cand_msg=tk.Label(f,text="",fg=BTN_OK,bg=APP_BG,anchor="w"); self.cand_msg.pack(fill="x",padx=12)
        # Load candidates for the initially-selected election.
        self.after(100, self._refresh_candidates)
    def _refresh_candidates(self):
        self.c_tree.delete(*self.c_tree.get_children())
        key = self.c_election.get().strip()
        # KeyError guard + auto eid fallback (prevents crash after restart).
        if key not in self._emap:
            if self._emap:
                key = next(iter(self._emap))
            else:
                return
        eid = self._emap[key]["id"]
        if not eid:
            return
        # Direct SQL query by election_id (avoids get_candidates parameter confusion).
        with voting_db.get_connection() as conn:
            rows = conn.execute(
                "SELECT id, election_id, name, party, symbol, constituency "
                "FROM candidates WHERE election_id=? ORDER BY id", (eid,)
            ).fetchall()
        etitle = next((e["title"] for e in voting_db.get_elections()
                       if e["id"] == eid), "")
        for c in rows:
            self.c_tree.insert("", "end",
                               values=(c["id"], etitle, c["name"],
                                       c["party"], c["symbol"], c["constituency"]))
        self._refresh_guide()
    def _on_candidate_select(self,event=None):
        sel=self.c_tree.selection()
        if not sel: return
        v=self.c_tree.item(sel[0])["values"]
        # Fill the form from the DB row fetched by id: treeview values
        # coerce numeric-looking strings, so they are not trusted.
        with voting_db.get_connection() as conn:
            row=conn.execute("SELECT name, party, symbol, constituency, photo_path, symbol_path FROM candidates WHERE id=?", (int(v[0]),)).fetchone()
        if row is None: return
        self.c_name.delete(0,"end"); self.c_name.insert(0,row["name"])
        self.c_party.delete(0,"end"); self.c_party.insert(0,row["party"])
        self.c_symbol.delete(0,"end"); self.c_symbol.insert(0,row["symbol"])
        self.c_const.delete(0,"end"); self.c_const.insert(0,row["constituency"])
        import os as _os
        _stored=(row["photo_path"] or "")
        self.c_photo.delete(0,"end")
        if _stored:
            self.c_photo.insert(0,_stored)
            self._cand_show_preview(_os.path.join(config.CANDIDATE_PHOTOS_DIR,_stored))
        else:
            try: self.c_photo_preview.config(image="",text="No Photo")
            except Exception: pass
        _sym=(row["symbol_path"] or "")
        self.c_symbol_img.delete(0,"end")
        if _sym:
            self.c_symbol_img.insert(0,_sym)
            self._cand_show_preview(_os.path.join(config.CANDIDATE_PHOTOS_DIR,_sym), self.c_symbol_preview)
        else:
            try: self.c_symbol_preview.config(image="",text="No Symbol")
            except Exception: pass
    def _cand_browse_photo(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Select Candidate Photo",
            filetypes=[("Image files", "*.jpg *.jpeg *.png *.bmp"),
                       ("All files", "*.*")])
        if path:
            self.c_photo.delete(0, "end")
            self.c_photo.insert(0, path)
            self._cand_show_preview(path)

    def _cand_show_preview(self, path, label=None):
        """Small preview next to a photo field (best effort)."""
        try:
            import base64

            import cv2
            img = cv2.imread(path)
            if img is None:
                return
            img = cv2.resize(img, (44, 52))
            ok, buf = cv2.imencode(".png", img)
            if not ok:
                return
            photo = tk.PhotoImage(
                data=base64.b64encode(buf.tobytes()).decode("ascii"))
            target = label if label is not None else self.c_photo_preview
            target._img_ref = photo
            self._cand_photo_img = photo
            target.config(image=photo, text="")
        except Exception:
            pass

    def _cand_store_photo(self, cid):
        """Copy the Photo field's file into data/candidate_photos as
        candidate_<id>.<ext> and record it on the candidate row.

        Returns the stored file name ('' when the candidate has no
        photo). Raises ValueError with a plain message when a chosen
        file cannot be used. An empty or unchanged field keeps the
        photo already stored."""
        import os
        import shutil
        src = self.c_photo.get().strip()
        with voting_db.get_connection() as conn:
            row = conn.execute(
                "SELECT photo_path FROM candidates WHERE id=?",
                (cid,)).fetchone()
        current = (row["photo_path"] or "") if row else ""
        if not src or src == current:
            return current
        if not os.path.isfile(src):
            raise ValueError(
                f"The photo file could not be found: {src}")
        os.makedirs(config.CANDIDATE_PHOTOS_DIR, exist_ok=True)
        ext = os.path.splitext(src)[1].lower() or ".jpg"
        stored = f"candidate_{cid}{ext}"
        dest = os.path.join(config.CANDIDATE_PHOTOS_DIR, stored)
        if os.path.abspath(src) != os.path.abspath(dest):
            shutil.copyfile(src, dest)
        voting_db.set_candidate_photo(cid, stored)
        if current and current != stored:
            try:
                os.remove(os.path.join(config.CANDIDATE_PHOTOS_DIR,
                                       current))
            except OSError:
                pass
        return stored

    def _cand_browse_symbol(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Select Party Symbol Image",
            filetypes=[("Image files", "*.jpg *.jpeg *.png *.bmp"),
                       ("All files", "*.*")])
        if path:
            self.c_symbol_img.delete(0, "end")
            self.c_symbol_img.insert(0, path)
            self._cand_show_preview(path, self.c_symbol_preview)

    def _cand_store_symbol(self, cid):
        """Copy the Symbol Image field's file into
        data/candidate_photos as symbol_<id>.<ext> and record it.
        Same rules as _cand_store_photo."""
        import os
        import shutil
        src = self.c_symbol_img.get().strip()
        with voting_db.get_connection() as conn:
            row = conn.execute(
                "SELECT symbol_path FROM candidates WHERE id=?",
                (cid,)).fetchone()
        current = (row["symbol_path"] or "") if row else ""
        if not src or src == current:
            return current
        if not os.path.isfile(src):
            raise ValueError(
                f"The symbol image file could not be found: {src}")
        os.makedirs(config.CANDIDATE_PHOTOS_DIR, exist_ok=True)
        ext = os.path.splitext(src)[1].lower() or ".png"
        stored = f"symbol_{cid}{ext}"
        dest = os.path.join(config.CANDIDATE_PHOTOS_DIR, stored)
        if os.path.abspath(src) != os.path.abspath(dest):
            shutil.copyfile(src, dest)
        voting_db.set_candidate_symbol(cid, stored)
        if current and current != stored:
            try:
                os.remove(os.path.join(config.CANDIDATE_PHOTOS_DIR,
                                       current))
            except OSError:
                pass
        return stored

    def _add_candidate(self):
        key=self.c_election.get()
        if key not in self._emap:
            self._flash(self.cand_msg,False,"Select an election first."); return
        e=self._emap[key]
        eid=e["id"]
        mode=config.normalize_mode(e["mode"] or "")
        name=self.c_name.get().strip()
        party=self.c_party.get().strip()
        symbol=self.c_symbol.get().strip()
        constituency=self.c_const.get().strip()
        if not name or not party:
            self._flash(self.cand_msg,False,"Name and party are required."); return
        if not symbol or not constituency:
            self._flash(self.cand_msg,False,
                        "Symbol (text) and constituency are required - "
                        "a candidate without a constituency can never "
                        "be matched to a voter."); return
        if not self.c_photo.get().strip() or not self.c_symbol_img.get().strip():
            self._flash(self.cand_msg,False,
                        "A candidate photo AND a party symbol image are "
                        "both required. Please choose both files before "
                        "saving."); return
        if mode=="sepolia" and self._busy_blocked(self.cand_msg): return

        # --- Local DB insert first ---
        ok,msg=voting_db.add_candidate(eid,name,party,symbol,constituency)
        if not ok:
            self._flash(self.cand_msg,False,msg); return

        # Get the just-added candidate's local ID for rollback
        with voting_db.get_connection() as conn:
            rows=conn.execute(
                "SELECT id FROM candidates WHERE election_id=? "
                "ORDER BY id DESC LIMIT 1",(eid,)).fetchall()
        cid=rows[0]["id"] if rows else None

        # The photo file name that will go on-chain as photoRef is
        # deterministic (candidate_<id>.<ext>), so it can be computed
        # now WITHOUT copying any file: the chosen photo/symbol files
        # are copied into data/candidate_photos only AFTER the chain
        # call succeeds, so a failed call never leaves orphan files
        # behind or replaces stored files early.
        photo_name=""
        _photo_src=self.c_photo.get().strip()
        _symbol_src=self.c_symbol_img.get().strip()
        if cid and _photo_src:
            if not os.path.isfile(_photo_src):
                voting_db.delete_candidate(cid)
                self._flash(self.cand_msg,False,
                            f"The photo file could not be found: {_photo_src}")
                self._refresh_candidates(); return
            photo_name=f"candidate_{cid}{os.path.splitext(_photo_src)[1].lower() or '.jpg'}"
        if cid and _symbol_src:
            if not os.path.isfile(_symbol_src):
                voting_db.delete_candidate(cid)
                self._flash(self.cand_msg,False,
                            f"The symbol image file could not be found: {_symbol_src}")
                self._refresh_candidates(); return

        # --- Sepolia path: also call the contract (background thread) ---
        if mode=="sepolia":
            if self._svc is None:
                self._flash(self.bc_msg,False,"Not connected. Click Connect first.")
                if cid: voting_db.delete_candidate(cid)
                self._flash(self.cand_msg,False,
                            "Cannot connect to Sepolia. "
                            "Candidate added locally but NOT on-chain. "
                            "Connect and retry after removing this candidate.")
                self._refresh_candidates(); return
            svc=self._svc
            ballot_type=(e["ballot_type"] or "NA")
            def work():
                err=svc.connect_or_none()
                if err: return ("conn",err)
                # Chain state BEFORE the call, so a reported failure
                # can be checked against the chain itself (below).
                count_before=es.get_onchain_candidate_count(svc,e)
                ok2,msg2,cand_tx=es.add_candidate_onchain(
                    svc,e,name,party,symbol,constituency,
                    ballot_type,
                    candidate_id=cid, photo_ref=photo_name or "")
                if ok2: return ("chain",True,msg2,cand_tx)
                # A reported failure can be AMBIGUOUS (e.g. the
                # receipt wait timed out after the transaction was
                # broadcast): the candidate may actually be on-chain.
                # Only the chain can prove absence - if the count did
                # not grow and both reads worked, the failure is
                # definitive; if the count grew, the candidate landed
                # despite the report; anything else stays uncertain
                # and the local row must NOT be deleted on that
                # basis alone.
                count_after=es.get_onchain_candidate_count(svc,e)
                if (count_before is not None and count_after is not None
                        and count_after<=count_before):
                    return ("chain",False,msg2,"")
                if (count_before is not None and count_after is not None
                        and count_after>count_before):
                    return ("landed",msg2)
                return ("uncertain",msg2)
            def _store_files():
                # Chain success (or a kept uncertain row): now copy
                # the chosen photo/symbol files into place.
                if cid and self.c_photo.get().strip():
                    self._cand_store_photo(cid)
                if cid and self.c_symbol_img.get().strip():
                    self._cand_store_symbol(cid)
            def done(res,exc):
                if exc is not None:
                    # The background call itself failed before any
                    # verdict: the outcome is unknown, so keep the
                    # local row (and store its files) for verification
                    # instead of deleting it.
                    try: _store_files()
                    except ValueError: pass
                    self._flash(self.cand_msg,False,
                                "Outcome uncertain - verify on-chain "
                                f"before retrying. ({exc})")
                    self._refresh_candidates(); return
                if res[0]=="uncertain":
                    try: _store_files()
                    except ValueError: pass
                    sl.log("Blockchain","add_candidate_uncertain",
                           f"Candidate {cid}: on-chain outcome uncertain after: {res[1]}",
                           status="warn")
                    self._flash(self.cand_msg,False,
                                "Outcome uncertain - verify on-chain "
                                "before retrying. The candidate was "
                                "kept locally; do not add it again "
                                "until the chain has been checked.")
                    self._refresh_candidates(); return
                if res[0]=="landed":
                    try: _store_files()
                    except ValueError as exc2:
                        self._flash(self.cand_msg,False,str(exc2))
                        self._refresh_candidates(); return
                    self._flash(self.cand_msg,True,
                                "Candidate confirmed on-chain (the "
                                "chain state shows it landed despite "
                                "an uncertain response).")
                    self._clear_candidate()
                    self._refresh_candidates(); return
                if res[0]=="conn":
                    self._flash(self.bc_msg,False,f"Cannot reach contract: {res[1]}")
                    sl.log("Blockchain","rpc_failure",res[1],status="error")
                    if cid: voting_db.delete_candidate(cid)
                    self._flash(self.cand_msg,False,
                                "Cannot connect to Sepolia. "
                                "Candidate added locally but NOT on-chain. "
                                "Connect and retry after removing this candidate.")
                    self._refresh_candidates(); return
                ok2,msg2,cand_tx=res[1],res[2],res[3]
                if ok2:
                    try: _store_files()
                    except ValueError as exc2:
                        self._flash(self.cand_msg,False,
                                    "Candidate added on-chain, but "
                                    f"storing its files failed: {exc2}")
                        self._refresh_candidates(); return
                    if cid and cand_tx:
                        voting_db.add_candidate_txhash(cid,cand_tx)
                    self._flash(self.cand_msg,True,msg2)
                else:
                    # Definitive contract failure (the chain proved
                    # the candidate absent) - roll back local insert.
                    # No photo/symbol files were written yet, so
                    # there is nothing else to clean up.
                    if cid: voting_db.delete_candidate(cid)
                    self._flash(self.cand_msg,False,f"Contract rejected: {msg2}")
                    self._refresh_candidates(); return
                self._clear_candidate()
                self._refresh_candidates()
            self._run_chain(work,done,"Add Candidate",self.cand_msg)
            return
        else:
            # Local path: no chain call, so store the files now.
            if cid:
                try:
                    if self.c_photo.get().strip():
                        self._cand_store_photo(cid)
                    if self.c_symbol_img.get().strip():
                        self._cand_store_symbol(cid)
                except ValueError as exc:
                    voting_db.delete_candidate(cid)
                    self._flash(self.cand_msg,False,str(exc))
                    self._refresh_candidates(); return
            self._flash(self.cand_msg,True,"Candidate added (local only).")

        self._clear_candidate()
        self._refresh_candidates()
    def _candidate_election(self,cid):
        """The election record owning candidate cid (or None)."""
        with voting_db.get_connection() as conn:
            row=conn.execute(
                "SELECT election_id FROM candidates WHERE id=?",
                (cid,)).fetchone()
        return voting_db.get_election(row["election_id"]) if row else None
    def _update_candidate(self):
        sel=self.c_tree.selection()
        if not sel: self._flash(self.cand_msg,False,"Select a candidate first."); return
        cid=self.c_tree.item(sel[0])["values"][0]
        name=self.c_name.get(); party=self.c_party.get()
        symbol=self.c_symbol.get(); const=self.c_const.get()
        if not name.strip() or not party.strip():
            self._flash(self.cand_msg,False,"Name and party are required."); return
        if not symbol.strip() or not const.strip():
            self._flash(self.cand_msg,False,
                        "Symbol (text) and constituency are required - "
                        "a candidate without a constituency can never "
                        "be matched to a voter."); return
        e=self._candidate_election(cid)
        mode=config.normalize_mode(e["mode"] or "") if e else ""
        # The photoRef for a possible on-chain call is computed
        # WITHOUT copying any file: the stored name is deterministic
        # (candidate_<id>.<ext>). Files are copied into
        # data/candidate_photos only after the edit succeeds (for
        # Sepolia: after the chain confirms), mirroring the add flow,
        # so a failed edit never replaces the stored files early.
        with voting_db.get_connection() as conn:
            _prow=conn.execute("SELECT photo_path FROM candidates WHERE id=?",(cid,)).fetchone()
        _cur_photo=(_prow["photo_path"] or "") if _prow else ""
        _photo_src=self.c_photo.get().strip()
        if _photo_src and _photo_src!=_cur_photo:
            photo_name=f"candidate_{cid}{os.path.splitext(_photo_src)[1].lower() or '.jpg'}"
        else:
            photo_name=_cur_photo
        if mode!="sepolia":
            # Local path: no chain call, so store the files now.
            if _photo_src:
                try:
                    photo_name=self._cand_store_photo(cid)
                except ValueError as exc:
                    self._flash(self.cand_msg,False,str(exc)); self._refresh_candidates(); return
            if self.c_symbol_img.get().strip():
                try:
                    self._cand_store_symbol(cid)
                except ValueError as exc:
                    self._flash(self.cand_msg,False,str(exc)); self._refresh_candidates(); return
        if mode=="sepolia":
            # Audit fix: edits sync on-chain during Setup - they are
            # no longer local-only.
            if self._svc is None:
                self._flash(self.cand_msg,False,"Not connected. Click Connect first."); return
            if self._busy_blocked(self.cand_msg): return
            svc=self._svc
            def work():
                err=svc.connect_or_none()
                if err: return ("conn",err)
                ok2,msg2,tx2=es.edit_candidate_onchain(
                    svc,e,cid,name,party,symbol,const,
                    (e["ballot_type"] or "NA"),photo_ref=photo_name or "")
                return ("chain",ok2,msg2,tx2)
            def done(res,exc):
                if exc is not None:
                    # Unknown outcome: the local row was NOT changed
                    # and no files were written - verify on-chain
                    # before retrying.
                    self._flash(self.cand_msg,False,
                                "Outcome uncertain - verify on-chain "
                                f"before retrying. ({exc})"); return
                if res[0]=="conn":
                    self._flash(self.cand_msg,False,f"Cannot reach contract: {res[1]}"); return
                ok2,msg2=res[1],res[2]
                if ok2:
                    ok3,msg3=voting_db.update_candidate(cid,name,party,symbol,const)
                    if ok3:
                        # Chain confirmed: now copy any newly chosen
                        # photo/symbol files into place.
                        try:
                            if self.c_photo.get().strip():
                                self._cand_store_photo(cid)
                            if self.c_symbol_img.get().strip():
                                self._cand_store_symbol(cid)
                        except ValueError as exc2:
                            self._flash(self.cand_msg,False,
                                        "Candidate updated on-chain, "
                                        "but storing its files failed: "
                                        f"{exc2}")
                            self._refresh_candidates(); return
                    self._flash(self.cand_msg,ok3,msg3 if ok3 else msg2)
                elif msg2.startswith("Contract rejected:") and "reverted" not in msg2.lower():
                    # Not a proven revert (e.g. a receipt timeout
                    # after broadcast): the edit may have landed
                    # on-chain. The local row is left unchanged -
                    # verify on-chain before retrying.
                    sl.log("Blockchain","edit_candidate_uncertain",
                           f"Candidate {cid}: on-chain outcome uncertain after: {msg2}",
                           status="warn")
                    self._flash(self.cand_msg,False,
                                "Outcome uncertain - verify on-chain "
                                "before retrying. The local record "
                                "was left unchanged.")
                else:
                    self._flash(self.cand_msg,False,msg2)
                self._refresh_candidates()
            self._run_chain(work,done,"Edit Candidate",self.cand_msg)
            return
        ok,msg=voting_db.update_candidate(cid,name,party,symbol,const)
        self._flash(self.cand_msg,ok,msg); self._refresh_candidates()
    def _delete_candidate(self):
        sel=self.c_tree.selection()
        if not (sel and msg.askyesno("Confirm","Remove this candidate?")):
            return
        cid=self.c_tree.item(sel[0])["values"][0]
        e=self._candidate_election(cid)
        mode=config.normalize_mode(e["mode"] or "") if e else ""
        if mode=="sepolia":
            # Audit fix: removals sync on-chain during Setup - the
            # local row is deleted only after the contract confirms.
            if self._svc is None:
                self._flash(self.cand_msg,False,"Not connected. Click Connect first."); return
            if self._busy_blocked(self.cand_msg): return
            svc=self._svc
            def work():
                err=svc.connect_or_none()
                if err: return ("conn",err)
                ok2,msg2,tx2=es.remove_candidate_onchain(svc,e,cid)
                return ("chain",ok2,msg2,tx2)
            def done(res,exc):
                if exc is not None:
                    self._flash(self.cand_msg,False,str(exc)); return
                if res[0]=="conn":
                    self._flash(self.cand_msg,False,f"Cannot reach contract: {res[1]}"); return
                ok2,msg2=res[1],res[2]
                if ok2:
                    ok3,msg3=voting_db.delete_candidate(cid)
                    self._flash(self.cand_msg,ok3,msg3)
                    if ok3: self._clear_candidate()
                else:
                    self._flash(self.cand_msg,False,msg2)
                self._refresh_candidates()
            self._run_chain(work,done,"Remove Candidate",self.cand_msg)
            return
        ok,msg=voting_db.delete_candidate(cid)
        self._flash(self.cand_msg,ok,msg); self._clear_candidate(); self._refresh_candidates()
    def _clear_candidate(self):
        for w in (self.c_name,self.c_party,self.c_symbol,self.c_const,self.c_photo,self.c_symbol_img): w.delete(0,"end")
        try: self.c_photo_preview.config(image="",text="No Photo")
        except Exception: pass
        try: self.c_symbol_preview.config(image="",text="No Symbol")
        except Exception: pass

    def _build_stats_tab(self):
        f=self.t_stat
        top=tk.Frame(f,bg=APP_BG); top.pack(fill="x",padx=10,pady=8)
        tk.Label(top,text="Election:").pack(side="left")
        self.s_election=ttk.Combobox(top,state="readonly",width=40)
        self.s_election.pack(side="left",padx=6)
        tk.Button(top,text="Show Results",bg=BTN_BG,fg="white",command=self.show_results).pack(side="left",padx=4)
        self.r_tree=ttk.Treeview(f,columns=("cand","party","symbol","const","votes"),show="headings",height=10)
        for ci,(txt,w) in enumerate([("Candidate",200),("Party",160),("Symbol",90),("Const",100),("Votes",80)]):
            self.r_tree.heading(f"#{ci+1}",text=txt); self.r_tree.column(f"#{ci+1}",width=w)
        self.r_tree.pack(fill="both",expand=True,padx=10,pady=6)
        self.summary=tk.Label(f,text="",bg=APP_BG,anchor="w",font=("Segoe UI",10,"bold"))
        self.summary.pack(fill="x",padx=12,pady=2)
        self.ledger_label=tk.Label(f,text="",bg=APP_BG,fg=BTN_OK,font=("Segoe UI",10,"bold"),anchor="w",wraplength=900)
        self.ledger_label.pack(fill="x",padx=12,pady=2)
    def _stats_election_id(self):
        key=self.s_election.get()
        if key not in self._emap: return None
        return self._emap[key]["id"]
    def show_results(self):
        eid=self._stats_election_id()
        if not eid: msg.showwarning("No selection","Select an election in the dropdown."); return
        self.r_tree.delete(*self.r_tree.get_children())
        ok,res=rs.results_for_election(eid)
        if not ok:
            msg.showerror("Results unavailable",str(res)); self.summary.config(text=""); return
        for row in res["rows"]: self.r_tree.insert("","end",values=row)
        st=es.election_stats(eid)
        note=" (still open - final results publish after closing)" if not res["closed"] else ""
        ver="Results: VERIFIED." if res["verified"] else "Results: UNVERIFIED."
        self.summary.config(text=(f"Total votes: {res['total']}   Eligible: {st['eligible']}   "
                                  f"Turnout: {st['turnout_percent']}%   {res['tx_status_note']}{note}"))
        self.ledger_label.config(text=ver,fg=BTN_OK if res["verified"] else BTN_RED)
    def _build_blockchain_tab(self):
        f=self.t_bc
        top=tk.Frame(f,bg=APP_BG); top.pack(fill="x",padx=10,pady=6)
        tk.Label(top,text="RPC URL:").pack(side="left")
        self.bc_rpc=ttk.Entry(top,width=40); self.bc_rpc.pack(side="left",padx=4)
        self.bc_rpc.insert(0,os.environ.get("SEPOLIA_RPC_URL",config.SEPOLIA_RPC_URL))
        tk.Button(top,text="Connect",bg=BTN_OK,fg="white",command=self._connect_blockchain).pack(side="left",padx=4)
        self.bc_status=tk.Label(f,text="Sepolia: not connected",fg="#555",bg=APP_BG,anchor="w")
        self.bc_status.pack(fill="x",padx=12,pady=2)
        chainrow=tk.Frame(f,bg=APP_BG); chainrow.pack(fill="x",padx=10,pady=2)
        self.bc_chain=tk.Label(chainrow,text="Live on-chain: (connect first)",fg="#555",bg=APP_BG,anchor="w",font=("Segoe UI",9,"bold"))
        self.bc_chain.pack(side="left")
        tk.Button(chainrow,text="Refresh Chain",command=self._refresh_chain_status).pack(side="left",padx=6)
        row2=tk.Frame(f,bg=APP_BG); row2.pack(fill="x",padx=10,pady=4)
        tk.Label(row2,text="Election:").pack(side="left")
        self.bc_sel=ttk.Combobox(row2,state="readonly",width=40); self.bc_sel.pack(side="left",padx=4)
        self.bc_sel.bind("<<ComboboxSelected>>", lambda _: self._bc_load_fields_for_election())
        self._phase_btns=[tk.Button(row2,text="Start Voting",command=self._phase_voting),
                        tk.Button(row2,text="Stop -> Reveal",command=self._phase_reveal),
                        tk.Button(row2,text="Finalize -> Closed",command=self._phase_closed),
                        tk.Button(row2,text="Verify Contract",command=self._verify_contract)]
        for b in self._phase_btns: b.pack(side="left",padx=3)
        tk.Button(row2,text="Publish Results",command=self._publish_results).pack(side="left",padx=3)
        row3=tk.Frame(f,bg=APP_BG); row3.pack(fill="x",padx=10,pady=4)
        tk.Label(row3,text="Contract Addr:").pack(side="left")
        self.bc_contract=ttk.Entry(row3,width=40); self.bc_contract.pack(side="left",padx=4)
        # Restore last-used contract address from persistent config.
        cfg = _load_admin_cfg()
        if cfg.get("last_contract_address"):
            self.bc_contract.insert(0, cfg["last_contract_address"])
        tk.Label(row3,text="Onchain ID:").pack(side="left")
        self.bc_onchain_id=ttk.Entry(row3,width=6); self.bc_onchain_id.pack(side="left",padx=4)
        tk.Label(f,text="Sepolia deploy: python scripts/deploy_contract.py -> paste the address above",
                 fg="#666",bg=APP_BG,anchor="w").pack(fill="x",padx=12,pady=2)
        tk.Label(f,text="Voter Wallets (public addresses only; private keys encrypted at rest)",
                 bg=APP_BG,font=("Segoe UI",9,"bold"),anchor="w").pack(fill="x",padx=12,pady=(6,0))
        self.w_tree=ttk.Treeview(f,columns=("id","voter","const","address","status"),show="headings",height=7)
        for ci,(txt,w) in enumerate([("Wallet ID",70),("Voter",50),("Const",70),("Address",330),("Status",110)]):
            self.w_tree.heading(f"#{ci+1}",text=txt); self.w_tree.column(f"#{ci+1}",width=w)
        self.w_tree.pack(fill="both",expand=True,padx=10,pady=4)
        brow=tk.Frame(f,bg=APP_BG); brow.pack(fill="x",padx=10,pady=4)
        tk.Button(brow,text="Provision Wallets for Voters",bg=BTN_OK,fg="white",command=self._provision_wallets).pack(side="left",padx=4)
        tk.Button(brow,text="Refresh",command=self._refresh_wallets).pack(side="left")
        self.bc_msg=tk.Label(f,text="",fg=BTN_OK,bg=APP_BG,anchor="w",wraplength=980)
        self.bc_msg.pack(fill="x",padx=12,pady=2)
    def _selected_sepolia_election(self):
        key=self.bc_sel.get()
        if key in self._emap_bc:
            e = self._emap_bc[key]
            self._bc_load_fields_for(e)
            return e
        return None

    def _bc_load_fields_for(self, election):
        """Load contract_address + onchain_id for a Sepolia election (called
        when the election is already selected from the Elections tab)."""
        addr = election["contract_address"] or ""
        oid  = election["onchain_id"] or ""
        if addr and self.bc_contract.get().strip() != addr:
            self.bc_contract.delete(0, "end")
            self.bc_contract.insert(0, addr)
        if oid and self.bc_onchain_id.get().strip() != str(oid):
            self.bc_onchain_id.delete(0, "end")
            self.bc_onchain_id.insert(0, str(oid))

    def _bc_load_fields_for_election(self):
        """Called from the BC tab's <<ComboboxSelected>> binding: loads the
        contract address + onchain ID for whichever Sepolia election is
        currently selected in the BC dropdown. Persists across restarts
        (data is in elections table + data/admin_config.json)."""
        key = self.bc_sel.get()
        if key in self._emap_bc:
            e = self._emap_bc[key]
            if config.normalize_mode(e["mode"] or "") == "sepolia":
                self._bc_load_fields_for(e)
            else:
                # Local election: clear stale BC fields
                if self.bc_contract.get().strip():
                    self.bc_contract.delete(0, "end")
                if self.bc_onchain_id.get().strip():
                    self.bc_onchain_id.delete(0, "end")
    def _connect_blockchain(self):
        if self._busy_blocked(self.bc_msg): return
        rpc=self.bc_rpc.get().strip() or None
        def work():
            from web3_service import Web3Service
            svc=Web3Service(rpc_url=rpc)
            err=svc.connect_or_none()
            if err: raise RuntimeError(err)
            chain=svc.w3.eth.chain_id
            if chain!=11155111:
                raise RuntimeError(f"Wrong chain: {chain}. Expected Sepolia (11155111).")
            return svc,chain
        def done(res,exc):
            if exc is not None:
                self._flash(self.bc_msg,False,str(exc))
                sl.log("Blockchain","connect_failed",str(exc),status="error")
                return
            svc,chain=res
            self._svc=svc
            es.set_web3_service(svc)
            self.bc_status.config(text=f"Connected to Sepolia. Chain ID {chain} validated.",fg=BTN_OK)
            self._refresh_chain_status()
            self._flash(self.bc_msg,True,"Connected. Chain ID validated. Web3Service injected globally.")
            sl.log("Blockchain","connected",f"Admin connected to Sepolia chain {chain}.",status="ok")
        self._run_chain(work,done,"Connect",self.bc_msg)
    def _require_svc(self):
        if self._svc is None:
            self._flash(self.bc_msg,False,"Not connected. Click Connect first.")
            return None
        err=self._svc.connect_or_none()
        if err:
            self._flash(self.bc_msg,False,f"Cannot reach contract: {err}")
            sl.log("Blockchain","rpc_failure",err,status="error")
            return None
        return self._svc

    def _phase_voting(self): self._bc_phase("start")
    def _phase_reveal(self): self._bc_phase("stop")
    def _phase_closed(self): self._bc_phase("final")

    def _publish_results(self):
        e = self._selected_sepolia_election()
        if not e:
            msg.showwarning("No election", "Select a Sepolia election in the dropdown.")
            return
        if e["status"] != "closed":
            self._flash(self.bc_msg, False,
                        "Results can be published only after the election is closed (Finalize -> Closed).")
            return
        try:
            already = bool(e["results_published"])
        except Exception:
            already = False
        if already:
            self._flash(self.bc_msg, False,
                        "Results for this election are already published.")
            return
        ok, m = voting_db.set_results_published(e["id"])
        if not ok:
            self._flash(self.bc_msg, False, m)
            return
        sl.log("Admin", "results_published",
               f"Results published for election {e['id']} ({e['title']}).")
        self._flash(self.bc_msg, True,
                    "Results published. They are now visible on the voter website.")
        self._refresh_elections()
        self._refresh_guide()
    def _bc_phase(self,which):
        e=self._selected_sepolia_election()
        if not e: msg.showwarning("No election","Select a Sepolia election in the dropdown."); return
        if config.normalize_mode(e["mode"])!="sepolia":
            self._flash(self.bc_msg,False,"Local elections have been removed - only Sepolia (blockchain) elections can be run."); return
        if self._svc is None:
            self._flash(self.bc_msg,False,"Not connected. Click Connect first."); return
        if self._busy_blocked(self.bc_msg): return

        # PRE-FLIGHT (UI thread, before any transaction): Finalize is
        # irreversible for reveals - once the election is Closed,
        # committed votes can never be revealed or counted (seen live
        # 2026-10-31 on election 8: Finalize was clicked before Reveal
        # & Count, the reveal reverted with "not reveal phase" and the
        # vote stayed uncounted forever). Warn while there is still
        # time to reveal first.
        _force_final=False
        if which in ("final","finalize"):
            from services import reveal_service as _rs
            _unrevealed=[r for r in _rs.list_pending(e["id"])
                         if r["status"] in ("committed","reveal_failed")]
            if _unrevealed:
                _proceed=msg.askyesno(
                    "Votes not revealed yet",
                    f"{len(_unrevealed)} vote(s) in this election are "
                    "committed on-chain but NOT yet revealed/counted.\n\n"
                    "If you Finalize (Close) now, they can NEVER be "
                    "revealed and will not appear in the results.\n\n"
                    "Recommended: Cancel, run Reveal & Count first, "
                    "then Finalize.\n\n"
                    "Finalize anyway?")
                if not _proceed: return
                # The admin's explicit confirmation IS the override:
                # it is passed to the service as force=True. Without
                # this dialog's Yes, the service blocks Finalize.
                _force_final=True
        svc=self._svc
        fid=e["id"]
        def work():
            err=svc.connect_or_none()
            if err: return ("conn",err)
            # PRE-FLIGHT: before Start Voting, check the on-chain
            # candidate count (single RPC read, on the worker thread).
            if which=="start":
                count=es.get_onchain_candidate_count(svc,e)
                if count is not None and count==0:
                    return ("nocand",None)
            if which=="start": ok,m=es.start_election(fid)
            elif which=="stop": ok,m=es.stop_election(fid)
            else: ok,m=es.finalize_sepolia(fid,force=_force_final)
            return ("done",ok,m)
        def done(res,exc):
            if exc is not None:
                self._flash(self.bc_msg,False,str(exc)); return
            if res[0]=="conn":
                self._flash(self.bc_msg,False,f"Cannot reach contract: {res[1]}")
                sl.log("Blockchain","rpc_failure",res[1],status="error")
                return
            if res[0]=="nocand":
                self._flash(self.bc_msg,False,
                            "No candidates on-chain for this election yet. "
                            "Add candidates first.")
                return
            ok,m=res[1],res[2]
            self._flash(self.bc_msg,ok,m)
            if ok: self._refresh_elections()
            self._refresh_chain_status()
        self._run_chain(work,done,{"start":"Start Voting","stop":"Stop -> Reveal"}.get(which,"Finalize -> Closed"),self.bc_msg)
    def _refresh_chain_status(self):
        """Show, straight from the blockchain, which election is live.

        The local elections list only knows this folder's database; this
        reads the contract itself, so it stays true even if the local
        record was deleted with an old project folder.
        """
        if not hasattr(self,"bc_chain"): return
        if self._svc is None:
            self.bc_chain.config(text="Live on-chain: (connect first)",fg="#555")
            return
        addr=self.bc_contract.get().strip()
        if not addr:
            self.bc_chain.config(text="Live on-chain: (no contract address set)",fg="#555")
            return
        try:
            info=es.chain_current_election(self._svc,addr)
        except Exception as exc:
            self.bc_chain.config(text=f"Live on-chain: could not read ({exc})",fg="#b00")
            return
        if not info["exists"]:
            self.bc_chain.config(text="Live on-chain: no election created on this contract yet.",fg="#555")
        elif info["running"]:
            self.bc_chain.config(text=(f"Live on-chain: Election #{info['onchain_id']} "
                                       f"\"{info['title']}\" - Phase: {info['phase_name']} - "
                                       f"Candidates on-chain: {info['candidates']}"),fg=BTN_OK)
        else:
            self.bc_chain.config(text=(f"Live on-chain: none running. Last election "
                                       f"#{info['onchain_id']} \"{info['title']}\" is Closed."),fg="#555")
    def _verify_contract(self):
        e=self._selected_sepolia_election()
        if not e: msg.showwarning("No election","Select a Sepolia election in the dropdown."); return
        if config.normalize_mode(e["mode"])!="sepolia": self._flash(self.bc_msg,False,"Not a Sepolia election."); return
        if self._svc is None:
            self._flash(self.bc_msg,False,"Not connected. Click Connect first."); return
        if self._busy_blocked(self.bc_msg): return
        svc=self._svc
        fid=e["id"]
        def work():
            err=svc.connect_or_none()
            if err: return ("conn",err)
            ok,m=es.verify_deployed_contract(fid)
            return ("done",ok,m)
        def done(res,exc):
            if exc is not None:
                self._flash(self.bc_msg,False,str(exc)); return
            if res[0]=="conn":
                self._flash(self.bc_msg,False,f"Cannot reach contract: {res[1]}")
                sl.log("Blockchain","rpc_failure",res[1],status="error")
                return
            self._flash(self.bc_msg,res[1],res[2])
        self._run_chain(work,done,"Verify Contract",self.bc_msg)
    def _refresh_wallets(self):
        if not hasattr(self,"w_tree"): return
        self.w_tree.delete(*self.w_tree.get_children())
        with voting_db.get_connection() as conn:
            rows=conn.execute("SELECT w.id,v.id AS vid,v.constituency,w.address,w.status FROM wallets w JOIN voters v ON v.id=w.voter_id ORDER BY w.id").fetchall()
        for r in rows:
            self.w_tree.insert("","end",values=(r["id"],r["vid"],r["constituency"],r["address"],r["status"]))
    def _provision_wallets(self):
        e=self._selected_sepolia_election()
        if not e: msg.showwarning("No election","Select a Sepolia election first."); return
        if config.normalize_mode(e["mode"])!="sepolia": self._flash(self.bc_msg,False,"Only Sepolia elections use custodial wallets."); return
        if self._svc is None:
            self._flash(self.bc_msg,False,"Not connected. Click Connect first."); return
        if self._busy_blocked(self.bc_msg): return
        svc=self._svc
        def work():
            err=svc.connect_or_none()
            if err: return ("conn",err)
            from services import wallet_service as ws
            # Voter accounts come straight from the NADRA records (no
            # website registration - the website is login + vote only).
            from services import voter_service as vsync
            vsync.sync_voters_from_nadra()
            voters=voting_db.get_all_voters()
            if not voters: return ("novoters",None)

            # ADMIN BALANCE PRE-CHECK: stop before any transfer if too low
            try:
                from web3_service import admin_key
                owner=svc.w3.eth.account.from_key(admin_key())
                bal=svc.w3.eth.get_balance(owner.address)
            except Exception as exc:
                return ("balerr",str(exc))
            # Only voters who still need funding count towards the
            # required balance: no wallet row yet, or a wallet stuck
            # at unfunded/pending/funding_failed. Funded voters need
            # registration only (no new funding); registered voters
            # need nothing.
            need_funding=0
            for v in voters:
                w=voting_db.get_wallet(v["id"])
                if w is None or (w["status"] or "") in ("unfunded","pending","funding_failed"):
                    need_funding+=1
            per_wallet=ws.FUNDING_WEI
            need=per_wallet*need_funding
            if bal<need:
                shortfall=need-bal
                msg_txt=(f"Admin balance ({svc.w3.from_wei(bal,'ether'):.4f} ETH) "
                         f"is below the required {svc.w3.from_wei(need,'ether'):.4f} ETH "
                         f"for {need_funding} voter(s) still needing funding. "
                         f"Shortfall: {svc.w3.from_wei(shortfall,'ether'):.4f} ETH. "
                         f"Top up at https://sepolia-faucet.pk910.de/")
                return ("lowbal",msg_txt)

            # BATCH: provision all voters without per-voter dialogs
            okc=fail=warn=0
            failed=[]
            for v in voters:
                try:
                    ok,res=ws.provision_wallet(svc,e,v["id"])
                except Exception as exc:
                    ok=False; res=str(exc)
                if ok:
                    if isinstance(res,dict) and res.get("note"): warn+=1
                    else: okc+=1
                else:
                    fail+=1
                    failed.append((v["id"],res))
            return ("done",okc,fail,warn,failed)
        def done(res,exc):
            if exc is not None:
                self._flash(self.bc_msg,False,str(exc)); return
            if res[0]=="conn":
                self._flash(self.bc_msg,False,f"Cannot reach contract: {res[1]}")
                sl.log("Blockchain","rpc_failure",res[1],status="error")
                return
            if res[0]=="novoters":
                self._flash(self.bc_msg,False,"No eligible voters found in the NADRA records."); return
            if res[0]=="balerr":
                self._flash(self.bc_msg,False,f"Cannot read admin balance: {res[1]}"); return
            if res[0]=="lowbal":
                sl.log("Blockchain","wallet_balance_too_low",
                       f"Provisioning blocked: {res[1]}",status="error")
                self._flash(self.bc_msg,False,res[1]); return
            okc,fail,warn,failed=res[1],res[2],res[3],res[4]
            for vid,res_txt in failed:
                sl.log("Blockchain","wallet_provision_failed",
                       f"Voter {vid}: {res_txt}",status="error")
            self._refresh_wallets()
            done_txt=f"Wallets done: {okc} registered (ready), {fail} failed."
            if warn: done_txt+=f" {warn} funded but NOT registered on-chain - see Security & Log."
            self._flash(self.bc_msg,fail==0 and warn==0,done_txt)
        self._run_chain(work,done,"Provision Wallets",self.bc_msg)


    def _build_reveal_tab(self):
        f=self.t_rev
        top=tk.Frame(f,bg=APP_BG); top.pack(fill="x",padx=10,pady=8)
        tk.Label(top,text="Election:").pack(side="left")
        self.rv_sel=ttk.Combobox(top,state="readonly",width=40); self.rv_sel.pack(side="left",padx=6)
        tk.Button(top,text="Run Reveal & Count",bg=BTN_WARN,fg="white",command=self._do_reveal).pack(side="left",padx=4)
        tk.Button(top,text="Refresh",command=self._refresh_reveals).pack(side="left")
        tk.Button(top,text="Re-check Stuck Votes",command=self._recheck_stuck_votes).pack(side="left",padx=4)
        self.rv_status=tk.Label(f,text="No reveal run yet.",fg="#555",bg=APP_BG,anchor="w",
                                wraplength=980,justify="left")
        self.rv_status.pack(fill="x",padx=12,pady=4)
        self.rv_tree=ttk.Treeview(f,columns=("id","ballot","status","tx"),show="headings",height=10)
        for ci,(txt,w) in enumerate([("Row",50),("Ballot",70),("Status",100),("Reveal Tx Hash",330)]):
            self.rv_tree.heading(f"#{ci+1}",text=txt); self.rv_tree.column(f"#{ci+1}",width=w)
        self.rv_tree.pack(fill="both",expand=True,padx=10,pady=4)
        tk.Label(f,text="Valid reveals are counted exactly once by the contract. Failed/invalid reveals are never counted.",
                 fg="#666",bg=APP_BG,anchor="w").pack(fill="x",padx=12)
    def _rv_election_id(self):
        key=self.rv_sel.get()
        if key not in self._emap: return None
        return self._emap[key]["id"]
    def _refresh_reveals(self):
        self.rv_tree.delete(*self.rv_tree.get_children())
        eid=self._rv_election_id()
        if not eid: return
        for r in lp(eid):
            self.rv_tree.insert("","end",values=(r["id"],r["ballot_type"],r["status"],(r["reveal_tx_hash"] or "")))
        self.rv_status.config(text=istatus(eid))
    def _do_reveal(self):
        eid=self._rv_election_id()
        if not eid: msg.showwarning("No election","Select an election in the dropdown."); return
        e=self._emap[self.rv_sel.get()]
        if config.normalize_mode(e["mode"])!="sepolia":
            msg.showinfo("Sepolia Elections Only","Reveal & Count is available for Sepolia elections only.")
            return
        if self._chain_busy:
            self.rv_status.config(text=f"{self._chain_op or 'Operation'} chal raha hai, intezar karein...",fg=BTN_RED)
            return
        self.rv_status.config(text="Revealing... each transaction may take a few seconds on Sepolia.",fg=BTN_WARN)
        self.update_idletasks()
        def work():
            return ra(eid)
        def done(summary,exc):
            if exc is not None:
                self.rv_status.config(text=str(exc),fg=BTN_RED)
                sl.log("Blockchain","reveal_error",str(exc),status="error")
                return
            if "error" in summary:
                self.rv_status.config(text=summary["error"],fg=BTN_RED)
                sl.log("Blockchain","reveal_error",summary["error"],status="error")
                return
            txt=(f"Revealed {summary['revealed']}, failed {summary['failed']}, "
                 f"skipped/already {summary['skipped']} of {summary['total']}. {istatus(eid)}")
            self.rv_status.config(text=txt,fg=BTN_OK if summary["failed"]==0 else BTN_RED)
            self._refresh_reveals()
        self._run_chain(work,done,"Reveal & Count")


    def _recheck_stuck_votes(self):
        """Reconcile 'sent_unconfirmed' commits with the chain.

        A vote whose commit broadcast outcome was never confirmed
        leaves its pending-reveal row in 'sent_unconfirmed'. For each
        such row the chain is asked what actually happened: a good
        receipt or an on-chain commitment marks the row 'committed';
        a reverted receipt, or a transaction the node has never seen
        with no on-chain commitment, marks it 'failed' (which frees
        the voter to vote again); anything else is left untouched.
        All chain reads happen first, so an RPC failure changes
        nothing."""
        eid=self._rv_election_id()
        if not eid: msg.showwarning("No election","Select an election in the dropdown."); return
        e=self._emap[self.rv_sel.get()]
        if config.normalize_mode(e["mode"])!="sepolia":
            msg.showinfo("Sepolia Elections Only","Re-check Stuck Votes is available for Sepolia elections only.")
            return
        svc=self._svc if self._svc is not None else es.get_web3_service()
        if svc is None:
            self.rv_status.config(text="Not connected. Click Connect first.",fg=BTN_RED)
            return
        if self._chain_busy:
            self.rv_status.config(text="Another operation is in progress, please wait...",fg=BTN_RED)
            return
        def work():
            err=svc.connect_or_none()
            if err: return ("conn",err)
            rows=voting_db.get_pending_reveals(eid,"sent_unconfirmed")
            if not rows: return ("none",0,0,0)
            contract=svc.get_contract(e["contract_address"])
            # Phase 1: chain reads only - any RPC failure aborts
            # before a single row is changed.
            checks=[]
            for r in rows:
                tx=(r["commit_tx_hash"] or "").strip()
                w=voting_db.get_wallet(r["voter_id"])
                if w is None:
                    checks.append((r,tx,None,None,None)); continue
                receipt=svc.get_receipt_by_hash(tx) if tx else None
                landed=contract.functions.hasCommitted(
                    e["onchain_id"],w["address"],
                    0 if r["ballot_type"]=="NA" else 1).call()
                known=svc.get_transaction_by_hash(tx) if tx else None
                checks.append((r,tx,receipt,landed,known))
            # Phase 2: apply the verdicts and log each outcome.
            n_committed=n_failed=n_left=0
            for r,tx,receipt,landed,known in checks:
                if receipt is None and landed is None:
                    n_left+=1
                    sl.log("Admin","stuck_vote_recheck",
                           f"Row {r['id']}: no wallet on record; left unchanged.",
                           tx_hash=tx,status="warn")
                    continue
                rstatus=getattr(receipt,"status",None) if receipt is not None else None
                if rstatus==1 or landed:
                    voting_db.update_pending_commit(r["id"],tx,"committed")
                    n_committed+=1
                    sl.log("Admin","stuck_vote_recheck",
                           f"Row {r['id']}: commit confirmed on-chain; marked committed.",
                           tx_hash=tx,status="ok")
                elif rstatus==0 or (receipt is None and known is None and not landed):
                    voting_db.update_pending_commit(r["id"],"","failed")
                    n_failed+=1
                    sl.log("Admin","stuck_vote_recheck",
                           f"Row {r['id']}: commit never landed; marked failed so the voter can vote again.",
                           tx_hash=tx,status="warn")
                else:
                    n_left+=1
                    sl.log("Admin","stuck_vote_recheck",
                           f"Row {r['id']}: outcome still unknown; left unchanged.",
                           tx_hash=tx,status="warn")
            return ("done",n_committed,n_failed,n_left)
        def done(res,exc):
            if exc is not None:
                self.rv_status.config(text=f"Re-check failed: {exc} No rows were changed.",fg=BTN_RED)
                return
            if res[0]=="conn":
                self.rv_status.config(text=f"Cannot reach contract: {res[1]} No rows were changed.",fg=BTN_RED)
                return
            if res[0]=="none":
                self.rv_status.config(text="No stuck (sent_unconfirmed) votes for this election.",fg=BTN_OK)
                return
            _,nc,nf,nl=res
            self.rv_status.config(
                text=(f"Stuck votes re-checked: {nc} marked committed, "
                      f"{nf} marked failed (those voters may vote again), "
                      f"{nl} left unchanged."),
                fg=BTN_OK if nl==0 else BTN_WARN)
            self._refresh_reveals()
        self._run_chain(work,done,"Re-check Stuck Votes")

    def _build_security_tab(self):
        f=self.t_log
        top=tk.Frame(f,bg=APP_BG); top.pack(fill="x",padx=10,pady=8)
        tk.Label(top,text="Source filter:").pack(side="left")
        self.log_src=ttk.Combobox(top,values=["All","Website","Blockchain","Admin","NADRA"],state="readonly",width=12)
        self.log_src.current(0); self.log_src.pack(side="left",padx=6)
        tk.Button(top,text="Refresh",command=self._refresh_log).pack(side="left",padx=4)
        self.log_tree=ttk.Treeview(f,columns=("time","source","event","status","message","tx"),show="headings",height=14)
        for ci,(txt,w) in enumerate([("Time",130),("Source",80),("Event",150),("Status",60),("Message",360),("Tx Hash",140)]):
            self.log_tree.heading(f"#{ci+1}",text=txt); self.log_tree.column(f"#{ci+1}",width=w)
        self.log_tree.pack(fill="both",expand=True,padx=10,pady=4)
        tk.Label(f,text="Never logged here: private keys, passwords, OTP secrets, raw CNICs, nonces, unrevealed selections.",
                 fg="#666",bg=APP_BG,anchor="w").pack(fill="x",padx=12)
        self._refresh_log()
    def _refresh_log(self):
        self.log_tree.delete(*self.log_tree.get_children())
        src=self.log_src.get()
        for r in voting_db.get_security_log(1000, source=(src if src!="All" else None)):
            self.log_tree.insert("","end",values=(r["timestamp"],r["source"],r["event"],r["status"],
                                                  r["message"],(r["tx_hash"] or "")))

if __name__=="__main__":
    init_db.init_all()
    AdminLogin().mainloop()

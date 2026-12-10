"""Audit-4 (fourth audit) fix checks.

Written for the 2026-11-02 final fix pass. Each section maps to
one fix:

  A. Fix 1 - the commit transaction hash is known BEFORE broadcast:
     when the node's response is lost after it accepted the
     transaction, the pending row keeps the REAL hash and the
     ORIGINAL secret as "sent_unconfirmed"; a retry reconciles to
     "committed" with NO second transaction, and the vote reveals
     and counts.
  B. Fix 2 - status separation: a commit recorded as reverted
     leaves a plain "failed" row that Reveal & Count does NOT
     attempt and the Finalize guard does NOT count; a commit that
     landed but whose reveal fails becomes "reveal_failed", IS
     counted as unrevealed, and is revealed by the next run -
     exactly once.
  C. Fix 3 - officer recovery code: set at enrollment (hashed,
     never plaintext), required for recovery once set, legacy
     CNIC-only recovery works once and then a code must be set;
     the code is not a login credential (face login unchanged);
     plus the NADRA login window / main-app wiring.
  D. Fix 5 - the halqa drift check fails CLOSED: when the on-chain
     constituency read raises, Provision reports the wallet as
     verification-pending, not ready.
  E. Fix 4 - the shipped candidate records carry REAL images:
     the four PNG files in the project data open with PIL, have
     plausible dimensions and size, and both candidate rows point
     at them (read-only against the real project data).
  F. Fix 6 - key-rotation sync: after the install's CNIC hash key
     changes, a re-sync updates the existing voter rows IN PLACE
     via their NADRA link - no duplicates, lookup works again.

Run from the project root:  python tests/test_audit4_fixes.py
(GUI section: xvfb-run -a python tests/test_audit4_fixes.py)
Sections A-D and F use temporary databases; section E reads the
real project data without writing to it.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VOTING_KEY"] = "audit4-fixes-test-secret-00000001"
os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"
os.environ.pop("CNIC_HASH_KEY", None)

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="audit4_fixes_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")
config.CNIC_HASH_KEY_PATH = os.path.join(_tmp, ".hash_key")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import election_service as es  # noqa: E402
from services import face_service, reveal_service, security_log  # noqa: E402
from services import voter_service as vs  # noqa: E402
from services import wallet_service  # noqa: E402
from web3_service import BroadcastUncertainError, Web3Service  # noqa: E402

wallet_service.KEYS_PATH = os.path.join(_tmp, "voter_keys.enc")

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def _election_by_title(title):
    return next(e for e in voting_db.get_elections()
                if e["title"] == title)


def _log_rows(event):
    return [r for r in security_log.get_entries(1000)
            if r["event"] == event]


def _voter_of(cnic):
    return voting_db.get_voter_by_cnic_hash(nadra_db.hash_cnic(cnic))


def _add_onchain(svc, election, name, party, symbol, const):
    ok_a, _m = voting_db.add_candidate(election["id"], name, party,
                                       symbol, const)
    assert ok_a, _m
    cid = voting_db.get_candidates(election["id"])[-1]["id"]
    ok_c, _m2, _t = es.add_candidate_onchain(
        svc, election, name, party, symbol, const,
        election["ballot_type"], candidate_id=cid, photo_ref="")
    assert ok_c, _m2
    return cid


# ----------------------------------------------------------------------
def section_a_broadcast_loss(svc, na_e, na_c, fahad):
    print("== A. Broadcast-loss recovery (fix 1) ==")
    contract = svc.get_contract(na_e["contract_address"])
    f_addr = voting_db.get_wallet(fahad["id"])["address"]
    check("BroadcastUncertainError is an Exception carrying a hash",
          issubclass(BroadcastUncertainError, Exception))
    ok, _m = es.start_election(na_e["id"])
    check("Start Voting succeeds", ok)

    # Patch the eth module's raw-send: it performs the REAL
    # broadcast (the transaction lands on the tester chain) and
    # only then raises - exactly the lost-response failure of
    # fix 1. (Patching the provider's make_request does not work:
    # web3's request manager captured it at construction.)
    orig_send_raw = svc.w3.eth.send_raw_transaction
    state = {"armed": True}

    def flaky_send_raw(raw_tx):
        result = orig_send_raw(raw_tx)
        if state["armed"]:
            state["armed"] = False
            raise ConnectionError(
                "simulated: node response lost after broadcast")
        return result

    svc.w3.eth.send_raw_transaction = flaky_send_raw
    try:
        ok, msg, _x = vs.cast_vote(fahad["id"], "NA-254",
                                   na_e["id"], na_c)
    finally:
        svc.w3.eth.send_raw_transaction = orig_send_raw
    check("the lost-response commit reports 'still confirming'",
          not ok and "still confirming" in msg)
    row = voting_db.get_pending_reveal_row(na_e["id"], fahad["id"],
                                           "NA")
    check("the row is marked sent_unconfirmed",
          row["status"] == "sent_unconfirmed")
    check("the row keeps the REAL transaction hash",
          bool(row["commit_tx_hash"])
          and len(row["commit_tx_hash"]) == 66
          and svc.get_receipt_by_hash(row["commit_tx_hash"])
          is not None)
    check("the commit DID land on chain meanwhile",
          contract.functions.hasCommitted(1, f_addr, 0).call())
    secret_before = row["encrypted_secret"]
    commitment_before = row["commitment"]
    nonce_before = svc.w3.eth.get_transaction_count(f_addr)
    ok, msg, extra = vs.cast_vote(fahad["id"], "NA-254",
                                  na_e["id"], na_c)
    row = voting_db.get_pending_reveal_row(na_e["id"], fahad["id"],
                                           "NA")
    check("the retry reconciles to committed (no resend)",
          ok and row["status"] == "committed")
    check("the original secret and commitment were NOT overwritten",
          row["encrypted_secret"] == secret_before
          and row["commitment"] == commitment_before)
    check("no second transaction was sent by the retry",
          svc.w3.eth.get_transaction_count(f_addr) == nonce_before)

    ok, _m = es.stop_election(na_e["id"])
    check("Stop succeeds (Reveal phase)", ok)
    summary = reveal_service.reveal_all(na_e["id"])
    check("the recovered vote reveals and counts exactly once",
          summary["revealed"] == 1
          and contract.functions.candidateVoteCount(1, na_c).call()
          == 1)
    ok, _m = es.finalize_sepolia(na_e["id"])
    check("the election finalizes after the recovered vote", ok)


# ----------------------------------------------------------------------
def section_b_status_separation(svc):
    print("== B. 'reveal_failed' status separation (fix 2) ==")
    ghulam = _voter_of("35202-0000024-1")
    sakina = _voter_of("35202-0000025-2")

    # --- B1: a commit recorded as reverted -> plain "failed" row
    ok, _m = es.create_election("Audit4 Election 2", "NA",
                                 "sepolia", 2,
                                 _svc_address(svc))
    assert ok, _m
    e2 = _election_by_title("Audit4 Election 2")
    c2 = _add_onchain(svc, e2, "B1 Candidate", "Party A", "Star",
                      "NA-254")
    ok, _m = es.start_election(e2["id"])
    assert ok, _m

    class _RevertedReceipt:
        status = 0
        blockNumber = 0

    orig_wait = svc.wait_receipt
    svc.wait_receipt = lambda tx, timeout=None: _RevertedReceipt()
    try:
        ok, msg, _x = vs.cast_vote(ghulam["id"], "NA-254",
                                   e2["id"], c2)
    finally:
        svc.wait_receipt = orig_wait
    row = voting_db.get_pending_reveal_row(e2["id"], ghulam["id"],
                                           "NA")
    check("a reverted commit is reported as rejected", not ok)
    check("the reverted commit leaves a plain 'failed' row "
          "(with its hash)", row["status"] == "failed"
          and bool(row["commit_tx_hash"]))
    ok, _m = es.stop_election(e2["id"])
    assert ok, _m
    summary = reveal_service.reveal_all(e2["id"])
    check("Reveal & Count does NOT attempt the never-landed row",
          summary["total"] == 0)
    check("the Finalize guard does NOT count the reverted commit",
          es.unrevealed_commitment_count(e2) == 0)
    ok, msg = es.finalize_sepolia(e2["id"])
    check("Finalize is NOT blocked by the reverted commit", ok)

    # --- B2: commit landed, reveal fails once -> "reveal_failed"
    ok, _m = es.create_election("Audit4 Election 3", "NA",
                                 "sepolia", 3,
                                 _svc_address(svc))
    assert ok, _m
    e3 = _election_by_title("Audit4 Election 3")
    c3 = _add_onchain(svc, e3, "B2 Candidate", "Party A", "Star",
                      "NA-254")
    contract = svc.get_contract(e3["contract_address"])
    ok, _m = es.start_election(e3["id"])
    assert ok, _m
    ok, _m, _x = vs.cast_vote(sakina["id"], "NA-254", e3["id"], c3)
    check("the B2 voter commits normally", ok)
    ok, _m = es.stop_election(e3["id"])
    assert ok, _m

    orig_send = svc.send_transaction
    armed = {"on": True}

    def flaky_send(fn, from_addr, private_key=None):
        if armed["on"]:
            armed["on"] = False
            raise RuntimeError("simulated RPC failure")
        return orig_send(fn, from_addr, private_key)

    svc.send_transaction = flaky_send
    try:
        reveal_service.reveal_all(e3["id"])
    finally:
        svc.send_transaction = orig_send
    row = voting_db.get_pending_reveal_row(e3["id"], sakina["id"],
                                           "NA")
    check("a failed reveal marks the row 'reveal_failed'",
          row["status"] == "reveal_failed")
    check("'reveal_failed' IS counted as unrevealed",
          es.unrevealed_commitment_count(e3) == 1)
    ok, _m = es.finalize_sepolia(e3["id"])
    check("Finalize IS blocked while a reveal is outstanding",
          not ok)
    summary = reveal_service.reveal_all(e3["id"])
    row = voting_db.get_pending_reveal_row(e3["id"], sakina["id"],
                                           "NA")
    check("the next Reveal & Count reveals it, exactly once",
          summary["revealed"] == 1 and row["status"] == "revealed"
          and contract.functions.candidateVoteCount(3, c3).call()
          == 1)
    check("nothing remains unrevealed afterwards",
          es.unrevealed_commitment_count(e3) == 0)
    status_text = reveal_service.incomplete_status(e3["id"])
    check("incomplete_status reports all commitments counted",
          status_text.startswith("All commitments revealed"))
    ok, _m = es.finalize_sepolia(e3["id"])
    check("the B2 election finalizes", ok)


def _svc_address(svc):
    return _CHAIN["address"]


_CHAIN = {}


# ----------------------------------------------------------------------
def section_c_recovery_code_db():
    print("== C. Officer recovery code, DB level (fix 3) ==")
    photo = os.path.join(config.NADRA_PHOTOS_DIR, "officer.jpg")
    os.makedirs(config.NADRA_PHOTOS_DIR, exist_ok=True)
    nadra_db.set_officer("Fahad Umrani", "officer.jpg")
    with open(photo, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    src = os.path.join(_tmp, "recovery_src.jpg")
    with open(src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")

    ok, _m = nadra_db.set_officer_recovery_code("short")
    check("a recovery code shorter than 8 characters is refused",
          not ok and not nadra_db.officer_recovery_code_is_set())
    ok, _m = nadra_db.set_officer_recovery_code("officer-code-42")
    check("a proper recovery code is accepted", ok)
    check("the code is now recorded as set",
          nadra_db.officer_recovery_code_is_set())
    with open(config.NADRA_DB_PATH, "rb") as fh:
        blob = fh.read()
    check("the code's plaintext appears NOWHERE in nadra.db",
          b"officer-code-42" not in blob)
    check("verify accepts the correct code",
          nadra_db.verify_officer_recovery_code("officer-code-42"))
    check("verify refuses a wrong code",
          not nadra_db.verify_officer_recovery_code("officer-code-99"))

    os.remove(photo)
    fails_before = len(_log_rows("officer_photo_recovery_failed"))
    ok, _m = nadra_db.recover_officer_photo(
        "35202-0000023-5", src, recovery_code="officer-code-99")
    check("recovery with the WRONG code is refused", not ok)
    check("the refusal is written to the Security & Log",
          len(_log_rows("officer_photo_recovery_failed"))
          == fails_before + 1)
    check("the photograph is still missing after the refusal",
          nadra_db.officer_photo_abspath() is None)
    ok, _m = nadra_db.recover_officer_photo("35202-0000023-5", src)
    check("recovery with NO code is refused once a code is set",
          not ok and nadra_db.officer_photo_abspath() is None)
    ok, _m = nadra_db.recover_officer_photo(
        "35202-0000023-5", src, recovery_code="officer-code-42")
    check("recovery with CNIC + correct code succeeds", ok)
    check("the photograph is restored for face login",
          nadra_db.officer_photo_abspath() is not None)
    rows = nadra_db.get_connection().execute(
        "SELECT COUNT(*) FROM nadra_officer").fetchone()[0]
    officer = nadra_db.get_officer()
    check("still exactly ONE officer row, identity unchanged",
          rows == 1 and officer["name"] == "Fahad Umrani")

    # --- legacy path: no code set -> CNIC only, once
    with nadra_db.get_connection() as conn:
        conn.execute("DELETE FROM officer_recovery")
        conn.commit()
    check("legacy state: no recovery code set",
          not nadra_db.officer_recovery_code_is_set())
    os.remove(photo)
    ok, _m = nadra_db.recover_officer_photo("3520200000235", src)
    check("legacy CNIC-only recovery succeeds (this once)", ok)
    ok, _m = nadra_db.set_officer_recovery_code("legacy-code-777")
    check("a code is set immediately after the legacy recovery",
          ok and nadra_db.officer_recovery_code_is_set())
    os.remove(photo)
    ok, _m = nadra_db.recover_officer_photo("35202-0000023-5", src)
    check("CNIC-only recovery no longer works once a code exists",
          not ok and nadra_db.officer_photo_abspath() is None)
    ok, _m = nadra_db.recover_officer_photo(
        "35202-0000023-5", src, recovery_code="legacy-code-777")
    check("recovery with the new code succeeds again", ok)

    # --- the code is NOT a login credential
    import inspect

    import nadra_desktop as nd
    login_src = inspect.getsource(nd.NadraLogin._face_login)
    check("face login still verifies against the officer photo",
          "verify_against_nadra_photo" in login_src)
    check("face login never consults the recovery code",
          "recovery_code" not in login_src
          and "verify_officer_recovery_code" not in login_src)


# ----------------------------------------------------------------------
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


def _safe_destroy(win):
    """Destroy a login window unless a successful login already
    destroyed it (the _open_main_app success path destroys it)."""
    import tkinter as tk
    try:
        win.destroy()
    except tk.TclError:
        pass


def section_c2_recovery_code_gui():
    print("== C2. Recovery code in the NADRA windows (fix 3) ==")
    import tkinter as tk

    import nadra_desktop as nd

    try:
        probe = tk.Tk()
        probe.destroy()
    except tk.TclError:
        print("  [SKIP] no display - GUI checks skipped")
        return

    opened = []

    class FakeApp:
        def __init__(self):
            opened.append(True)

        def mainloop(self):
            pass

    orig_app = nd.NadraApp
    orig_capture = nd._capture_face_photo
    orig_verify = face_service.verify_against_nadra_photo
    orig_prompt = nd._prompt_new_recovery_code
    nd.NadraApp = FakeApp
    nd._capture_face_photo = lambda parent: b"live-bytes"
    face_service.verify_against_nadra_photo = (
        lambda path, data: (True, "match:distance=0.1000"))
    photo = os.path.join(config.NADRA_PHOTOS_DIR, "officer.jpg")
    try:
        # --- enrollment asks for (and stores) a recovery code
        with nadra_db.get_connection() as conn:
            conn.execute("DELETE FROM nadra_officer")
            conn.execute("DELETE FROM officer_recovery")
            conn.commit()
        nd._prompt_new_recovery_code = (
            lambda parent: nadra_db.set_officer_recovery_code(
                "gui-code-1234")[0])
        login = nd.NadraLogin()
        check("a fresh install opens in setup mode",
              login._setup_mode is True)
        with _MsgBox(nd.messagebox):
            login._enroll_officer()
        check("enrollment recorded the officer AND a recovery code",
              nadra_db.get_officer() is not None
              and nadra_db.officer_recovery_code_is_set()
              and nadra_db.verify_officer_recovery_code(
                  "gui-code-1234"))
        check("enrollment still ends in a face-login into the app",
              opened == [True])
        _safe_destroy(login)

        # --- recovery window asks for the code once one is set
        nadra_db.set_officer("Fahad Umrani", "officer.jpg")
        if os.path.exists(photo):
            os.remove(photo)
        login = nd.NadraLogin()
        check("with a code set, the recovery window has a code "
              "entry", login._recovery_mode is True
              and hasattr(login, "_recovery_code"))
        login._recovery_cnic.insert(0, "35202-0000023-5")
        login._recovery_code.insert(0, "gui-code-9999")
        with _MsgBox(nd.messagebox) as box:
            login._recover_officer_photo()
        check("GUI recovery with a wrong code is refused",
              "Recovery Refused" in box.texts()
              and nadra_db.officer_photo_abspath() is None)
        login._recovery_code.delete(0, "end")
        login._recovery_code.insert(0, "gui-code-1234")
        opened.clear()
        with _MsgBox(nd.messagebox):
            login._recover_officer_photo()
        check("GUI recovery with the correct code restores the "
              "photo and logs in",
              nadra_db.officer_photo_abspath() is not None
              and opened == [True])
        _safe_destroy(login)

        # --- the main app's Set/Change action demands the current
        # code first (needs the REAL NadraApp class back)
        nd.NadraApp = orig_app
        app = nd.NadraApp()
        answers = iter(["wrong-current", "gui-code-1234"])
        orig_dialog = nd.simpledialog

        class _FakeDialog:
            @staticmethod
            def askstring(*a, **kw):
                return next(answers)

        nd.simpledialog = _FakeDialog
        nd._prompt_new_recovery_code = (
            lambda parent: nadra_db.set_officer_recovery_code(
                "gui-code-5678")[0])
        try:
            with _MsgBox(nd.messagebox):
                app.set_change_recovery_code()
            check("changing the code with a WRONG current code is "
                  "refused", nadra_db.verify_officer_recovery_code(
                      "gui-code-1234"))
            with _MsgBox(nd.messagebox):
                app.set_change_recovery_code()
            check("changing with the correct current code works",
                  nadra_db.verify_officer_recovery_code(
                      "gui-code-5678")
                  and not nadra_db.verify_officer_recovery_code(
                      "gui-code-1234"))
        finally:
            nd.simpledialog = orig_dialog
        app.destroy()
    finally:
        nd._prompt_new_recovery_code = orig_prompt
        face_service.verify_against_nadra_photo = orig_verify
        nd._capture_face_photo = orig_capture
        nd.NadraApp = orig_app


# ----------------------------------------------------------------------
def section_d_drift_fails_closed(svc, na_e):
    print("== D. Drift check fails closed (fix 5) ==")
    ismail = _voter_of("35202-0000027-3")
    check("the drift-test voter is registered",
          voting_db.get_wallet(ismail["id"])["status"]
          == "registered")

    class _BoomFunctions:
        def voterConstituencyOf(self, addr, ballot):
            class _Fn:
                def call(self):
                    raise ConnectionError("simulated node failure")
            return _Fn()

    class _BoomContract:
        functions = _BoomFunctions()

    orig_get_contract = svc.get_contract
    svc.get_contract = lambda address: _BoomContract()
    try:
        ok, res = wallet_service.provision_wallet(
            svc, na_e, ismail["id"])
    finally:
        svc.get_contract = orig_get_contract
    check("an unreadable drift check reports NOT ready",
          not ok and isinstance(res, str))
    check("the message says verification is pending (the wallet "
          "stays registered)", "verification pending" in res.lower()
          and "registered" in res.lower())
    rows = [r for r in _log_rows("wallet_resync_check_failed")
            if r["status"] == "error"]
    check("the failed check is logged as an error", len(rows) >= 1)
    ok, res = wallet_service.provision_wallet(svc, na_e,
                                              ismail["id"])
    check("with the node back, the same wallet verifies ready",
          ok and isinstance(res, dict))


# ----------------------------------------------------------------------
def section_e_candidate_images():
    print("== E. Shipped candidate images are real (fix 4) ==")
    import sqlite3 as _sqlite3

    from PIL import Image

    root = os.path.dirname(os.path.dirname(os.path.abspath(
        __file__)))
    db_path = os.path.join(root, "data", "voting.db")
    photos = os.path.join(root, "data", "candidate_photos")
    conn = _sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = _sqlite3.Row
    rows = {r["id"]: r for r in conn.execute(
        "SELECT id, photo_path, symbol_path FROM candidates")}
    conn.close()
    expected = {1: ("candidate_1.png", "symbol_1.png", (400, 500)),
                2: ("candidate_2.png", "symbol_2.png", (400, 500))}
    for cid, (photo_name, symbol_name, dims) in expected.items():
        row = rows[cid]
        check(f"candidate {cid} records its photo and symbol files",
              row["photo_path"] == photo_name
              and row["symbol_path"] == symbol_name)
        for name, want_dims in ((photo_name, dims),
                                (symbol_name, (400, 400))):
            path = os.path.join(photos, name)
            with Image.open(path) as im:
                got = im.size
            check(f"{name} is a valid {want_dims[0]}x{want_dims[1]}"
                  " PNG over 1 KB",
                  got == want_dims
                  and os.path.getsize(path) > 1024)


# ----------------------------------------------------------------------
def section_f_key_rotation():
    print("== F. Hash-key rotation sync (fix 6) ==")
    tmp2 = tempfile.mkdtemp(prefix="audit4_rotation_")
    config.NADRA_DB_PATH = os.path.join(tmp2, "test_nadra.db")
    config.VOTING_DB_PATH = os.path.join(tmp2, "test_voting.db")
    config.NADRA_PHOTOS_DIR = os.path.join(tmp2, "nadra_photos")
    config.CNIC_HASH_KEY_PATH = os.path.join(tmp2, ".hash_key")
    with open(config.CNIC_HASH_KEY_PATH, "w",
              encoding="utf-8") as fh:
        fh.write("rotation-key-A-0123456789abcdef")
    init_db.init_all()
    created, skipped, existing = vs.sync_voters_from_nadra()
    total = len(voting_db.get_all_voters())
    check("first sync creates the voters under key A",
          created == total and total > 0 and existing == 0)
    citizen = nadra_db.get_citizen("35202-0000023-5")
    row_a = _voter_of("35202-0000023-5")
    check("created rows carry the NADRA link",
          row_a is not None
          and row_a["nadra_id"] == citizen["id"])
    linked = voting_db.get_connection().execute(
        "SELECT COUNT(*) FROM voters WHERE nadra_id IS NOT NULL"
    ).fetchone()[0]
    check("every synced voter row is linked", linked == total)

    with open(config.CNIC_HASH_KEY_PATH, "w",
              encoding="utf-8") as fh:
        fh.write("rotation-key-B-fedcba9876543210")
    check("after the key change, lookup by CNIC fails (orphaned "
          "under the old key)",
          _voter_of("35202-0000023-5") is None)
    created2, _skipped2, existing2 = vs.sync_voters_from_nadra()
    total2 = len(voting_db.get_all_voters())
    check("re-sync creates NO duplicates", created2 == 0
          and total2 == total and existing2 == total)
    row_b = _voter_of("35202-0000023-5")
    check("the SAME row now carries the new key's hash and link",
          row_b is not None and row_b["id"] == row_a["id"]
          and row_b["nadra_id"] == citizen["id"]
          and row_b["cnic_hash"] == nadra_db.hash_cnic(
              "35202-0000023-5"))
    check("login lookup works again after the repair sync",
          voting_db.get_voter_by_nadra_id(citizen["id"])["id"]
          == row_a["id"])


# ----------------------------------------------------------------------
def main():
    init_db.init_all()

    from web3.providers.eth_tester import EthereumTesterProvider
    svc = Web3Service(provider=EthereumTesterProvider())
    es.set_web3_service(svc)
    owner = svc.w3.eth.accounts[0]
    address, _tx = svc.deploy(owner)
    _CHAIN["address"] = address
    check("deployment for the audit-4 chain succeeds", bool(address))

    ok, _m = es.create_election("Audit4 Election", "NA", "sepolia",
                                1, address)
    assert ok, _m
    ok, _m = es.create_election("Audit4 Election (PA)", "PA",
                                "sepolia", 1, address)
    assert ok, _m
    na_e = _election_by_title("Audit4 Election")
    pa_e = _election_by_title("Audit4 Election (PA)")
    na_c = _add_onchain(svc, na_e, "NA Candidate", "Party A",
                        "Star", "NA-254")
    # Complete dual-ballot setup: the PA record carries its own
    # candidate too (mirrors the NA side).
    _add_onchain(svc, pa_e, "PA Candidate", "Party B",
                 "Moon", "PB-13")

    vs.sync_voters_from_nadra()
    # Block case (audit-5 dual-ballot pre-check): with every
    # synced voter still unregistered, Start Voting MUST refuse
    # - the pre-check covers BOTH ballots of the shared election.
    ok_b, msg_b = es.start_election(na_e["id"])
    check("Start Voting is blocked while eligible voters are "
          "unregistered", not ok_b
          and "not registered on-chain" in msg_b)
    check("the blocked start changed no election status",
          voting_db.get_election(na_e["id"])["status"] == "pending")
    # Success-case setup: provision EVERY synced voter (all seed
    # citizens hold NA-254 + PB-13, so all are eligible for both
    # ballots and all must be registered before Start can pass).
    for v in voting_db.get_all_voters():
        ok_p, res_p = wallet_service.provision_wallet(
            svc, na_e, v["id"])
        assert ok_p, res_p
    fahad = _voter_of("35202-0000023-5")
    check("voters provisioned and registered",
          voting_db.get_wallet(fahad["id"])["status"]
          == "registered")

    section_a_broadcast_loss(svc, na_e, na_c, fahad)
    section_b_status_separation(svc)
    section_d_drift_fails_closed(svc, na_e)
    section_c_recovery_code_db()
    section_c2_recovery_code_gui()
    section_e_candidate_images()
    section_f_key_rotation()
    print(f"\nAll {len(PASSED)} audit-4 fix checks passed.")


if __name__ == "__main__":
    main()

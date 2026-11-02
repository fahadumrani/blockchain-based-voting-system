"""Audit-3 (third audit) Group-1 fix checks.

Written for the 2026-11-02 third-audit fix pass. Each section maps
to one item of the auditor's post-fix checklist:

  A. Candidate validation - symbol text + constituency mandatory.
  B. CSRF failure on the login POST is written to the Security &
     Log with the keyed CNIC hash ONLY (raw CNIC nowhere).
  C. The PA ballot page heading shows the PA (provincial) halqa,
     the NA ballot page the NA halqa.
  D. On-chain recovery behaviour on an in-memory chain:
       D1 a commit whose receipt times out keeps its real tx hash
          and secret as "sent_unconfirmed", and the next attempt
          reconciles it to "committed" WITHOUT a second transaction;
       D2 a re-commit is refused while the original transaction is
          still unconfirmed, and the stored secret is untouched;
       D3 a failed reveal is retried by Reveal & Count and counted
          exactly once (duplicate runs never double-count);
       D5 a NADRA constituency correction re-syncs ON CHAIN when
          Provision runs inside a Setup window, and the voter can
          then vote in the NEW halqa;
       D6 after voting starts, Provision reports the same update
          as pending (chain unchanged) and on-chain candidate adds
          are refused;
       D7 a failed deployment raises instead of reporting success.
  E/F. Officer photo recovery: refused while the photo is present,
       refused for a wrong CNIC (and logged), restores the photo
       for the officer's own CNIC, never creates a second officer
       row, and is offered by the NADRA login window in exactly
       that state (GUI part follows the house display-probe
       pattern and skips without a display).

Run from the project root:  python tests/test_audit3_fixes.py
(GUI section: xvfb-run -a python tests/test_audit3_fixes.py)
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VOTING_KEY"] = "audit3-fixes-test-secret-00000001"
os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="audit3_fixes_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import election_service as es  # noqa: E402
from services import face_service, reveal_service, security_log  # noqa: E402
from services import voter_service as vs  # noqa: E402
from services import wallet_service  # noqa: E402

import app as webapp  # noqa: E402

wallet_service.KEYS_PATH = os.path.join(_tmp, "voter_keys.enc")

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


def _election_by_title(title):
    return next(e for e in voting_db.get_elections()
                if e["title"] == title)


def _log_rows(event):
    return [r for r in security_log.get_entries(1000)
            if r["event"] == event]


# ----------------------------------------------------------------------
def section_a_candidate_validation():
    print("== A. Candidate validation (fix 5) ==")
    ok, _m = voting_db.create_election(
        "Validation Election", "NA", mode="sepolia", onchain_id=77,
        contract_address="0x0000000000000000000000000000000000000077")
    assert ok
    eid = _election_by_title("Validation Election")["id"]
    ok, _m = voting_db.add_candidate(eid, "No Symbol", "Party A",
                                     "", "NA-254")
    check("add_candidate refuses a blank symbol text", not ok)
    ok, _m = voting_db.add_candidate(eid, "No Halqa", "Party A",
                                     "Bat", "")
    check("add_candidate refuses a blank constituency", not ok)
    ok, _m = voting_db.add_candidate(eid, "Complete", "Party A",
                                     "Bat", "NA-254")
    check("add_candidate accepts a complete candidate", ok)
    cid = voting_db.get_candidates(eid)[0]["id"]
    ok, _m = voting_db.update_candidate(cid, "Complete", "Party A",
                                        "", "NA-254")
    check("update_candidate refuses a blank symbol text", not ok)
    ok, _m = voting_db.update_candidate(cid, "Complete", "Party A",
                                        "Bat", "  ")
    check("update_candidate refuses a blank constituency", not ok)
    ok, _m = voting_db.update_candidate(cid, "Complete", "Party A",
                                        "Bat", "NA-254")
    check("update_candidate accepts complete fields", ok)


# ----------------------------------------------------------------------
def section_b_csrf_logging():
    print("== B. CSRF rejection is logged, hash only (fix 4) ==")
    import re as _re

    def _csrf(client):
        html = client.get("/login").get_data(as_text=True)
        m = _re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
        return m.group(1) if m else ""

    client = webapp.app.test_client()
    r = client.post("/login", data={"cnic": "54401-5555555-5",
                                    "live_photo_data": ""})
    check("login POST without a CSRF token is redirected",
          r.status_code == 302)
    rows = _log_rows("login_csrf_rejected")
    check("the rejection was written to the Security & Log",
          len(rows) == 1)
    row = rows[0]
    check("the log row carries the keyed CNIC hash",
          row["cnic_hash"] == nadra_db.hash_cnic("54401-5555555-5"))
    blob = "|".join(str(row[k] or "") for k in row.keys())
    check("the raw CNIC appears NOWHERE in the log row",
          "54401-5555555-5" not in blob
          and "5440155555555" not in blob)
    r = client.post("/login", data={"csrf_token": "0" * 32,
                                    "cnic": "54401-5555555-5",
                                    "live_photo_data": ""})
    check("a wrong-token POST is also rejected and logged",
          r.status_code == 302
          and len(_log_rows("login_csrf_rejected")) == 2
          and bool(_csrf(client)))


# ----------------------------------------------------------------------
def section_c_pa_heading():
    print("== C. Ballot heading shows the ballot's own halqa (fix 7) ==")
    import re as _re

    def _csrf(client):
        html = client.get("/login").get_data(as_text=True)
        m = _re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
        return m.group(1) if m else ""

    citizen = nadra_db.get_citizen("54401-5555555-5")  # NA-254/PB-13
    ok, _m = nadra_db.attach_photo(citizen["id"],
                                   _dummy_image("fahad_src.jpg"))
    assert ok
    vs.sync_voters_from_nadra()
    voting_db.create_election(
        "Heading Election NA", "NA", mode="sepolia", onchain_id=88,
        contract_address="0x00000000000000000000000000000000000000BB")
    voting_db.create_election(
        "Heading Election PA", "PA", mode="sepolia", onchain_id=88,
        contract_address="0x00000000000000000000000000000000000000BB")
    na_e = _election_by_title("Heading Election NA")
    pa_e = _election_by_title("Heading Election PA")

    orig_verify = face_service.verify_against_nadra_photo
    face_service.verify_against_nadra_photo = (
        lambda path, data: (True, "match:distance=0.1000"))
    client = webapp.app.test_client()
    try:
        r = client.post("/login", data={
            "csrf_token": _csrf(client), "cnic": "54401-5555555-5",
            "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
        check("face login succeeds for the heading checks",
              r.status_code == 302)
        na_html = client.get(f"/ballot/{na_e['id']}").get_data(as_text=True)
        pa_html = client.get(f"/ballot/{pa_e['id']}").get_data(as_text=True)
    finally:
        face_service.verify_against_nadra_photo = orig_verify
    check("NA ballot heading shows the NA halqa",
          "Your constituency: <strong>NA-254</strong>" in na_html)
    check("PA ballot heading shows the PA halqa (not the NA one)",
          "Your constituency: <strong>PB-13</strong>" in pa_html)
    check("PA ballot page nowhere presents NA-254 as its halqa",
          "Your constituency: <strong>NA-254</strong>" not in pa_html
          and "(NA-254) for this election" not in pa_html)


# ----------------------------------------------------------------------
def _add_onchain(election, name, party, symbol, const):
    ok_a, _m = voting_db.add_candidate(election["id"], name, party,
                                       symbol, const)
    assert ok_a, _m
    cid = voting_db.get_candidates(election["id"])[-1]["id"]
    return cid


def section_d_onchain():
    print("== D. On-chain recovery / re-sync (fixes 1, 2, 3, 6) ==")
    from web3.providers.eth_tester import EthereumTesterProvider
    from web3_service import Web3Service
    svc = Web3Service(provider=EthereumTesterProvider())
    es.set_web3_service(svc)
    owner = svc.w3.eth.accounts[0]
    address, _tx = svc.deploy(owner)
    check("a normal deployment succeeds and has code on chain",
          bool(address) and svc.code_exists(address))
    contract = svc.get_contract(address)

    ok, _m = es.create_election("Audit3 Election", "NA", "sepolia",
                                1, address)
    assert ok, _m
    ok, _m = es.create_election("Audit3 Election (PA)", "PA",
                                "sepolia", 1, address)
    assert ok, _m
    na_e = _election_by_title("Audit3 Election")
    pa_e = _election_by_title("Audit3 Election (PA)")

    def add(election, name, party, symbol, const):
        cid = _add_onchain(election, name, party, symbol, const)
        ok_c, _m2, _t = es.add_candidate_onchain(
            svc, election, name, party, symbol, const,
            election["ballot_type"], candidate_id=cid, photo_ref="")
        assert ok_c, _m2
        return cid

    na_c = add(na_e, "NA Candidate", "Party A", "Star", "NA-254")
    pa_c = add(pa_e, "PA Candidate", "Party C", "Moon", "PB-13")

    vs.sync_voters_from_nadra()

    def voter_of(cnic):
        return voting_db.get_voter_by_cnic_hash(
            nadra_db.hash_cnic(cnic))

    fahad = voter_of("54401-5555555-5")
    sakina = voter_of("54401-6234567-2")
    for cnic in ("54401-5555555-5", "54401-6123456-1",
                 "54401-6234567-2", "54401-6345678-3",
                 "54401-6456789-4"):
        v = voter_of(cnic)
        ok_p, res_p = wallet_service.provision_wallet(
            svc, na_e, v["id"])
        assert ok_p, res_p
    check("voters provisioned and registered",
          voting_db.get_wallet(fahad["id"])["status"] == "registered")
    f_addr = voting_db.get_wallet(fahad["id"])["address"]
    s_addr = voting_db.get_wallet(sakina["id"])["address"]

    ok, _m = es.start_election(na_e["id"])
    check("Start Voting succeeds", ok)

    # ---- D1: commit receipt timeout -> sent_unconfirmed -> reconcile
    orig_wait = svc.wait_receipt
    armed = {"on": True}

    def flaky_wait(tx, timeout=None):
        if armed["on"]:
            armed["on"] = False
            raise TimeoutError("simulated receipt timeout")
        return orig_wait(tx, timeout)

    svc.wait_receipt = flaky_wait
    try:
        ok, msg, _x = vs.cast_vote(fahad["id"], "NA-254",
                                   na_e["id"], na_c)
    finally:
        svc.wait_receipt = orig_wait
    check("a timed-out commit is reported as still confirming",
          not ok and "still confirming" in msg)
    row = voting_db.get_pending_reveal_row(na_e["id"], fahad["id"],
                                           "NA")
    check("the row is marked sent_unconfirmed",
          row["status"] == "sent_unconfirmed")
    check("the row KEEPS the real transaction hash",
          bool(row["commit_tx_hash"])
          and row["commit_tx_hash"].startswith("0x")
          and len(row["commit_tx_hash"]) == 66)
    secret_before = row["encrypted_secret"]
    commitment_before = row["commitment"]
    check("the commit DID land on chain meanwhile",
          contract.functions.hasCommitted(1, f_addr, 0).call())
    nonce_before = svc.w3.eth.get_transaction_count(f_addr)
    ok, msg, extra = vs.cast_vote(fahad["id"], "NA-254",
                                  na_e["id"], na_c)
    row = voting_db.get_pending_reveal_row(na_e["id"], fahad["id"],
                                           "NA")
    check("the retry reconciles instead of resending (success)",
          ok and row["status"] == "committed")
    check("the original secret and commitment were NOT overwritten",
          row["encrypted_secret"] == secret_before
          and row["commitment"] == commitment_before)
    check("no second commit transaction was sent",
          svc.w3.eth.get_transaction_count(f_addr) == nonce_before)

    # ---- D2: re-commit refused while the original is unconfirmed
    ok_i, _mi = voting_db.add_pending_reveal(
        pa_e["id"], sakina["id"], "PA", "SENTINEL-SECRET",
        "0x" + "ab" * 32, commit_tx_hash="0x" + "de" * 32,
        status="sent_unconfirmed")
    assert ok_i, _mi
    ok, msg, _x = vs.cast_vote(sakina["id"], "PB-13",
                               pa_e["id"], pa_c)
    row = voting_db.get_pending_reveal_row(pa_e["id"],
                                           sakina["id"], "PA")
    check("re-commit is refused while the original is unconfirmed",
          not ok and "still confirming" in msg)
    check("the stored secret was NOT overwritten by the refusal",
          row["encrypted_secret"] == "SENTINEL-SECRET")
    check("the row's status and hash are untouched by the refusal",
          row["status"] == "sent_unconfirmed"
          and row["commit_tx_hash"] == "0x" + "de" * 32)
    with voting_db.get_connection() as conn:
        conn.execute("DELETE FROM pending_reveals WHERE id=?",
                     (row["id"],))
        conn.commit()

    # ---- D3: failed reveal is retried and counted exactly once
    ok, _m, _x = vs.cast_vote(sakina["id"], "PB-13",
                              pa_e["id"], pa_c)
    check("the second voter commits her PA vote", ok)
    ok, _m = es.stop_election(na_e["id"])
    check("Stop succeeds (Reveal phase)", ok)

    orig_send = svc.send_transaction
    armed2 = {"on": True}

    def flaky_send(fn, from_addr, private_key=None):
        if armed2["on"]:
            armed2["on"] = False
            raise RuntimeError("simulated RPC failure")
        return orig_send(fn, from_addr, private_key)

    svc.send_transaction = flaky_send
    try:
        reveal_service.reveal_all(na_e["id"])
    finally:
        svc.send_transaction = orig_send
    row = voting_db.get_pending_reveal_row(na_e["id"], fahad["id"],
                                           "NA")
    check("a failed reveal leaves the row marked 'reveal_failed' "
          "(audit-4 fix 2: its own status, not plain 'failed')",
          row["status"] == "reveal_failed"
          and contract.functions.candidateVoteCount(1, na_c).call()
          == 0)
    summary = reveal_service.reveal_all(na_e["id"])
    row = voting_db.get_pending_reveal_row(na_e["id"], fahad["id"],
                                           "NA")
    check("Reveal & Count RETRIES the failed reveal and counts it",
          summary["revealed"] == 1 and row["status"] == "revealed"
          and contract.functions.candidateVoteCount(1, na_c).call()
          == 1)
    reveal_service.reveal_all(na_e["id"])
    check("running Reveal & Count again never double-counts",
          contract.functions.candidateVoteCount(1, na_c).call() == 1)
    reveal_service.reveal_all(pa_e["id"])
    reveal_service.reveal_all(pa_e["id"])
    check("the PA vote is counted exactly once across reruns",
          contract.functions.candidateVoteCount(1, pa_c).call() == 1)

    ok, _m = es.finalize_sepolia(na_e["id"])
    check("Finalize succeeds once every vote is revealed", ok)

    # ---- D5: constituency correction re-syncs inside Setup
    with nadra_db.get_connection() as conn:
        conn.execute("UPDATE citizens SET constituency='NA-255',"
                     " provincial_constituency='PB-14'"
                     " WHERE cnic='54401-5555555-5'")
        conn.commit()
    vs.sync_voters_from_nadra()
    check("the local voter row carries the corrected halqas",
          voter_of("54401-5555555-5")["constituency"] == "NA-255")
    ok, _m = es.create_election("Audit3 Election 2", "NA",
                                "sepolia", 2, address)
    assert ok, _m
    ok, _m = es.create_election("Audit3 Election 2 (PA)", "PA",
                                "sepolia", 2, address)
    assert ok, _m
    na2 = _election_by_title("Audit3 Election 2")
    pa2 = _election_by_title("Audit3 Election 2 (PA)")
    na2_c = add(na2, "New Halqa NA", "Party A", "Star", "NA-255")
    pa2_c = add(pa2, "New Halqa PA", "Party C", "Moon", "PB-14")
    ok, res = wallet_service.provision_wallet(svc, na2,
                                              fahad["id"])
    check("Provision in Setup re-registers the corrected halqas",
          ok and isinstance(res, dict) and res.get("resynced"))
    check("the contract now stores the NEW NA halqa",
          contract.functions.voterConstituencyOf(f_addr, 0).call()
          == "NA-255")
    check("the contract now stores the NEW PA halqa",
          contract.functions.voterConstituencyOf(f_addr, 1).call()
          == "PB-14")

    ok, _m = es.start_election(na2["id"])
    check("second election starts", ok)
    ok, _m, _x = vs.cast_vote(fahad["id"], "NA-255",
                              na2["id"], na2_c)
    check("the voter can vote in the NEW NA halqa", ok)
    ok, _m, _x = vs.cast_vote(fahad["id"], "PB-14",
                              pa2["id"], pa2_c)
    check("the voter can vote in the NEW PA halqa", ok)

    # ---- D6: after Start, neither re-sync nor candidate adds move
    with voting_db.get_connection() as conn:
        conn.execute("UPDATE voters SET constituency='NA-256',"
                     " provincial_constituency='PB-15' WHERE id=?",
                     (fahad["id"],))
        conn.commit()
    ok, msg = wallet_service.provision_wallet(svc, na2,
                                              fahad["id"])
    check("post-Start Provision reports the update as PENDING",
          not ok and "pending" in str(msg).lower())
    check("on-chain halqas are unchanged by the refused re-sync",
          contract.functions.voterConstituencyOf(f_addr, 0).call()
          == "NA-255"
          and contract.functions.voterConstituencyOf(f_addr, 1)
          .call() == "PB-14")
    ok_c, _mc, _tc = es.add_candidate_onchain(
        svc, na2, "Late Candidate", "Party L", "Star", "NA-255",
        "NA", candidate_id=9999, photo_ref="")
    check("on-chain candidate add after Start is refused",
          not ok_c)
    with voting_db.get_connection() as conn:
        conn.execute("UPDATE voters SET constituency='NA-255',"
                     " provincial_constituency='PB-14' WHERE id=?",
                     (fahad["id"],))
        conn.commit()

    ok, _m = es.stop_election(na2["id"])
    assert ok, _m
    reveal_service.reveal_all(na2["id"])
    reveal_service.reveal_all(pa2["id"])
    check("the NEW-halqa votes reveal and count (NA and PA)",
          contract.functions.candidateVoteCount(2, na2_c).call() == 1
          and contract.functions.candidateVoteCount(2, pa2_c)
          .call() == 1)
    ok, _m = es.finalize_sepolia(na2["id"])
    check("second election finalizes", ok)

    # ---- D7: a failed deployment is never reported as success
    class _BadReceipt:
        status = 0
        contractAddress = "0x0000000000000000000000000000000000000000"

    orig_wait2 = svc.wait_receipt
    svc.wait_receipt = lambda tx, timeout=None: _BadReceipt()
    raised = False
    try:
        svc.deploy(owner)
    except RuntimeError:
        raised = True
    finally:
        svc.wait_receipt = orig_wait2
    check("deploy() raises on a status-0 deployment receipt",
          raised)


# ----------------------------------------------------------------------
def section_e_officer_recovery_db():
    print("== E. Officer photo recovery, DB level (fix 8) ==")
    photo = os.path.join(config.NADRA_PHOTOS_DIR, "officer.jpg")
    os.makedirs(config.NADRA_PHOTOS_DIR, exist_ok=True)
    nadra_db.set_officer("Fahad Umrani", "officer.jpg")
    check("the officer CNIC resolves from the citizens register",
          nadra_db.officer_cnic() == "54401-5555555-5")
    with open(photo, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    ok, _m = nadra_db.recover_officer_photo(
        "54401-5555555-5", _dummy_image("recovery_src.jpg"))
    check("recovery is refused while the photograph is present",
          not ok and nadra_db.officer_photo_abspath() is not None)
    os.remove(photo)
    check("record exists but photo missing: login precondition gone",
          nadra_db.get_officer() is not None
          and nadra_db.officer_photo_abspath() is None)
    ok, _m = nadra_db.recover_officer_photo(
        "54401-1111111-1", _dummy_image("recovery_src2.jpg"))
    check("recovery with a WRONG CNIC is refused", not ok)
    check("the refused attempt is written to the Security & Log",
          len(_log_rows("officer_photo_recovery_failed")) >= 1)
    check("the photograph is still missing after the refusal",
          nadra_db.officer_photo_abspath() is None)
    ok, _m = nadra_db.recover_officer_photo(
        "5440155555555", _dummy_image("recovery_src3.jpg"))
    check("recovery with the officer's own CNIC (unhyphenated) "
          "succeeds", ok)
    check("the photograph is restored for login",
          nadra_db.officer_photo_abspath() is not None)
    rows = nadra_db.get_connection().execute(
        "SELECT COUNT(*) FROM nadra_officer").fetchone()[0]
    officer = nadra_db.get_officer()
    check("still exactly ONE officer row, name unchanged",
          rows == 1 and officer["name"] == "Fahad Umrani")
    check("the successful recovery is written to the Security & Log",
          len(_log_rows("officer_photo_recovered")) == 1)
    with nadra_db.get_connection() as conn:
        conn.execute("DELETE FROM nadra_officer")
        conn.commit()
    ok, _m = nadra_db.recover_officer_photo(
        "54401-5555555-5", _dummy_image("recovery_src4.jpg"))
    check("recovery with NO officer record is refused and creates "
          "nothing", not ok and nadra_db.get_officer() is None)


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


def _all_widgets(root):
    found = [root]
    for child in root.winfo_children():
        found.extend(_all_widgets(child))
    return found


def section_f_officer_recovery_gui():
    print("== F. Officer recovery in the NADRA login window ==")
    import tkinter as tk

    import nadra_desktop as nd

    try:
        probe = tk.Tk()
        probe.destroy()
    except tk.TclError:
        print("  [SKIP] no display - GUI checks skipped")
        return

    # Officer record exists, photograph file missing -> recovery.
    nadra_db.set_officer("Fahad Umrani", "officer.jpg")
    photo = os.path.join(config.NADRA_PHOTOS_DIR, "officer.jpg")
    if os.path.exists(photo):
        os.remove(photo)
    login = nd.NadraLogin()
    buttons = [w.cget("text") for w in _all_widgets(login)
               if w.winfo_class() == "Button"]
    check("the window is NOT in setup mode (a record exists)",
          login._setup_mode is False)
    check("the window offers the guarded recovery path",
          login._recovery_mode is True
          and "Recover Officer Photo" in buttons)
    login.destroy()

    opened = []

    class FakeApp:
        def __init__(self):
            opened.append(True)

        def mainloop(self):
            pass

    orig_app = nd.NadraApp
    orig_capture = nd._capture_face_photo
    orig_verify = face_service.verify_against_nadra_photo
    nd.NadraApp = FakeApp
    nd._capture_face_photo = lambda parent: b"live-bytes"
    try:
        login = nd.NadraLogin()
        login._recovery_cnic.insert(0, "54401-1111111-1")  # wrong
        with _MsgBox(nd.messagebox) as box:
            login._recover_officer_photo()
        check("GUI recovery with a wrong CNIC is refused",
              "Recovery Refused" in box.texts()
              and nadra_db.officer_photo_abspath() is None)
        login._recovery_cnic.delete(0, "end")
        login._recovery_cnic.insert(0, "54401-5555555-5")
        face_service.verify_against_nadra_photo = (
            lambda path, data: (True, "match:distance=0.1000"))
        # Audit-4 fix 3: a successful LEGACY (no-code) recovery
        # now requires the officer to set a recovery code before
        # continuing, via simpledialog - stub it here (the same
        # pattern as tests/test_audit4_fixes.py), otherwise the
        # modal prompt blocks this suite forever.
        class _FakeDialog:
            @staticmethod
            def askstring(*a, **kw):
                return "recovery-code-1"

        orig_dialog = nd.simpledialog
        nd.simpledialog = _FakeDialog
        try:
            with _MsgBox(nd.messagebox):
                login._recover_officer_photo()
        finally:
            nd.simpledialog = orig_dialog
        check("GUI recovery restores the photo and login opens "
              "the app", nadra_db.officer_photo_abspath() is not None
              and opened == [True])
    finally:
        face_service.verify_against_nadra_photo = orig_verify
        nd._capture_face_photo = orig_capture
        nd.NadraApp = orig_app


# ----------------------------------------------------------------------
def main():
    init_db.init_all()
    section_a_candidate_validation()
    section_b_csrf_logging()
    section_c_pa_heading()
    section_d_onchain()
    section_e_officer_recovery_db()
    section_f_officer_recovery_gui()
    print(f"\nAll {len(PASSED)} audit-3 fix checks passed.")


if __name__ == "__main__":
    main()

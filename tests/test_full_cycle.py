"""Full-cycle end-to-end test: one complete Sepolia election, driven
through the REAL surfaces - Admin desktop handlers, the voter website
over HTTP (Flask test client), and the contract on an in-memory chain.

Cycle: create election -> add candidates -> NADRA sync + website login ->
provision (fund + register) -> Start Voting -> CAST VOTE on the
website -> Stop/Reveal -> Reveal & Count -> verified results ->
Finalize/Closed.

Needs a display for the Admin window (on Windows this is automatic;
on Linux run under xvfb-run). Uses temporary databases and a temp
voter-key file; real data untouched.
Run from the project root:  python tests/test_full_cycle.py
"""
import hashlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VOTING_KEY"] = "full-cycle-secret-0123456789abcdef"
os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="voting_cycle_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")
# Audit-4 repair: the Admin candidate flow copies photo/symbol
# files into CANDIDATE_PHOTOS_DIR - without this redirect the
# suite wrote its 8-byte stub images over the REAL shipped
# candidate images in data/candidate_photos/ (the source of the
# invalid stubs the fourth audit found). Real data stays
# untouched, as this suite's header promises.
config.CANDIDATE_PHOTOS_DIR = os.path.join(_tmp, "candidate_photos")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import election_service as es  # noqa: E402
from services import results_service, wallet_service  # noqa: E402

wallet_service.KEYS_PATH = os.path.join(_tmp, "voter_keys.enc")

PASSED = []

import re as _re


def _csrf(client, url="/login"):
    """Fetch a page and extract its CSRF token for the next POST."""
    html = client.get(url).get_data(as_text=True)
    m = _re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
    return m.group(1) if m else ""



def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name
def wait_chain(app, timeout=120):
    """Wait for an Admin GUI chain operation to finish. The handlers
    now run blockchain work on a background thread and hold
    app._chain_busy until the UI-thread completion callback has run;
    polling app.update() both waits and delivers that callback."""
    import time
    deadline = time.time() + timeout
    while app._chain_busy:
        app.update()
        if time.time() > deadline:
            raise TimeoutError("Admin chain operation did not finish")
        time.sleep(0.005)
    app.update()




def run_tests():
    init_db.init_all()

    from web3.providers.eth_tester import EthereumTesterProvider
    from web3_service import Web3Service
    svc = Web3Service(provider=EthereumTesterProvider())
    es.set_web3_service(svc)
    owner = svc.w3.eth.accounts[0]
    address, _ = svc.deploy(owner)
    ok, msg = es.create_election("General Election 2026", "NA",
                                 "sepolia", 1, address)
    check("sepolia election created on-chain", ok)
    e = voting_db.get_elections("sepolia")[0]
    eid = e["id"]

    import admin_desktop
    app = admin_desktop.AdminApp()
    app._svc = svc
    app._refresh_elections()
    app.update_idletasks(); app.update()
    key_c = next(k for k, v in app._emap.items() if v["id"] == eid)
    app.c_election.set(key_c)
    # Candidate photo + symbol image are REQUIRED in the Admin form
    # (audit fix) - give the form real files to point at.
    _img = os.path.join(_tmp, "cand.png")
    with open(_img, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
    for nm, pt, sy in [("Ali Nawaz", "Party A", "Star"),
                       ("Sara Iqbal", "Party B", "Moon")]:
        app.c_name.delete(0, "end"); app.c_name.insert(0, nm)
        app.c_party.delete(0, "end"); app.c_party.insert(0, pt)
        app.c_symbol.delete(0, "end"); app.c_symbol.insert(0, sy)
        app.c_const.delete(0, "end"); app.c_const.insert(0, "NA-254")
        app.c_photo.delete(0, "end"); app.c_photo.insert(0, _img)
        app.c_symbol_img.delete(0, "end"); app.c_symbol_img.insert(0, _img)
        app._add_candidate()
        wait_chain(app)
    cands = voting_db.get_candidates(eid)
    check("2 candidates added via Admin GUI, on-chain",
          len(cands) == 2 and es.get_onchain_candidate_count(svc, e) == 2)
    cid = cands[0]["id"]

    import app as webapp
    client = webapp.app.test_client()
    from services import voter_service as vs
    created, _skipped, _existing = vs.sync_voters_from_nadra()
    check("voter accounts synced from NADRA (no web registration)",
          created >= 1)
    # Website login is CNIC + face now (password login removed): the
    # citizen needs a NADRA photo, and the face engine is stubbed to a
    # deterministic match - the real DeepFace engine is verified
    # separately (it is not installed in this environment).
    from services import face_service
    _citizen = nadra_db.get_citizen("35202-0000011-1")
    _photo_src = os.path.join(_tmp, "nadra_photo_src.jpg")
    with open(_photo_src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")  # content irrelevant: stubbed
    _ok_photo, _msg_photo = nadra_db.attach_photo(_citizen["id"],
                                                  _photo_src)
    check("NADRA photo attached for the website face login", _ok_photo)
    _orig_verify = face_service.verify_against_nadra_photo
    face_service.verify_against_nadra_photo = (
        lambda path, data: (True, "match:distance=0.1000"))
    try:
        r = client.post(
            "/login", data={"csrf_token": _csrf(client), 
                "cnic": "35202-0000011-1",
                "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    finally:
        face_service.verify_against_nadra_photo = _orig_verify
    check("website face login redirects to ballots", r.status_code == 302)

    key_bc = next(k for k, v in app._emap_bc.items() if v["id"] == eid)
    app.bc_sel.set(key_bc)
    app._provision_wallets()
    wait_chain(app)
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("35202-0000011-1"))
    w = voting_db.get_wallet(voter["id"])
    contract = svc.get_contract(address)
    check("provision funds + registers the voter wallet (GUI)",
          w["status"] == "registered")
    check("voter registered on-chain",
          contract.functions.isRegistered(w["address"]).call())

    app._bc_phase("start")
    wait_chain(app)
    check("Start Voting sets phase Voting",
          contract.functions.getPhase(1).call() == 1)

    # The website process has NO Admin-injected service in production;
    # simulate that: it must build its own (lazy path).
    import web3_service
    es.set_web3_service(None)
    orig = web3_service.Web3Service
    web3_service.Web3Service = lambda: svc
    try:
        r = client.get(f"/ballot/{eid}")
        check("ballot page lists the candidates",
              r.status_code == 200 and b"Ali Nawaz" in r.data)
        r = client.post(f"/vote/{eid}", data={"csrf_token": _csrf(client, f"/ballot/{eid}"), "candidate_id": str(cid)},
                        follow_redirects=True)
        check("website vote returns the receipt page",
              r.status_code == 200)
    finally:
        web3_service.Web3Service = orig
    check("vote commitment recorded on-chain",
          contract.functions.hasCommitted(1, w["address"], 0).call())

    app._bc_phase("stop")
    wait_chain(app)
    check("Stop sets phase Reveal",
          contract.functions.getPhase(1).call() == 2)
    app.rv_sel.set(key_c)
    app._refresh_reveals()
    app._do_reveal()
    wait_chain(app)
    check("Reveal & Count counts the vote on-chain",
          contract.functions.candidateVoteCount(1, cid).call() == 1)

    ok_r, res_r = results_service.results_for_election(eid)
    check("verified results show the 1-0 tally",
          ok_r and any(row[4] == 1 for row in res_r["rows"])
          and any(row[4] == 0 for row in res_r["rows"]))

    app._bc_phase("finalize")
    wait_chain(app)
    check("Finalize closes the election (phase + local status)",
          contract.functions.getPhase(1).call() == 3
          and voting_db.get_election(eid)["status"] == "closed")
    r = client.get("/results")
    check("website /results page loads", r.status_code == 200)
    app.destroy()

    print(f"\nAll {len(PASSED)} full-cycle checks passed.")


if __name__ == "__main__":
    run_tests()

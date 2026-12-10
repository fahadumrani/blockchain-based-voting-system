"""Tests for the two "crazy" features (2026-10-31): the face-scan
animation on the login page, and the downloadable 'I Voted' badge.

The badge is EARNED: its route answers only for a voter who truly
has a vote in that election. Where Pillow is missing the badge
service declines gracefully (returns None) and the route redirects
instead of erroring - the tests assert whichever behavior matches
this interpreter, and the real PNG generation is proven separately
in the face venv (Pillow present).

Run from the project root:
    xvfb-run -a python tests/test_crazy_features.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="crazy_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "photos")
config.CANDIDATE_PHOTOS_DIR = os.path.join(_tmp, "candidate_photos")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import badge_service, voter_service  # noqa: E402

PASSED = []
FAHAD_CNIC = "35202-0000023-5"


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def main():
    print("Crazy-features tests (scan animation + I Voted badge):")
    init_db.init_all()
    voter_service.sync_voters_from_nadra()

    import app as webapp
    client = webapp.app.test_client()

    # --- #2: the login page carries the scan animation ---
    resp = client.get("/login")
    html = resp.get_data(as_text=True)
    check("login page renders", resp.status_code == 200)
    check("scan overlay markup is present",
          'id="scanOverlay"' in html and 'class="scan-line"' in html)
    check("the scanning status sequence is wired",
          "Scanning facial features" in html
          and "Matching with your NADRA record" in html)
    check("the login form is hooked for the submit animation",
          'id="loginForm"' in html and 'id="loginBtn"' in html)

    # --- #5: the badge service degrades or produces, honestly ---
    try:
        import PIL  # noqa: F401
        pillow_here = True
    except Exception:
        pillow_here = False
    png = badge_service.make_badge("Test Voter", "Some Election",
                                   "NA", "2026-10-31")
    if pillow_here:
        check("with Pillow, the badge is a real PNG",
              png is not None and png[:8] == b"\x89PNG\r\n\x1a\n")
    else:
        check("without Pillow, the badge service declines (None)",
              png is None)

    # --- the badge route: earned only ---
    ok, _ = voting_db.create_election(
        "Badge Election NA", "NA", mode="sepolia", onchain_id=93,
        contract_address="0x00000000000000000000000000000000000000EE")
    eid = voting_db.get_elections()[0]["id"]
    voting_db.add_candidate(eid, "Cand", "Party", "Bat", "NA-254")
    cand = voting_db.get_candidates(eid)[0]
    fahad = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic(FAHAD_CNIC))

    resp = client.get(f"/badge/{eid}")
    check("a logged-out visitor is sent to login",
          resp.status_code == 302 and "/login" in resp.headers["Location"])

    with client.session_transaction() as sess:
        sess["voter_id"] = fahad["id"]
    resp = client.get(f"/badge/{eid}")
    check("a voter who has NOT voted gets no badge (redirected)",
          resp.status_code == 302 and "/badge" not in resp.headers.get("Location", ""))

    # A vote is now a committed Sepolia commitment: the encrypted
    # pending-reveal row is what earns the badge (the local votes
    # table was removed with local mode).
    ok_pr, _m = voting_db.add_pending_reveal(
        eid, fahad["id"], "NA", "encrypted-blob", "ab" * 32,
        "0xtxhash", status="committed")
    assert ok_pr, _m
    resp = client.get(f"/badge/{eid}")
    if pillow_here:
        check("after voting, the badge downloads as a PNG",
              resp.status_code == 200
              and resp.data[:8] == b"\x89PNG\r\n\x1a\n")
    else:
        check("after voting, no Pillow means a graceful redirect "
              "(never a 500)",
              resp.status_code == 302)

    check("an unknown election is a clean 404",
          client.get("/badge/999999").status_code == 404)

    # --- the ballots page offers the badge next to the receipt ---
    voting_db.set_election_status(eid, "active")
    resp = client.get("/ballots")
    html = resp.get_data(as_text=True)
    check("My Ballots shows the Badge link for the voted election",
          f"/badge/{eid}" in html and "Receipt" in html)

    # --- the receipt template carries the badge button ---
    tpl = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "templates", "receipt.html"),
        encoding="utf-8").read()
    check("receipt page template has the badge button",
          "url_for('badge'" in tpl and "I Voted" in tpl)

    print(f"\nAll {len(PASSED)} crazy-features tests passed.")


if __name__ == "__main__":
    main()

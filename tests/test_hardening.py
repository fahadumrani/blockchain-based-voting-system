"""Tests for the hosting-hardening batch (2026-10-31):
F-1 secret key, F-3 login lockout, F-6 CSRF, F-7 upload cap.
(The F-2 liveness step was built and then REMOVED the same day at
the owner's order; the last check proves its route is gone.)

Run from the project root:
    xvfb-run -a python tests/test_hardening.py
Uses temporary databases so real data is never touched.
"""
import io
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="hardening_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "photos")
config.CANDIDATE_PHOTOS_DIR = os.path.join(_tmp, "candidate_photos")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import face_service, voter_service  # noqa: E402
import app as webapp  # noqa: E402

PASSED = []
CNIC = "54401-1111111-1"  # Muhammad Akram, adult, NA-262


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def _csrf(client, url="/login"):
    html = client.get(url).get_data(as_text=True)
    m = re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
    return m.group(1) if m else ""


def main():
    print("Hosting-hardening tests:")
    init_db.init_all()

    # ---------- F-1: the secret key ----------
    check("the secret key is NOT the old hard-coded demo value",
          config.SECRET_KEY != "college-exhibition-demo-secret-key")
    check("the secret key is long and random",
          len(config.SECRET_KEY) >= 32)
    env = dict(os.environ, FLASK_SECRET_KEY="env-provided-key-123")
    out = subprocess.run(
        [sys.executable, "-c",
         "import config; print(config.SECRET_KEY)"],
        capture_output=True, text=True, env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    check("FLASK_SECRET_KEY from the environment wins",
          out.stdout.strip() == "env-provided-key-123")

    # ---------- fixture: a synced voter with a NADRA photo ----------
    src = os.path.join(_tmp, "dummy.jpg")
    with open(src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    cit = nadra_db.get_citizen(CNIC)
    ok, _ = nadra_db.attach_photo(cit["id"], src)
    check("fixture photo attached", ok)
    voter_service.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(nadra_db.hash_cnic(CNIC))
    check("fixture voter synced", voter is not None)
    h = voter["cnic_hash"]

    # ---------- F-3: lockout counters ----------
    for _ in range(4):
        tripped = voting_db.record_login_failure(h)
    check("four failures do not lock yet",
          not tripped and voting_db.login_lock_seconds(h) == 0)
    tripped = voting_db.record_login_failure(h)
    check("the fifth failure trips the lockout",
          tripped and voting_db.login_lock_seconds(h) > 0)
    voting_db.clear_login_failures(h)
    check("clearing removes the lock",
          voting_db.login_lock_seconds(h) == 0)

    # ---------- F-3: lockout inside login_with_face ----------
    orig_verify = face_service.verify_against_nadra_photo
    try:
        face_service.verify_against_nadra_photo = (
            lambda p, d: (False, "no_match:distance=0.9900"))
        for _ in range(5):
            v, err = voter_service.login_with_face(CNIC, b"img")
        check("repeated mismatches end in refusal", v is None)
        face_service.verify_against_nadra_photo = (
            lambda p, d: (True, "match:distance=0.1000"))
        v, err = voter_service.login_with_face(CNIC, b"img")
        check("even a MATCHING face is refused while locked",
              v is None and "band hai" in err)
        voting_db.clear_login_failures(h)
        v, err = voter_service.login_with_face(CNIC, b"img")
        check("after clearing, the same face logs in",
              v is not None and err is None)
    finally:
        face_service.verify_against_nadra_photo = orig_verify

    # ---------- F-6/F-7: the website gates ----------
    client = webapp.app.test_client()
    check("upload cap is 5 MB",
          webapp.app.config["MAX_CONTENT_LENGTH"] == 5 * 1024 * 1024)
    r = client.post("/login", data={"cnic": CNIC})
    check("a POST without a CSRF token is turned away",
          r.status_code == 302 and "/login" in r.headers["Location"])
    big = io.BytesIO(b"x" * (5 * 1024 * 1024 + 10))
    r = client.post("/login", data={
        "cnic": CNIC, "csrf_token": _csrf(client),
        "live_photo_file": (big, "big.jpg")})
    check("an oversized upload is refused (413)",
          r.status_code == 413)

    try:
        face_service.verify_against_nadra_photo = (
            lambda p, d: (True, "match:distance=0.1000"))
        r = client.post("/login", data={
            "cnic": CNIC, "csrf_token": _csrf(client),
            "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    finally:
        face_service.verify_against_nadra_photo = orig_verify
    check("website login completes straight to ballots",
          r.status_code == 302 and "/ballots" in r.headers["Location"])

    # vote CSRF: no token -> refused; token -> gate passes
    ok, _ = voting_db.create_election(
        "Hardening Election", "NA", mode="sepolia", onchain_id=95,
        contract_address="0x00000000000000000000000000000000000000FF")
    eid = voting_db.get_elections()[0]["id"]
    voting_db.add_candidate(eid, "Cand", "Party", "Bat", "NA-262")
    cid = voting_db.get_candidates(eid)[0]["id"]
    voting_db.set_election_status(eid, "active")
    r = client.post(f"/vote/{eid}", data={"candidate_id": str(cid)})
    check("a vote POST without a CSRF token is refused",
          r.status_code == 302)
    r = client.post(f"/vote/{eid}", data={
        "candidate_id": str(cid),
        "csrf_token": _csrf(client, f"/ballot/{eid}")},
        follow_redirects=True)
    check("a vote POST with a token passes the CSRF gate",
          b"Session expired" not in r.data)

    # ---------- liveness: removed at the owner's order ----------
    r = client.get("/liveness")
    check("the /liveness route no longer exists (404)",
          r.status_code == 404)

    print(f"\nAll {len(PASSED)} hardening tests passed.")


if __name__ == "__main__":
    main()

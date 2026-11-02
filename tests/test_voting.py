"""Voter-service tests for the Sepolia-only system.

REWRITTEN in the 2026-11-02 audit fix pass. The old suite tested
the V1 local ledger (register_voter/login_voter with passwords and
cast_vote_local) - all of that code was REMOVED with local mode
(audit items M1/M2), so those checks are gone with their subject.
What this suite pins now:

  - voter accounts come ONLY from the NADRA sync (no registration,
    no password column anywhere);
  - a re-sync refreshes BOTH halqas of an existing voter (M7);
  - CNIC + face login outcomes, with the keyed CNIC hash recorded
    on every Security & Log row (H4) and the append-only triggers
    enforcing it (H5);
  - the 5-fail / 10-minute lockout;
  - local-mode creation and voting are refused everywhere.

The end-to-end Sepolia journey (provision, cast, reveal, results)
is covered by tests/test_dual_ballot_onchain.py and
tests/test_full_cycle.py. The face engine itself is stubbed here;
the real DeepFace engine is verified separately.

Run from the project root:  python tests/test_voting.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="voting_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")

from database import nadra_db, voting_db  # noqa: E402
from services import election_service, face_service, voter_service as vs

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def main():
    print("Voter-service checks (Sepolia-only, NADRA-driven):")
    nadra_db.init_db()
    voting_db.init_db()

    today = date.today()
    dob_18 = (today - timedelta(days=18 * 365 + 5)).isoformat()
    ok, _ = nadra_db.add_citizen("54401-6123456-1", "Ghulam Mustafa",
                                 "1988-02-14", "0316-2541111", "NA-254",
                                 "PB-13")
    assert ok
    ok, _ = nadra_db.add_citizen("54401-6234567-2", "Sakina Bibi",
                                 dob_18, "0317-2542222", "NA-262")
    assert ok
    ok, _ = nadra_db.add_citizen("54401-6999999-9", "Young Citizen",
                                 "2015-01-01", "0316-9999999", "NA-254")
    assert ok

    # --- accounts come from the NADRA sync only ---
    created, skipped, _existing = vs.sync_voters_from_nadra()
    check("sync creates accounts for adult citizens only",
          created == 2 and skipped == 1)
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("54401-6123456-1"))
    check("the synced voter carries both halqas",
          voter["constituency"] == "NA-254"
          and voter["provincial_constituency"] == "PB-13")
    cols = [r[1] for r in voting_db.get_connection().execute(
        "PRAGMA table_info(voters)")]
    check("the voters table has NO password column (M2)",
          "password" not in cols)
    check("no password helpers remain in the service layer",
          not hasattr(vs, "register_voter")
          and not hasattr(vs, "login_voter")
          and not hasattr(voting_db, "verify_password"))

    # --- re-sync refreshes BOTH halqas (M7) ---
    row = nadra_db.get_citizen("54401-6123456-1")
    nadra_db.update_citizen(row["id"], "54401-6123456-1",
                            "Ghulam Mustafa", "1988-02-14",
                            "0316-2541111", "NA-255", "PB-14")
    vs.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("54401-6123456-1"))
    check("re-sync refreshes the NA halqa AND the provincial halqa",
          voter["constituency"] == "NA-255"
          and voter["provincial_constituency"] == "PB-14")
    nadra_db.update_citizen(row["id"], "54401-6123456-1",
                            "Ghulam Mustafa", "1988-02-14",
                            "0316-2541111", "NA-254", "PB-13")
    vs.sync_voters_from_nadra()

    # --- halqa per ballot ---
    check("NA ballot uses the NA halqa",
          vs.halqa_for_ballot("NA-254", "PB-13", "NA") == "NA-254")
    check("PA ballot uses the provincial halqa",
          vs.halqa_for_ballot("NA-254", "PB-13", "PA") == "PB-13")
    check("PA ballot without a subai halqa is NO-HALQA",
          vs.halqa_for_ballot("NA-262", "", "PA") == "NO-HALQA")

    # --- face login outcomes (engine stubbed) ---
    citizen = nadra_db.get_citizen("54401-6123456-1")
    src = os.path.join(_tmp, "photo.jpg")
    with open(src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    ok_photo, _ = nadra_db.attach_photo(citizen["id"], src)
    check("NADRA photo attached for login tests", ok_photo)

    orig_verify = face_service.verify_against_nadra_photo
    try:
        face_service.verify_against_nadra_photo = (
            lambda p, d: (True, "match:distance=0.1000"))
        v, err = vs.login_with_face("54401-6123456-1", b"live-bytes")
        check("a matching face logs the voter in",
              v is not None and err is None)

        face_service.verify_against_nadra_photo = (
            lambda p, d: (False, "no_match:distance=0.9000"))
        v, err = vs.login_with_face("5440161234561", b"live-bytes")
        check("a stranger's face is denied (hyphen-less CNIC works)",
              v is None and "did not match" in err)

        v, err = vs.login_with_face("54401-0000000-0", b"live-bytes")
        check("an unknown CNIC gets the NADRA-office message",
              v is None and "not found in the NADRA record" in err)
        v, err = vs.login_with_face("123", b"live-bytes")
        check("a malformed CNIC is refused by format",
              v is None and "Invalid CNIC format" in err)
        v, err = vs.login_with_face("54401-6999999-9", b"live-bytes")
        check("an under-18 citizen is blocked as ineligible",
              v is None and "Ineligible" in err)
        v, err = vs.login_with_face("54401-6123456-1", None)
        check("login without a live photo is refused",
              v is None and "live photograph is required" in err)
    finally:
        face_service.verify_against_nadra_photo = orig_verify

    # --- H4: every login event carries the keyed CNIC hash ---
    h = nadra_db.hash_cnic("54401-6123456-1")
    rows = voting_db.get_security_log(500)
    by_event = {}
    for r in rows:
        by_event.setdefault(r["event"], r)
    check("success log row carries the CNIC hash",
          by_event["voter_login"]["cnic_hash"] == h)
    check("no-match log row carries the CNIC hash",
          by_event["face_login_no_match"]["cnic_hash"] == h)
    check("no-live-photo log row carries the CNIC hash",
          by_event["face_login_no_live_photo"]["cnic_hash"] == h)
    check("underage log row carries the CNIC hash",
          by_event["underage"]["cnic_hash"]
          == nadra_db.hash_cnic("54401-6999999-9"))
    invalid_hashes = {r["cnic_hash"] for r in rows
                      if r["event"] == "invalid_cnic"}
    check("invalid-CNIC log rows carry the hash of the typed CNIC",
          nadra_db.hash_cnic("54401-0000000-0") in invalid_hashes
          and nadra_db.hash_cnic("123") in invalid_hashes)

    # --- H5: the log cannot be edited or deleted ---
    import sqlite3
    blocked = 0
    with voting_db.get_connection() as conn:
        for sql in ("UPDATE security_log SET message='x'",
                    "DELETE FROM security_log"):
            try:
                conn.execute(sql)
                conn.commit()
            except sqlite3.Error:
                blocked += 1
                conn.rollback()
    check("security_log UPDATE and DELETE are blocked by triggers",
          blocked == 2)

    # --- lockout: 5 failed matches lock the CNIC ---
    sakina = nadra_db.get_citizen("54401-6234567-2")
    nadra_db.attach_photo(sakina["id"], src)
    try:
        face_service.verify_against_nadra_photo = (
            lambda p, d: (False, "no_match:distance=0.9000"))
        for _i in range(5):
            vs.login_with_face("54401-6234567-2", b"live-bytes")
        v, err = vs.login_with_face("54401-6234567-2", b"live-bytes")
        check("after 5 failed matches the CNIC is locked",
              v is None and "locked" in err)
    finally:
        face_service.verify_against_nadra_photo = orig_verify
        voting_db.clear_login_failures(
            nadra_db.hash_cnic("54401-6234567-2"))

    # --- local mode is refused everywhere (M1) ---
    ok, _m = voting_db.create_election("Legacy", "NA", mode="local")
    check("the storage layer refuses local elections", not ok)
    ok, _m = election_service.create_election("Legacy", "NA", "local")
    check("the service layer refuses local elections", not ok)
    with voting_db.get_connection() as conn:
        conn.execute(
            "INSERT INTO elections (title, ballot_type, mode)"
            " VALUES ('Old Local', 'NA', 'local')")
        conn.commit()
    legacy = next(e for e in voting_db.get_elections()
                  if e["title"] == "Old Local")
    ok, msg, _x = vs.cast_vote(voter["id"], "NA-254", legacy["id"], 1)
    check("voting in a legacy local election is refused",
          not ok and "removed local mode" in msg)

    print(f"\nAll {len(PASSED)} voter-service checks passed.")


if __name__ == "__main__":
    main()

"""Integration tests for the voting system (services layer).

Run from the project root:  python tests/test_voting.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="voting_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import election_service, results_service  # noqa: E402
from services import voter_service as vs  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(condition)
    assert condition, name


def _seed_test_elections():
    """Create the NA/PA elections + candidates these tests vote on.

    init_db no longer seeds local test elections (removed 2026-10-30),
    so this suite sets up its own fixtures explicitly. Candidate order
    matters: the voting tests below reference ids 1-4.
    """
    voting_db.create_election("National Assembly Election 2026 (Test)", "NA")
    voting_db.create_election("Provincial Assembly Election 2026 (Test)", "PA")
    elections = voting_db.get_elections()
    na = next(e for e in elections if e["ballot_type"] == "NA")
    pa = next(e for e in elections if e["ballot_type"] == "PA")
    seed = [
        (na["id"], "Ali Raza", "Progressive Party", "Rocket", "NA-262"),
        (na["id"], "Fatima Khan", "Unity Alliance", "Star", "NA-262"),
        (na["id"], "Hassan Ahmed", "People's Front", "Eagle", "NA-263"),
        (pa["id"], "Bilal Sheikh", "Progressive Party", "Rocket", "PB-51"),
        (pa["id"], "Sana Tariq", "Unity Alliance", "Star", "PB-51"),
    ]
    for election_id, name, party, symbol, constituency in seed:
        voting_db.add_candidate(election_id, name, party, symbol,
                                constituency)


def run_tests():
    init_db.init_all()
    _seed_test_elections()
    _test_registration()
    voter = _test_login()
    na, pa = _test_voting(voter)
    _test_blockchain()
    _test_results(na)
    _test_stats(na)
    _test_nadra_crud()
    _test_mode_normalization()
    _test_persistence()
    return voter


def _test_registration():
    print("== Voter registration ==")
    ok, msg = vs.register_voter("54401-8989898-1", "pass123", "pass123")
    check("underage voter rejected", not ok and "Ineligible" in msg)
    ok, msg = vs.register_voter("99999-9999999-9", "pass123", "pass123")
    check("unknown CNIC rejected", not ok and "no NADRA record" in msg)
    ok, msg = vs.register_voter("123", "pass123", "pass123")
    check("bad CNIC format rejected", not ok and "format" in msg.lower())
    ok, msg = vs.register_voter("54401-1111111-1", "pass123", "pass123")
    check("valid voter registered", ok and "NA-262" in msg)
    ok, msg = vs.register_voter("54401-1111111-1", "pass123", "pass123")
    check("duplicate registration rejected", not ok)


def _test_login():
    print("== Login ==")
    voter, err = vs.login_voter("54401-1111111-1", "pass123")
    check("login works", voter is not None and err is None)
    _, err = vs.login_voter("54401-1111111-1", "wrongpass")
    check("wrong password rejected", err == "Incorrect password.")
    return voter


def _test_voting(voter):
    print("== Constituency isolation ==")
    na = next(e for e in voting_db.get_elections()
              if e["ballot_type"] == "NA")
    pa = next(e for e in voting_db.get_elections()
              if e["ballot_type"] == "PA")
    cands = voting_db.get_candidates(na["id"], voter["constituency"])
    check("voter sees only own-constituency candidates",
          {c["name"] for c in cands} == {"Ali Raza", "Fatima Khan"})
    ok, msg, _ = vs.cast_vote(voter["id"], voter["constituency"],
                              na["id"], 3)  # Hassan is NA-263
    check("cannot vote outside constituency", not ok)

    print("== Voting lifecycle ==")
    ok, msg, _ = vs.cast_vote(voter["id"], voter["constituency"],
                              na["id"], 1)
    check("vote on pending election rejected", not ok and "not open" in msg)
    election_service.start_election(na["id"])
    ok, msg, receipt = vs.cast_vote(voter["id"], voter["constituency"],
                                    na["id"], 1)
    check("accepted vote returns receipt",
          ok and receipt and receipt.startswith("RCP-"))
    ok, msg, _ = vs.cast_vote(voter["id"], voter["constituency"],
                              na["id"], 2)
    check("duplicate vote rejected", not ok and "already voted" in msg)

    # One vote per ballot type: NA-262 voter must NOT vote in PA...
    ok, msg, _ = vs.cast_vote(voter["id"], voter["constituency"],
                              pa["id"], 4)  # Bilal is PB-51
    check("PA vote blocked for NA-262 voter", not ok)
    # ...but a PB-51 voter CAN vote in the PA ballot.
    ok, _ = vs.register_voter("54602-5656565-7", "pass123", "pass123")
    voter_pa, _ = vs.login_voter("54602-5656565-7", "pass123")
    election_service.start_election(pa["id"])
    ok, msg, _ = vs.cast_vote(voter_pa["id"], voter_pa["constituency"],
                              pa["id"], 4)
    check("PB-51 voter can vote in PA ballot", ok)
    return na, pa


def _test_blockchain():
    print("== Blockchain ledger ==")
    import blockchain
    blocks = voting_db.get_ledger_blocks()
    check("each vote created a ledger block", len(blocks) == 2)
    valid, error = blockchain.validate_chain(blocks)
    check("ledger validates", valid and error is None)
    tampered = [dict(b) for b in blocks]
    tampered[0]["block_hash"] = "0" * 64
    valid, error = blockchain.validate_chain(tampered)
    check("tampered block detected", not valid and "hash mismatch" in error)
    broken = [dict(b) for b in blocks]
    broken[1]["previous_hash"] = "f" * 64
    valid, error = blockchain.validate_chain(broken)
    check("broken hash link detected", not valid and "previous-hash" in error)
    blob = repr(blocks)
    check("no raw CNIC on ledger", "5440111111" not in blob)
    check("no plaintext password on ledger", "pass123" not in blob)
    ok, _msg = election_service.verify_blockchain()
    check("admin verify passes on real ledger", ok)


def _test_results(na):
    print("== Results ==")
    check("results hidden while active",
          not results_service.results_visible(na["id"]))
    election_service.stop_election(na["id"])
    check("votes blocked after close", vs.cast_vote(
        1, "NA-262", na["id"], 2)[0] is False)
    ok, res = results_service.results_for_election(na["id"])
    check("results visible after close", ok and res["closed"])
    check("result total matches ledger votes", res["total"] == 1)
    check("tallied counts match ledger", res["rows"][0][4] +
          res["rows"][1][4] == res["total"] == 1)


def _test_stats(na):
    print("== Statistics ==")
    stats = election_service.election_stats(na["id"])
    check("stats computed", stats["total_votes"] == 1 and
          stats["eligible"] == 1 and stats["turnout_percent"] == 100.0)


def _test_nadra_crud():
    print("== NADRA CRUD ==")
    ok, _ = nadra_db.add_citizen("42401-8888888-8", "Test Person",
                                 "1990-02-02", "0311-8888888", "NA-103")
    check("nadra add works", ok)
    check("new citizen visible for verification",
          nadra_db.get_citizen("42401-8888888-8") is not None)
    cit = nadra_db.get_citizen("42401-8888888-8")
    ok, _ = nadra_db.update_citizen(cit["id"], "42401-8888888-8",
                                    "Test Person Edited", "1990-02-02",
                                    "0311-8888889", "NA-104")
    check("nadra edit works", ok)
    check("edit persisted", nadra_db.get_citizen(
        "42401-8888888-8")["full_name"] == "Test Person Edited")
    ok, _ = nadra_db.delete_citizen(cit["id"])
    check("nadra delete works",
          ok and nadra_db.get_citizen("42401-8888888-8") is None)
    ok, msg = nadra_db.add_citizen("54401-1111111-1", "Dup", "1990-01-01",
                                   "0300-0000000", "NA-262")
    check("duplicate CNIC rejected", not ok and "already exists" in msg)


def _test_mode_normalization():
    print("== Mode normalization (V2 fix) ==")
    # The Admin UI's combobox supplies exactly "Sepolia" (capital S); the
    # election must be created and stored with the canonical 'sepolia'.
    ok, msg = voting_db.create_election(
        "Mode Case NA (Sepolia UI string)", "NA", "Sepolia", 1,
        "0x" + "ab" * 20)
    stored = next((e["mode"] for e in voting_db.get_elections()
                   if e["title"] == "Mode Case NA (Sepolia UI string)"), None)
    check("UI 'Sepolia' string stores mode 'sepolia'",
          ok and "created" in msg.lower() and stored == "sepolia")
    # Cleanup so this V2 helper election never affects other sections.
    row = next((e for e in voting_db.get_elections()
                if e["title"] == "Mode Case NA (Sepolia UI string)"), None)
    if row:
        with voting_db.get_connection() as conn:
            conn.execute("DELETE FROM elections WHERE id=?", (row["id"],))


def _test_persistence():
    print("== Persistence (reopen connections) ==")
    check("data persists after reopen",
          nadra_db.get_citizen("54401-1111111-1") is not None and
          voting_db.get_voter_by_cnic_hash(
              nadra_db.hash_cnic("54401-1111111-1")) is not None)


if __name__ == "__main__":
    try:
        run_tests()
        print(f"\nAll {len(PASSED)} checks passed.")
    finally:
        for path in (config.NADRA_DB_PATH, config.VOTING_DB_PATH):
            try:
                os.remove(path)
            except OSError:
                pass

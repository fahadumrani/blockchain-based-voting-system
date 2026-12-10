"""Dual-ballot tests: one citizen, two halqas (NA + subai/PB).

Fahad's rule (2026-10-31): a citizen votes in BOTH assemblies -
the NA ballot from his national halqa and the PA ballot from his
provincial (subai) halqa, e.g. Naseerabad = NA-254 + PB-13. The
contract already keys commitments per ballot; these checks prove
the off-chain layers: NADRA stores both halqas, sync carries them,
eligibility is (True, True), and the same voter can cast one vote
in an NA election AND one in a PA election (never two in one).

Run from the project root:  python tests/test_dual_ballot.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="dual_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "photos")

from database import nadra_db, voting_db  # noqa: E402
from services import election_service, voter_service as vs  # noqa: E402
from services import wallet_service  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(condition)
    assert condition, name


def main():
    print("Dual-ballot checks (one citizen, NA + PA):")
    nadra_db.init_db()
    voting_db.init_db()

    # --- NADRA stores BOTH halqas ---
    ok, _ = nadra_db.add_citizen("35202-0000024-1", "Ghulam Mustafa",
                                 "1988-02-14", "0300-0000029", "NA-254",
                                 "PB-13")
    check("citizen with subai halqa saved", ok)
    row = nadra_db.get_citizen("35202-0000024-1")
    check("both halqas read back (NA-254 + PB-13)",
          row["constituency"] == "NA-254"
          and row["provincial_constituency"] == "PB-13")
    ok, msg = nadra_db.add_citizen("35202-0000029-9", "Bad Halqa",
                                   "1990-01-01", "0300-0000030", "NA-254",
                                   "XX-9")
    check("invalid provincial constituency rejected",
          not ok and "provincial constituency is invalid" in msg)
    ok, _ = nadra_db.add_citizen("35202-0000025-2", "Sakina Bibi",
                                 "1996-11-02", "0300-0000031", "NA-254")
    row2 = nadra_db.get_citizen("35202-0000025-2")
    check("subai halqa optional (khali chalega)",
          ok and row2["provincial_constituency"] == "")

    # --- halqa per ballot ---
    check("NA ballot -> NA-254",
          vs.halqa_for_ballot("NA-254", "PB-13", "NA") == "NA-254")
    check("PA ballot -> PB-13",
          vs.halqa_for_ballot("NA-254", "PB-13", "PA") == "PB-13")
    check("PA ballot, no subai halqa -> NO-HALQA (no candidates)",
          vs.halqa_for_ballot("NA-262", "", "PA") == "NO-HALQA")
    check("legacy PB-only record: PA ballot -> its PB halqa",
          vs.halqa_for_ballot("PB-24", "", "PA") == "PB-24")
    check("legacy PB-only record: NA ballot -> NO-HALQA",
          vs.halqa_for_ballot("PB-24", "", "NA") == "NO-HALQA")

    # --- sync carries both halqas; re-sync refreshes ---
    created, _, _ = vs.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("35202-0000024-1"))
    check("sync created the dual voter", created >= 1 and voter is not None)
    check("voter row carries both halqas",
          voter["constituency"] == "NA-254"
          and voter["provincial_constituency"] == "PB-13")
    nadra_db.update_citizen(row["id"], "35202-0000024-1", "Ghulam Mustafa",
                            "1988-02-14", "0300-0000029", "NA-254", "PB-14")
    vs.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("35202-0000024-1"))
    check("re-sync refreshes an existing voter's subai halqa",
          voter["provincial_constituency"] == "PB-14")
    nadra_db.update_citizen(row["id"], "35202-0000024-1", "Ghulam Mustafa",
                            "1988-02-14", "0300-0000029", "NA-254", "PB-13")
    vs.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("35202-0000024-1"))

    # --- on-chain eligibility from the voter row ---
    check("dual voter eligible for BOTH ballots",
          wallet_service.ballot_eligibility(voter) == (True, True))
    sakina = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("35202-0000025-2"))
    check("NA-only voter: NA yes, PA no",
          wallet_service.ballot_eligibility(sakina) == (True, False))

    # The casting half of the dual ballot used to run through the
    # removed local ledger. It is now proven ON-CHAIN in
    # tests/test_dual_ballot_onchain.py (commit + reveal of BOTH
    # ballots in ONE election, per-ballot counts, mismatch negatives).

    print(f"\nAll {len(PASSED)} dual-ballot checks passed.")


if __name__ == "__main__":
    main()

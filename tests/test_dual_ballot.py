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
    ok, _ = nadra_db.add_citizen("54401-6123456-1", "Ghulam Mustafa",
                                 "1988-02-14", "0316-2541111", "NA-254",
                                 "PB-13")
    check("citizen with subai halqa saved", ok)
    row = nadra_db.get_citizen("54401-6123456-1")
    check("both halqas read back (NA-254 + PB-13)",
          row["constituency"] == "NA-254"
          and row["provincial_constituency"] == "PB-13")
    ok, msg = nadra_db.add_citizen("54401-6999999-9", "Bad Halqa",
                                   "1990-01-01", "0316-9999999", "NA-254",
                                   "XX-9")
    check("invalid provincial constituency rejected",
          not ok and "provincial constituency is invalid" in msg)
    ok, _ = nadra_db.add_citizen("54401-6234567-2", "Sakina Bibi",
                                 "1996-11-02", "0317-2542222", "NA-254")
    row2 = nadra_db.get_citizen("54401-6234567-2")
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
        nadra_db.hash_cnic("54401-6123456-1"))
    check("sync created the dual voter", created >= 1 and voter is not None)
    check("voter row carries both halqas",
          voter["constituency"] == "NA-254"
          and voter["provincial_constituency"] == "PB-13")
    nadra_db.update_citizen(row["id"], "54401-6123456-1", "Ghulam Mustafa",
                            "1988-02-14", "0316-2541111", "NA-254", "PB-14")
    vs.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("54401-6123456-1"))
    check("re-sync refreshes an existing voter's subai halqa",
          voter["provincial_constituency"] == "PB-14")
    nadra_db.update_citizen(row["id"], "54401-6123456-1", "Ghulam Mustafa",
                            "1988-02-14", "0316-2541111", "NA-254", "PB-13")
    vs.sync_voters_from_nadra()
    voter = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("54401-6123456-1"))

    # --- on-chain eligibility from the voter row ---
    check("dual voter eligible for BOTH ballots",
          wallet_service.ballot_eligibility(voter) == (True, True))
    sakina = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("54401-6234567-2"))
    check("NA-only voter: NA yes, PA no",
          wallet_service.ballot_eligibility(sakina) == (True, False))

    # --- the same voter votes in BOTH elections (local mode) ---
    voting_db.create_election("NA Election (Test)", "NA")
    voting_db.create_election("PA Election (Test)", "PA")
    elections = voting_db.get_elections()
    na = next(e for e in elections if e["ballot_type"] == "NA")
    pa = next(e for e in elections if e["ballot_type"] == "PA")
    voting_db.add_candidate(na["id"], "NA Candidate", "Party A", "Sher",
                            "NA-254")
    voting_db.add_candidate(na["id"], "Doosra Halqa", "Party B", "Teer",
                            "NA-262")
    voting_db.add_candidate(pa["id"], "PB Candidate", "Party C", "Oont",
                            "PB-13")
    cands_na = voting_db.get_candidates(na["id"], "NA-254")
    cands_pa = voting_db.get_candidates(pa["id"], "PB-13")
    election_service.start_election(na["id"])
    election_service.start_election(pa["id"])

    vid = voter["id"]
    na_halqa = vs.halqa_for_ballot(voter["constituency"],
                                   voter["provincial_constituency"], "NA")
    pa_halqa = vs.halqa_for_ballot(voter["constituency"],
                                   voter["provincial_constituency"], "PA")
    ok, _, _ = vs.cast_vote(vid, na_halqa, na["id"], cands_na[0]["id"])
    check("NA vote cast (apne NA halqe ke candidate ko)", ok)
    ok, _, _ = vs.cast_vote(vid, pa_halqa, pa["id"], cands_pa[0]["id"])
    check("WAHI voter PA vote bhi de sakta hai (subai halqa)", ok)
    ok, msg, _ = vs.cast_vote(vid, na_halqa, na["id"], cands_na[0]["id"])
    check("same election me doosra vote rejected", not ok)
    other = next(c for c in voting_db.get_candidates(na["id"])
                 if c["constituency"] == "NA-262")
    voter2 = voting_db.get_voter_by_cnic_hash(
        nadra_db.hash_cnic("54401-6234567-2"))
    ok, _, _ = vs.cast_vote(voter2["id"], "NA-254", na["id"], other["id"])
    check("doosre halqe ke candidate ko vote nahi ja sakta", not ok)
    no_halqa = vs.halqa_for_ballot("NA-254", "", "PA")
    ok, _, _ = vs.cast_vote(voter2["id"], no_halqa, pa["id"],
                            cands_pa[0]["id"])
    check("bina subai halqe ke PA vote nahi ho sakta", not ok)

    print(f"\nAll {len(PASSED)} dual-ballot checks passed.")


if __name__ == "__main__":
    main()

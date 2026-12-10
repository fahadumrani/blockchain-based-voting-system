"""Dual-ballot ON-CHAIN tests + the full election journey (audit C1/H1).

Written for the 2026-11-02 audit fix pass. The first audit proved -
and Muse reproduced - that the OLD contract could never count a
PA vote: registerVoter stored ONE constituency (the NA halqa) and
revealVote compared it for BOTH ballots, so every PA reveal reverted
with "constituency mismatch". These checks execute the whole journey
through the project's own service layer on an in-memory chain:

  create NA election -> ATTACH the PA record to the SAME on-chain
  election -> add NA + PA candidates -> provision dual-halqa voters
  -> Start -> cast NA vote -> cast PA vote (same voter, one login's
  two ballots) -> Stop -> Reveal & Count -> Finalize -> Publish ->
  per-ballot totals (NA total and PA total checked SEPARATELY).

Negative checks: a PA candidate from a different halqa can never be
revealed by this voter; an NA candidate from a different halqa can
never be revealed; a voter registered NA-only cannot commit a PA
vote; Finalize is blocked while committed votes are unrevealed.

Run from the project root:  python tests/test_dual_ballot_onchain.py
Uses temporary databases so real data is never touched.
"""
import os
import secrets
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VOTING_KEY"] = "dual-ballot-onchain-test-secret-01"
os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="dual_onchain_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import election_service as es  # noqa: E402
from services import results_service, reveal_service  # noqa: E402
from services import voter_service as vs  # noqa: E402
from services import wallet_service  # noqa: E402

wallet_service.KEYS_PATH = os.path.join(_tmp, "voter_keys.enc")

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def expect_revert(fn, needle):
    """True when fn() reverts / fails with `needle` in the message,
    or its receipt status is 0."""
    try:
        result = fn()
    except Exception as exc:
        return needle.lower() in str(exc).lower()
    # svc path: a mined-but-reverted transaction reports status 0
    return result == 0


def main():
    print("Dual-ballot on-chain journey (one election, two ballots):")
    init_db.init_all()

    from web3.providers.eth_tester import EthereumTesterProvider
    from web3_service import Web3Service, compute_commitment
    svc = Web3Service(provider=EthereumTesterProvider())
    es.set_web3_service(svc)
    owner = svc.w3.eth.accounts[0]
    address, _ = svc.deploy(owner)
    contract = svc.get_contract(address)

    # --- create the NA record: creates on-chain election 1 ---
    ok, msg = es.create_election("General Election 2026", "NA",
                                 "sepolia", 1, address)
    check("NA election created on-chain", ok)
    na_e = next(e for e in voting_db.get_elections("sepolia")
                if e["ballot_type"] == "NA")

    # --- ATTACH the PA record to the SAME on-chain election (H1) ---
    ok, msg = es.create_election("General Election 2026 (PA)", "PA",
                                 "sepolia", 1, address)
    check("PA record ATTACHES to the same on-chain election",
          ok and "attached" in msg.lower())
    pa_e = next(e for e in voting_db.get_elections("sepolia")
                if e["ballot_type"] == "PA")
    check("both records share one onchain_id",
          na_e["onchain_id"] == pa_e["onchain_id"] == 1)
    check("the chain still has exactly ONE election",
          int(contract.functions.lastElectionId().call()) == 1)

    # --- a third record / same-ballot duplicate is refused ---
    ok3, _ = es.create_election("Third Wheel", "NA", "sepolia", 1,
                                 address)
    check("a third record on the same election is refused", not ok3)
    ok4, msg4 = es.create_election("Dup PA", "PA", "sepolia", 1,
                                    address)
    check("a second PA record is refused", not ok4)

    # --- candidates on both ballots (+ two wrong-halqa candidates
    # for the negative reveal checks; their halqas match NO voter,
    # so the Start pre-check is unaffected) ---
    def add(election, name, party, symbol, const):
        ok_a, _m = voting_db.add_candidate(
            election["id"], name, party, symbol, const)
        assert ok_a, _m
        cid = voting_db.get_candidates(election["id"])[-1]["id"]
        ok_c, _m2, _tx = es.add_candidate_onchain(
            svc, election, name, party, symbol, const,
            election["ballot_type"], candidate_id=cid, photo_ref="")
        assert ok_c, _m2
        return cid

    na_c = add(na_e, "NA Candidate", "Party A", "Star", "NA-254")
    na_bad = add(na_e, "Wrong Halqa NA", "Party X", "Cross", "NA-999")
    pa_c = add(pa_e, "PA Candidate", "Party C", "Moon", "PB-13")
    pa_bad = add(pa_e, "Wrong Halqa PA", "Party Y", "Cross", "PB-99")
    check("4 candidates on-chain in ONE election",
          es.get_onchain_candidate_count(svc, na_e) == 4)

    # --- sync + provision the NA-254/PB-13 voters ---
    created, _skip, _exist = vs.sync_voters_from_nadra()
    check("voters synced from NADRA", created >= 5)

    def voter_of(cnic):
        return voting_db.get_voter_by_cnic_hash(nadra_db.hash_cnic(cnic))

    fahad = voter_of("35202-0000023-5")     # NA-254 + PB-13
    sakina = voter_of("35202-0000025-2")    # NA-254 + PB-13
    # Every synced voter holds NA-254 + PB-13 (seed, owner's order
    # 2026-11-08), so EVERY one is eligible for both ballots and
    # must be registered before the dual-ballot Start pre-check
    # can pass.
    for v in voting_db.get_all_voters():
        ok_p, res_p = wallet_service.provision_wallet(svc, na_e, v["id"])
        assert ok_p, res_p
    w = voting_db.get_wallet(fahad["id"])
    check("provisioned wallet status is 'registered'",
          w["status"] == "registered")
    check("contract stores the NA halqa for ballot 0",
          contract.functions.voterConstituencyOf(w["address"], 0).call()
          == "NA-254")
    check("contract stores the PB halqa for ballot 1 (the C1 fix)",
          contract.functions.voterConstituencyOf(w["address"], 1).call()
          == "PB-13")
    check("contract stores the voter's keyed CNIC hash",
          contract.functions.voterCnicHash(w["address"]).call()
          == bytes.fromhex(fahad["cnic_hash"]))

    # --- an NA-only voter registered directly on-chain ---
    na_only = svc.w3.eth.accounts[5]
    contract.functions.registerVoter(
        na_only, "NA-254", "", True, False, b"\x22" * 32).transact(
        {"from": owner})

    # --- Start Voting (both records move together) ---
    ok, msg = es.start_election(na_e["id"])
    check("Start Voting succeeds", ok)
    check("BOTH paired records are active after Start",
          voting_db.get_election(na_e["id"])["status"] == "active"
          and voting_db.get_election(pa_e["id"])["status"] == "active")
    check("contract phase is Voting",
          contract.functions.getPhase(1).call() == 1)

    # --- the dual voter casts BOTH ballots through the service ---
    ok, msg, extra = vs.cast_vote(fahad["id"], "NA-254", na_e["id"], na_c)
    check("NA vote committed via the website service", ok)
    ok, msg, extra = vs.cast_vote(fahad["id"], "PB-13", pa_e["id"], pa_c)
    check("PA vote committed via the website service (same voter)", ok)
    ok, msg, _x = vs.cast_vote(fahad["id"], "NA-254", na_e["id"], na_c)
    check("a second NA vote is refused as a duplicate", not ok)

    # --- raw negative commits by the second voter (her wallet signs
    # directly, as a tampered client could) ---
    w2 = voting_db.get_wallet(sakina["id"])
    key2 = wallet_service.get_voter_key(w2["address"])

    def raw_commit(ballot, candidate_id):
        nonce = secrets.token_bytes(32)
        commit = compute_commitment(1, ballot, candidate_id, nonce,
                                    w2["address"])
        fn = contract.functions.commitVote(1, ballot, commit)
        tx = svc.send_transaction(fn, w2["address"], key2)
        svc.wait_receipt(tx)
        return nonce

    nonce_pa_bad = raw_commit(1, pa_bad)
    nonce_na_bad = raw_commit(0, na_bad)
    check("wrong-halqa commitments can be COMMITTED (commit is blind)",
          contract.functions.hasCommitted(1, w2["address"], 1).call()
          and contract.functions.hasCommitted(1, w2["address"], 0).call())

    # --- NA-only voter cannot commit a PA vote (negative b) ---
    check("NA-only voter cannot commit a PA vote",
          expect_revert(lambda: contract.functions.commitVote(
              1, 1, b"\x33" * 32).transact({"from": na_only}),
              "voter not eligible"))

    # --- Stop: Reveal phase on both records (H7 status) ---
    ok, msg = es.stop_election(na_e["id"])
    check("Stop succeeds", ok)
    check("BOTH records show the distinct 'reveal' status (H7)",
          voting_db.get_election(na_e["id"])["status"] == "reveal"
          and voting_db.get_election(pa_e["id"])["status"] == "reveal")

    # --- H7: a website cast in Reveal phase is refused BEFORE any
    # transaction is sent. Even if the LOCAL status is stale (set
    # back to 'active' here, simulating drift), the CONTRACT phase
    # is what counts and nothing is sent. ---
    ismail = voter_of("35202-0000027-3")
    ok, msg, _x = vs.cast_vote(ismail["id"], "NA-254", na_e["id"], na_c)
    check("cast during Reveal is refused (local status check)",
          not ok and "not open for voting" in msg)
    voting_db.set_election_status(na_e["id"], "active")  # stale local
    ok, msg, _x = vs.cast_vote(ismail["id"], "NA-254", na_e["id"], na_c)
    check("cast with a STALE local status is refused by the "
          "contract-phase check (H7)",
          not ok and "not open on the blockchain" in msg)
    check("no pending row was created for the refused cast",
          voting_db.get_pending_reveal_row(na_e["id"], ismail["id"],
                                           "NA") is None)
    ok_s, _m = es.sync_contract_phase(na_e["id"])
    check("phase sync repairs BOTH records back to 'reveal'",
          ok_s and voting_db.get_election(na_e["id"])["status"] == "reveal"
          and voting_db.get_election(pa_e["id"])["status"] == "reveal")

    # --- Finalize is BLOCKED while votes are unrevealed (guard) ---
    ok, msg = es.finalize_sepolia(na_e["id"])
    check("Finalize blocked while 2 votes are unrevealed",
          not ok and "blocked" in msg.lower() and "2" in msg)

    # --- Reveal & Count both ballots ---
    s_na = reveal_service.reveal_all(na_e["id"])
    s_pa = reveal_service.reveal_all(pa_e["id"])
    check("NA reveal counted", s_na["revealed"] == 1
          and s_na["failed"] == 0)
    check("PA reveal counted (impossible before the C1 fix)",
          s_pa["revealed"] == 1 and s_pa["failed"] == 0)
    check("NA candidate count is exactly 1 (checked separately)",
          contract.functions.candidateVoteCount(1, na_c).call() == 1)
    check("PA candidate count is exactly 1 (checked separately)",
          contract.functions.candidateVoteCount(1, pa_c).call() == 1)
    combined, _ids, _counts = contract.functions.getResults(1).call()
    check("the contract's combined total is 2 (both ballots)",
          combined == 2)

    # --- negative reveals: wrong-halqa candidates revert (a + c) ---
    def raw_reveal(ballot, candidate_id, nonce):
        fn = contract.functions.revealVote(1, ballot, candidate_id,
                                           nonce)
        tx = svc.send_transaction(fn, w2["address"], key2)
        receipt = svc.wait_receipt(tx)
        return getattr(receipt, "status", 1)

    check("PA reveal with a different PB halqa reverts (mismatch)",
          expect_revert(lambda: raw_reveal(1, pa_bad, nonce_pa_bad),
                        "constituency mismatch"))
    check("NA reveal with a different NA halqa reverts (mismatch)",
          expect_revert(lambda: raw_reveal(0, na_bad, nonce_na_bad),
                        "constituency mismatch"))

    # --- Finalize + Publish, per-ballot result totals ---
    ok, msg = es.finalize_sepolia(na_e["id"])
    check("Finalize succeeds once everything is revealed", ok)
    check("BOTH records are closed after Finalize",
          voting_db.get_election(na_e["id"])["status"] == "closed"
          and voting_db.get_election(pa_e["id"])["status"] == "closed")
    voting_db.set_results_published(na_e["id"], True)
    voting_db.set_results_published(pa_e["id"], True)
    ok_r, res_na = results_service.results_for_election(na_e["id"])
    ok_r2, res_pa = results_service.results_for_election(pa_e["id"])
    check("NA results total is 1 (per-ballot, not the combined 2)",
          ok_r and res_na["total"] == 1)
    check("PA results total is 1 (per-ballot, not the combined 2)",
          ok_r2 and res_pa["total"] == 1)

    print(f"\nAll {len(PASSED)} dual-ballot on-chain checks passed.")


if __name__ == "__main__":
    main()

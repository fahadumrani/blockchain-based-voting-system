"""Contract tests on an in-memory EVM (Eth-Tester + py-evm backend).

Proves the Solidity contract compiles and deploys, enforces phases,
eligibility, constituency and commit-reveal rules, and that the Python-side
commitment hash EXACTLY matches Solidity hashCommitment. This is a local/
mock test, distinct from live Sepolia testing.

Run:  python tests/test_sepolia.py
"""
import os
import secrets
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from eth_utils import to_checksum_address
from web3.providers.eth_tester import EthereumTesterProvider

from web3_service import Web3Service, compute_commitment

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(condition)
    assert condition, name


def _expect_revert(fn_call, needle, from_addr=None):
    """Run fn_call().transact and expect a revert containing `needle`."""
    try:
        if from_addr:
            fn_call().transact({"from": from_addr})
        else:
            fn_call().transact()
        return False
    except Exception as exc:
        return needle in str(exc)


def run_tests():
    svc = Web3Service(provider=EthereumTesterProvider())
    w3 = svc.w3
    owner, voter_a, voter_b = (w3.eth.accounts[0], w3.eth.accounts[1],
                               w3.eth.accounts[2])
    voter_c = w3.eth.accounts[3]  # never registered

    print("== Deployment & ownership ==")
    address, _ = svc.deploy(owner)
    check("contract deployed on test EVM", int(address, 16) > 0)
    check("bytecode present", svc.code_exists(address))
    c = svc.get_contract(address)
    eid = 1
    check("owner() is deployer",
          c.functions.owner().call() == to_checksum_address(owner))

    print("== Candidates (Setup only, contract-enforced) ==")
    c.functions.createElection(eid, "Demo NA Election").transact(
        {"from": owner})
    c.functions.addCandidate(eid, 1, "Ali", "photoref/ali.png", "Party A",
                             "Arrow", "NA-101", 0).transact({"from": owner})
    c.functions.addCandidate(eid, 2, "Fatima", "photoref/f.png", "Party B",
                             "Star", "NA-101", 0).transact({"from": owner})
    check("candidates added during Setup",
          c.functions.getCandidateCount(eid).call() == 2)
    c.functions.editCandidate(eid, 1, "Ali Raza", "photoref/ali.png",
                              "Party A", "Arrow", "NA-101", 0).transact(
        {"from": owner})
    check("edit allowed in Setup",
          c.functions.getCandidate(eid, 1).call()[1] == "Ali Raza")

    print("== Voter registration (owner-only, during Setup) ==")
    _hash = b"\x11" * 32  # stand-in keyed CNIC hash (bytes32)
    c.functions.registerVoter(voter_a, "NA-101", "", True, False,
                              _hash).transact({"from": owner})
    c.functions.registerVoter(voter_b, "NA-102", "", True, False,
                              _hash).transact({"from": owner})
    check("voter_a NA-eligible / not PA",
          c.functions.isEligible(voter_a, 0).call() and
          not c.functions.isEligible(voter_a, 1).call())

    print("== Phase transitions ==")
    c.functions.setPhase(eid, 1).transact({"from": owner})  # Voting
    check("phase -> Voting", c.functions.getPhase(eid).call() == 1)
    check("candidates locked after voting",
          _expect_revert(lambda: c.functions.addCandidate(
              eid, 3, "H", "x", "Y", "Z", "NA-102", 0), "candidates locked",
              owner))
    check("backward transition rejected",
          _expect_revert(lambda: c.functions.setPhase(eid, 0),
                         "Voting->Reveal only", owner))

    print("== Commitment (Python vs Solidity hash parity) ==")
    ballot = 0
    candidate_id = 1
    nonce = secrets.token_bytes(32)
    py_commit = compute_commitment(eid, ballot, candidate_id, nonce,
                                   voter_a)
    sol_commit = c.functions.hashCommitment(
        eid, ballot, candidate_id, nonce, voter_a).call().hex()
    if not sol_commit.startswith("0x"):
        sol_commit = "0x" + sol_commit
    check("Python & Solidity commitment hashes match exactly",
          py_commit == sol_commit)

    print("== Commit + duplicate rejection ==")
    check("unregistered/not-eligible cannot commit",
          _expect_revert(lambda: c.functions.commitVote(eid, 0, b"\x00" * 32), "voter not eligible", voter_c))
    c.functions.commitVote(eid, ballot, py_commit).transact(
        {"from": voter_a})
    check("commit accepted, hasCommitted set",
          c.functions.hasCommitted(eid, voter_a, ballot).call())
    check("duplicate commitment rejected",
          _expect_revert(lambda: c.functions.commitVote(
              eid, ballot, py_commit), "already committed", voter_a))
    check("NA-only voter cannot commit PA",
          _expect_revert(lambda: c.functions.commitVote(
              eid, 1, py_commit), "voter not eligible", voter_a))

    print("== Reveal validation ==")
    # voter_b (NA-102) commits to candidate 2 (NA-101) DURING Voting.
    nb = secrets.token_bytes(32)
    cb = compute_commitment(eid, 0, 2, nb, voter_b)
    c.functions.commitVote(eid, 0, cb).transact({"from": voter_b})
    check("reveal blocked in Voting phase",
          _expect_revert(lambda: c.functions.revealVote(
              eid, ballot, candidate_id, nonce), "not reveal phase",
              voter_a))
    c.functions.setPhase(eid, 2).transact({"from": owner})  # Reveal
    check("phase -> Reveal", c.functions.getPhase(eid).call() == 2)
    check("wrong nonce rejected",
          _expect_revert(lambda: c.functions.revealVote(
              eid, ballot, candidate_id, secrets.token_bytes(32)),
              "commitment mismatch", voter_a))
    check("wrong candidate rejected",
          _expect_revert(lambda: c.functions.revealVote(
              eid, ballot, 2, nonce), "commitment mismatch", voter_a))
    check("wrong-constituency reveal rejected",
          _expect_revert(lambda: c.functions.revealVote(
              eid, 0, 2, nb), "constituency mismatch", voter_b))

    print("== Valid reveal counted exactly once ==")
    c.functions.revealVote(eid, ballot, candidate_id, nonce).transact(
        {"from": voter_a})
    check("valid reveal counted once", c.functions.hasVoted(
        eid, voter_a, ballot).call())
    check("reveal cannot count twice",
          _expect_revert(lambda: c.functions.revealVote(
              eid, ballot, candidate_id, nonce), "already voted", voter_a))

    print("== Results ==")
    total, ids, counts = c.functions.getResults(eid).call()
    result_map = dict(zip(ids, counts))
    check("authoritative tally matches the single valid reveal",
          total == 1 and result_map[candidate_id] == 1)

    print("== Close + next-election rule ==")
    c.functions.setPhase(eid, 3).transact({"from": owner})  # Closed
    check("phase -> Closed", c.functions.getPhase(eid).call() == 3)
    c.functions.createElection(2, "Next Election").transact({"from": owner})
    check("next election creatable after close",
          c.functions.getTitle(2).call() == "Next Election")

    print("== Admin app-path: Sepolia create reaches the contract ==")
    # The Admin flow (V2): es.create_election(mode='sepolia') must send
    # createElection on-chain and only then store the local record with
    # the ASSIGNED on-chain id and the create tx hash. Fresh contract so
    # the one-active-election rule does not interfere with the checks
    # above.
    import tempfile
    import config as _cfg
    _tmpdir = tempfile.mkdtemp(prefix="voting_sepolia_app_")
    _cfg.VOTING_DB_PATH = os.path.join(_tmpdir, "voting.db")
    _cfg.NADRA_DB_PATH = os.path.join(_tmpdir, "nadra.db")
    from database import init_db, voting_db
    from services import election_service as es
    # Tester mode uses UNLOCKED accounts: _owner_key() must not pick up a
    # real VOTING_ADMIN_KEY from the environment (the real key belongs to
    # a wallet that is not this tester contract's owner).
    os.environ.pop("VOTING_ADMIN_KEY", None)
    init_db.init_all()
    es.set_web3_service(svc)
    addr2, _ = svc.deploy(owner)          # fresh contract, lastElectionId=0
    c2 = svc.get_contract(addr2)
    ok, msg = es.create_election("Onchain Create Check", "NA", "sepolia",
                                 onchain_id=42, contract_address=addr2)
    row = next((e for e in voting_db.get_elections("sepolia")
                if e["title"] == "Onchain Create Check"), None)
    # contract-side Setup data so Setup->Voting is permitted
    c2.functions.addCandidate(42, 1, "Cand X", "ref", "P", "S",
                              "NA-101", 0).transact({"from": owner})
    ok2, _ = es.start_election(row["id"])
    check("Sepolia create reaches the contract; startVoting succeeds",
          ok and row is not None and row["onchain_id"] == 42
          and (row["create_tx_hash"] or "") != ""
          and c2.functions.getTitle(42).call() == "Onchain Create Check"
          and ok2 and c2.functions.getPhase(42).call() == 1)


if __name__ == "__main__":
    run_tests()
    print(f"\nAll {len(PASSED)} contract checks passed.")

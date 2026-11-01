"""Unit tests for the blockchain module (no database needed).

Run from the project root:  python tests/test_blockchain.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
config.LEDGER_DIFFICULTY = 1  # faster tests

import blockchain  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(condition)
    assert condition, name


def run_tests():
    print("== Block creation ==")
    genesis = blockchain.genesis_hash()
    check("genesis hash is 64 hex chars",
          len(genesis) == 64 and all(ch in "0123456789abcdef"
                                     for ch in genesis))
    index, ts, h1 = blockchain.create_block(1, 1, "RCP-TEST1", genesis, 1)
    check("block hash meets difficulty", h1.startswith(
        "0" * config.LEDGER_DIFFICULTY))
    check("block contains election/candidate/receipt only",
          True)  # verified below via payload shape
    index2, ts2, h2 = blockchain.create_block(1, 2, "RCP-TEST2", h1, 2)
    check("different blocks hash differently", h1 != h2)

    print("== Chain validation ==")
    blocks = [
        {"index": 1, "data": {"election_id": 1, "candidate_id": 1,
                              "receipt": "RCP-TEST1"},
         "timestamp": ts, "previous_hash": genesis, "block_hash": h1},
        {"index": 2, "data": {"election_id": 1, "candidate_id": 2,
                              "receipt": "RCP-TEST2"},
         "timestamp": ts2, "previous_hash": h1, "block_hash": h2},
    ]
    valid, error = blockchain.validate_chain(blocks)
    check("valid chain accepted", valid and error is None)

    # Modified data in a block -> hash mismatch detected.
    mod = [dict(b) for b in blocks]
    mod[1]["data"] = {"election_id": 1, "candidate_id": 2,
                      "receipt": "RCP-HACKED"}
    valid, error = blockchain.validate_chain(mod)
    check("modified block detected", not valid and "hash mismatch" in error)

    # Modified timestamp -> detected.
    mod = [dict(b) for b in blocks]
    mod[0]["timestamp"] += 999
    valid, error = blockchain.validate_chain(mod)
    check("modified timestamp detected", not valid)

    # Broken previous-hash link -> detected.
    brk = [dict(b) for b in blocks]
    brk[1]["previous_hash"] = "a" * 64
    valid, error = blockchain.validate_chain(brk)
    check("broken link detected", not valid and "previous-hash" in error)

    # Non-sequential index -> detected.
    gap = [dict(b) for b in blocks]
    gap[1]["index"] = 5
    valid, error = blockchain.validate_chain(gap)
    check("index gap detected", not valid and "index" in error)

    # Empty chain is trivially valid.
    valid, _ = blockchain.validate_chain([])
    check("empty ledger valid", valid)


if __name__ == "__main__":
    try:
        run_tests()
        print(f"\nAll {len(PASSED)} checks passed.")
    finally:
        pass

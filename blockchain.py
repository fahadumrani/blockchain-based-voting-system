"""A simple educational, local hash-linked blockchain for vote records.

This is a DEMONSTRATION ledger: hash-linked blocks stored locally in
SQLite. It is NOT decentralized or tamper-proof against someone with
direct access to the computer/database. See README.md.
"""
import hashlib
import json
import time

import config


def _hash_block(index: int, timestamp: float, payload: dict,
                previous_hash: str) -> str:
    """Compute SHA-256 hash over the block's contents."""
    block_string = json.dumps(
        {"index": index, "timestamp": timestamp, "data": payload,
         "previous_hash": previous_hash},
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(block_string.encode("utf-8")).hexdigest()


def _meets_difficulty(block_hash: str) -> bool:
    return block_hash.startswith("0" * config.LEDGER_DIFFICULTY)


def create_block(election_id: int, candidate_id: int, receipt: str,
                 previous_hash: str, index: int):
    """Create a new vote block. Returns (index, timestamp, block_hash).

    Only non-personal data goes on the ledger: election id, candidate id
    and a random receipt reference. Never a CNIC, name, phone or password.
    """
    payload = {
        "election_id": int(election_id),
        "candidate_id": int(candidate_id),
        "receipt": receipt,
    }
    timestamp = time.time()
    block_hash = _hash_block(index, timestamp, payload, previous_hash)
    # Tiny demo proof-of-work so the "mining" idea is visible.
    while not _meets_difficulty(block_hash):
        timestamp += 0.001
        block_hash = _hash_block(index, timestamp, payload, previous_hash)
    return index, timestamp, block_hash


def genesis_hash() -> str:
    """Hash of the fixed genesis block (index 0)."""
    return _hash_block(0, 0.0, {"genesis": True}, "0")


def validate_chain(blocks: list) -> tuple:
    """Validate a list of block dicts (index, timestamp, data,
    previous_hash, block_hash).

    Returns (is_valid, error_message_or_None).
    Checks: indices are sequential, hashes recompute correctly and each
    previous_hash links to the prior block's hash.
    """
    expected_prev = genesis_hash()
    expected_index = 1
    for block in blocks:
        if block["index"] != expected_index:
            return False, (f"Block index broken: expected {expected_index}, "
                           f"found {block['index']}")
        if block["previous_hash"] != expected_prev:
            return False, (f"Broken previous-hash link at block "
                           f"{block['index']}")
        recomputed = _hash_block(block["index"], block["timestamp"],
                                 block["data"], block["previous_hash"])
        if recomputed != block["block_hash"]:
            return False, f"Block {block['index']} hash mismatch (modified)"
        expected_prev = block["block_hash"]
        expected_index += 1
    return True, None

"""Reproducible contract compilation using solc (via py-solc-x).

Writes scripts/artifacts/VotingContract.json containing:
    { "contractName", "abi", "bytecode", "compiler_version", "source_hash" }

Usage:
    python scripts/compile_contract.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import solcx

SOL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "contracts", "VotingContract.sol")
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")
VERSION = "0.8.27"


def compile_contract():
    solcx.set_solc_version(VERSION)
    compiled = solcx.compile_files(
        [SOL_PATH],
        output_values=["abi", "bin"],
        allow_paths=os.path.dirname(SOL_PATH),
        via_ir=True,
        optimize=True,
    )

    key = None
    for k in compiled:
        if k.endswith("VotingContract.sol:VotingContract"):
            key = k
            break
    if key is None:
        raise RuntimeError("VotingContract not found in compile output.")

    artifact = {
        "contractName": "VotingContract",
        "abi": compiled[key]["abi"],
        "bytecode": "0x" + compiled[key]["bin"],
        "compiler_version": VERSION,
        "source_hash": __import__("hashlib").sha256(
            open(SOL_PATH, encoding="utf-8").read().encode()).hexdigest(),
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, "VotingContract.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(artifact, fh, indent=2, sort_keys=True)
    print(f"Compiled OK -> {out_path}")
    print(f"  ABI entries : {len(artifact['abi'])}")
    print(f"  Bytecode len: {len(artifact['bytecode']) // 2 - 1} bytes")
    return out_path


if __name__ == "__main__":
    compile_contract()

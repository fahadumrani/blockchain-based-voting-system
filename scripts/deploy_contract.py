"""Compile and deploy the VotingContract to Ethereum Sepolia.

Prerequisites:
  1.  pip install -r requirements.txt
  2.  python scripts/compile_contract.py     (optional; deploy_script calls it)
  3.  Set environment variables (see .env.example):
        SEPOLIA_RPC_URL       – free RPC endpoint (default: https://sepolia.drpc.org)
        VOTING_ADMIN_KEY      – Admin wallet private key (0x-prefixed)
        VOTING_KEY            – encryption key for voter wallet secrets (min 32 chars)
  4.  Fund the Admin wallet with free Sepolia test ETH
         (https://sepolia-faucet.pk910.de/ or https://www.alchemy.com/faucets)

Usage (from project root):
    python scripts/deploy_contract.py

The script will:
  - Compile the Solidity contract (via py-solc-x)
  - Deploy it to the configured Sepolia RPC
  - Print the deployed contract address
  - Save deployment info to scripts/artifacts/deployment.json

After deployment, copy the contract address into the Admin app's
"Deploy Contract" field when creating a Sepolia election.
"""
# --- Automatic library installation -------------------------------------
# If a required library is missing, it is installed with pip and the
# application restarts itself once, so this file can be run directly
# on a fresh computer. Python itself must be installed beforehand.
def _ensure_libraries(required):
    import importlib.util
    import os
    import subprocess
    import sys

    missing = [pkg for module, pkg in required
               if importlib.util.find_spec(module) is None]
    if not missing:
        return
    if os.environ.get("_VOTING_LIBS_OK") == "1":
        print("The following required libraries are still missing: "
              + ", ".join(missing))
        print("Please install them manually:")
        print("    python -m pip install " + " ".join(missing))
        raise SystemExit(1)
    print("Installing the required libraries: " + ", ".join(missing))
    print("This one-time download may take several minutes...")
    try:
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", *missing])
    except Exception:
        print("The automatic installation failed. Please check the")
        print("internet connection and install manually:")
        print("    python -m pip install " + " ".join(missing))
        raise SystemExit(1)
    os.environ["_VOTING_LIBS_OK"] = "1"
    raise SystemExit(subprocess.call([sys.executable] + sys.argv))


if __name__ == "__main__":
    _ensure_libraries([
        ("web3", "web3"),
        ("solcx", "py-solc-x"),
        ("cryptography", "cryptography")
    ])
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web3_service import Web3Service, admin_key

ARTIFACTS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "artifacts")
DEPLOYMENT_FILE = os.path.join(ARTIFACTS_DIR, "deployment.json")


def compile():
    """Run the compile script first."""
    import scripts.compile_contract as cc
    return cc.compile_contract()


def deploy(rpc_url: str = None) -> dict:
    """Deploy the compiled contract using the Admin wallet on Sepolia."""
    svc = Web3Service(rpc_url=rpc_url)
    err = svc.connect_or_none()
    if err:
        raise RuntimeError(f"Cannot connect to Sepolia RPC: {err}")

    # Verify chain ID
    chain = svc.w3.eth.chain_id
    if chain != 11155111:
        raise RuntimeError(
            f"Wrong network! Chain ID is {chain}. "
            "Switch your wallet / RPC to Ethereum Sepolia (chain 11155111).")

    print(f"Connected to Sepolia (chain {chain}).")

    key = admin_key()
    owner = svc.w3.eth.account.from_key(key)
    print(f"Admin wallet: {owner.address}")

    balance = svc.w3.eth.get_balance(owner.address)
    print(f"Admin balance: {svc.w3.from_wei(balance, 'ether'):.4f} SepoliaETH")

    if balance < 10**17:  # less than 0.1 ETH
        print("WARNING: Admin wallet balance is low. Funding voter wallets may "
              "fail. Top up at https://sepolia-faucet.pk910.de/")

    print("Deploying VotingContract...")
    address, tx_hash = svc.deploy(owner.address, private_key=key)
    print(f"Contract deployed at: {address}")
    print(f"Deployment tx:        https://sepolia.etherscan.io/tx/{tx_hash}")

    return {
        "contract_address": address,
        "deployment_tx": tx_hash,
        "owner": owner.address,
        "chain_id": chain,
        "rpc_url": getattr(svc.w3.provider, "endpoint_uri",
                           os.environ.get("SEPOLIA_RPC_URL", "sepolia")),
    }


def save_deployment(info: dict):
    os.makedirs(ARTIFACTS_DIR, exist_ok=True)
    with open(DEPLOYMENT_FILE, "w", encoding="utf-8") as fh:
        json.dump(info, fh, indent=2)
    print(f"Deployment info saved to {DEPLOYMENT_FILE}")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Compile & deploy VotingContract")
    parser.add_argument("--rpc", default=None,
                        help="Sepolia RPC URL (overrides SEPOLIA_RPC_URL env var)")
    parser.add_argument("--skip-compile", action="store_true",
                        help="Skip compilation, use existing artifacts")
    args = parser.parse_args()

    if not args.skip_compile:
        print("== Compiling contract ==")
        compile()

    print("\n== Deploying to Sepolia ==")
    info = deploy(rpc_url=args.rpc)
    save_deployment(info)
    print("\n[OK] Deployment complete!")
    print(f"   Contract address: {info['contract_address']}")
    print("   Paste this address into the Admin app's 'Contract Address' field.")


if __name__ == "__main__":
    main()

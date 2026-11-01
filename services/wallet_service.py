"""Custodial voter wallet management with encrypted-at-rest private keys.

Private keys are encrypted with Fernet (AES-128-CBC + HMAC, from the
`cryptography` library). The encryption key is provided via the VOTING_KEY
environment variable. Private keys are NEVER stored in voting.db, browser
storage, source code or logs.

Files:
  data/voter_keys.enc  -> JSON {address: fernet-ciphertext-of-private-key}
Use:
  VOTING_KEY="<secret>" python app.py
"""
import base64
import hashlib
import json
import os

from cryptography.fernet import Fernet, InvalidToken

import config
from database import voting_db

# Per-voter funding amount; the single definition lives in config.py.
FUNDING_WEI = config.VOTER_FUNDING_WEI

KEYS_PATH = os.path.join(config.DATA_DIR, "voter_keys.enc")


def _get_fernet() -> Fernet:
    secret = os.environ.get("VOTING_KEY", "").strip()
    if not secret:
        raise RuntimeError(
            "VOTING_KEY environment variable is not set. Set it before "
            "Sepolia mode so voter private keys can be encrypted/decrypted.")
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


# ---------------- generic secret encryption (pending reveals) ----------------
def encrypt_secret(payload: dict) -> str:
    """Encrypt a dict (e.g. nonce + candidate choice) for at-rest storage."""
    return _get_fernet().encrypt(json.dumps(payload).encode("utf-8")).decode()


def decrypt_secret(token: str) -> dict:
    return json.loads(_get_fernet().decrypt(token.encode("utf-8")).decode())


# ---------------- voter key store ----------------
def _load_store() -> dict:
    if os.path.exists(KEYS_PATH):
        with open(KEYS_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    return {}


def _save_store(store: dict) -> None:
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(KEYS_PATH, "w", encoding="utf-8") as fh:
        json.dump(store, fh)


def store_voter_key(address: str, private_key_hex: str) -> None:
    if not private_key_hex.startswith("0x"):
        private_key_hex = "0x" + private_key_hex
    store = _load_store()
    store[address.lower()] = _get_fernet().encrypt(
        private_key_hex.encode("utf-8")).decode()
    _save_store(store)


def get_voter_key(address: str) -> str:
    """Return the decrypted private key for a wallet address."""
    store = _load_store()
    token = store.get(address.lower())
    if not token:
        raise KeyError(f"No key stored for {address}")
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode()
    except InvalidToken:
        raise RuntimeError(
            "Could not decrypt wallet key - is VOTING_KEY correct?")


def has_key(address: str) -> bool:
    return address.lower() in _load_store()


# ---------------- Wallet provisioning (Admin-side, Sepolia mode) -----------
def _balance_eventually(svc, address, attempts=10, delay_s=2):
    """Poll a fresh wallet's balance briefly before believing it.

    Public RPC nodes can lag a few seconds behind the block that
    mined the funding transfer, so one instant read can falsely
    report 0 right after funding (seen live 2026-10-31: transfer
    mined, app read 0, provision wrongly marked failed while the
    wallet actually held the funds). Returns the last balance
    seen (wei).
    """
    import time
    bal = 0
    for _ in range(attempts):
        bal = svc.w3.eth.get_balance(address)
        if bal > 0:
            break
        time.sleep(delay_s)
    return bal


def ballot_eligibility(voter_row) -> tuple:
    """(na_ok, pa_ok) for on-chain registration, from the voter's
    NADRA halqas: NA from the national constituency, PA from the
    provincial (subai) halqa - a citizen with both halqas is
    eligible for BOTH ballots. "PA" is the generic provincial
    prefix; "PB" is Balochistan's (PB-1..PB-51). Legacy rows whose
    single constituency is provincial count for PA too.
    """
    if voter_row is None:
        return False, False
    const = voter_row["constituency"] or ""
    prov = ""
    if "provincial_constituency" in voter_row.keys():
        prov = voter_row["provincial_constituency"] or ""
    na_ok = const.startswith("NA")
    pa_ok = prov.startswith(("PA", "PB", "PS", "PK")) or \
        const.startswith(("PA", "PB"))
    return na_ok, pa_ok


def provision_wallet(svc, election, voter_id: int) -> tuple:
    """Create (or reuse) a voter wallet, fund it from the Admin wallet and
    register it on the contract, so the voter's own wallet is the contract's
    msg.sender for commit/reveal.

    Idempotent rules:
      funded         -> return existing (no new wallet, no new transfer)
      pending        -> skip and log a warning
      funding_failed -> DELETE the old record and retry from scratch
    Every significant step is logged to Security & Log (source=Blockchain).

    Returns (ok, message_or_dict).
    """
    import services.security_log as sec_log

    # --- Reuse / skip / clean up existing wallet ---
    row = voting_db.get_wallet(voter_id)
    if row:
        status = row["status"]
        addr   = row["address"]
        if status == "funded":
            return True, {"address": addr, "key": get_voter_key(addr)}
        if status == "pending":
            sec_log.log("Blockchain", "wallet_provision_skipped",
                        f"Voter {voter_id}: wallet {addr} is still pending. "
                        "Retry after it completes.", status="warn")
            return False, (f"Wallet for voter {voter_id} is still pending. "
                           "Retry after it completes.")
        # funding_failed -> delete and retry below
        if status == "funding_failed":
            sec_log.log("Blockchain", "wallet_retry",
                        f"Voter {voter_id}: previous wallet attempt failed. "
                        "Deleting and retrying.", status="warn")
            voting_db.delete_wallet(voter_id)

    # --- Create a fresh wallet ---
    account = svc.w3.eth.account.create()
    address = account.address
    key_hex = account.key.hex()
    voting_db.upsert_wallet(voter_id, address, status="pending")
    store_voter_key(address, key_hex)
    sec_log.log("Blockchain", "wallet_created",
                f"Voter {voter_id}: new wallet {address} created (pending).",
                status="ok", tx_hash="")

    # --- Check admin balance ---
    try:
        from web3_service import admin_key
        owner_key = admin_key()
        owner = svc.w3.eth.account.from_key(owner_key)
        bal   = svc.w3.eth.get_balance(owner.address)
    except Exception as exc:
        voting_db.set_wallet_status(voter_id, "funding_failed", "")
        sec_log.log("Blockchain", "wallet_balance_check_failed",
                    f"Voter {voter_id}: cannot read admin balance: {exc}",
                    status="error", tx_hash="")
        return False, f"Cannot read admin wallet balance: {exc}"

    need = FUNDING_WEI
    if bal < need:
        voting_db.set_wallet_status(voter_id, "funding_failed", "")
        short = svc.w3.from_wei(need - bal, "ether")
        sec_log.log("Blockchain", "wallet_balance_too_low",
                    f"Voter {voter_id}: balance "
                    f"{svc.w3.from_wei(bal,'ether'):.4f} ETH < required "
                    f"{svc.w3.from_wei(need,'ether'):.4f} ETH. "
                    f"Shortfall {short:.4f} ETH. Stopping before any transfer.",
                    status="error", tx_hash="")
        return False, (
            f"Admin balance ({svc.w3.from_wei(bal,'ether'):.4f} ETH) is below "
            f"the required {svc.w3.from_wei(need,'ether'):.4f} ETH for voter "
            f"wallet funding. Shortfall {short:.4f} ETH. "
            f"Top up at https://sepolia-faucet.pk910.de/")

    # --- Send the funding transfer ---
    fund_tx = ""
    try:
        fund_tx = svc.send_value(owner.address, address, need, owner_key)
        receipt = svc.wait_receipt(fund_tx)
        if getattr(receipt, "status", 1) != 1:
            raise RuntimeError(
                f"Funding transaction reverted on chain (tx {fund_tx})")
        if _balance_eventually(svc, address) <= 0:
            raise RuntimeError(
                "Funding transfer mined but the voter wallet balance "
                "is still 0.")
        voting_db.set_wallet_status(voter_id, "funded", funding_tx_hash=fund_tx)
        sec_log.log("Blockchain", "wallet_funded",
                    f"Voter {voter_id}: wallet {address} funded "
                    f"({svc.w3.from_wei(need,'ether'):.4f} ETH).",
                    status="ok", tx_hash=fund_tx)
    except Exception as exc:
        voting_db.set_wallet_status(voter_id, "funding_failed", "")
        sec_log.log("Blockchain", "wallet_funding_failed",
                    f"Voter {voter_id}: funding transfer to {address} failed: {exc}",
                    status="error", tx_hash=fund_tx or "")
        return False, f"Wallet funding failed: {exc}"

    # --- On-chain voter registration ---
    # Retry and VERIFY: one attempt can lose to a lagging RPC node
    # (stale nonce/state) when it follows the funding transfer by
    # seconds - seen live 2026-10-31, when Voter 1 funded fine but
    # registration failed once; by the time anyone noticed, voting
    # had started and the contract refused forever ("voters lock
    # after setup"). Registration MUST land inside the Setup window.
    try:
        voter_row = voting_db.get_voter(voter_id)
        const     = voter_row["constituency"] if voter_row else ""
        na_ok, pa_ok = ballot_eligibility(voter_row)
        from services.election_service import _owner_address, _owner_key
        contract  = svc.get_contract(election["contract_address"])
        import time
        reg_tx = ""
        for attempt in range(3):
            try:
                fn = contract.functions.registerVoter(address, const,
                                                      na_ok, pa_ok)
                reg_tx = svc.send_transaction(fn, _owner_address(svc),
                                              _owner_key())
                receipt = svc.wait_receipt(reg_tx)
                if getattr(receipt, "status", 1) != 1:
                    raise RuntimeError(
                        "Registration transaction reverted on chain.")
                if not contract.functions.isRegistered(address).call():
                    raise RuntimeError(
                        "Registration not visible on-chain yet.")
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2)
        sec_log.log("Blockchain", "wallet_registered",
                    f"Voter {voter_id}: wallet {address} registered on-chain "
                    f"for constituency {const!r} (NA={na_ok}, PA={pa_ok}).",
                    status="ok", tx_hash=reg_tx)
    except Exception as exc:
        sec_log.log("Blockchain", "wallet_registration_failed",
                    f"Voter {voter_id}: on-chain registration of {address} failed: {exc}",
                    status="error", tx_hash="")
        return True, {"address": address, "key": key_hex,
                      "note": f"On-chain registration failed: {exc}"}

    voting_db.set_wallet_status(voter_id, "funded")
    return True, {"address": address, "key": key_hex}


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


# The placeholder shipped in .env.example - using it would leave every
# voter key encrypted under a PUBLICLY KNOWN secret.
_VOTING_KEY_PLACEHOLDER = "choose-a-long-random-passphrase"


def _get_fernet() -> Fernet:
    secret = os.environ.get("VOTING_KEY", "").strip()
    if not secret:
        raise RuntimeError(
            "VOTING_KEY environment variable is not set. Set it before "
            "Sepolia mode so voter private keys can be encrypted/decrypted.")
    if secret == _VOTING_KEY_PLACEHOLDER or len(secret) < 32:
        raise RuntimeError(
            "VOTING_KEY is unsafe: it is still the .env.example "
            "placeholder or shorter than 32 characters. Set VOTING_KEY "
            "in .env to a long random passphrase of your own (32+ "
            "characters) - it encrypts every voter private key.")
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _cnic_hash_bytes(voter_row) -> bytes:
    """The voter's stored keyed CNIC hash as bytes32 for the contract.

    Falls back to 32 zero bytes if the row/hash is unavailable - the
    hash is audit metadata on-chain, never an eligibility input."""
    try:
        raw = bytes.fromhex(voter_row["cnic_hash"] or "")
        if len(raw) == 32:
            return raw
    except Exception:
        pass
    return b"\x00" * 32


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


def _halqas_for_registration(voter_row) -> tuple:
    """(na_const, pa_const, na_ok, pa_ok) exactly as registration
    sends them: each ballot carries ITS OWN halqa (audit fix C1)."""
    const = voter_row["constituency"] if voter_row else ""
    prov = ""
    if voter_row is not None and \
            "provincial_constituency" in voter_row.keys():
        prov = voter_row["provincial_constituency"] or ""
    na_ok, pa_ok = ballot_eligibility(voter_row)
    na_const = const if na_ok else ""
    pa_const = prov if prov else (const if (pa_ok and not na_ok)
                                  else "")
    return na_const, pa_const, na_ok, pa_ok


def _setup_window_open(contract) -> bool:
    """True only while the contract's LAST election is in Setup -
    the only time registerVoter can still change a registration."""
    try:
        last_id = int(contract.functions.lastElectionId().call())
        if last_id <= 0:
            return False
        return int(contract.functions.getPhase(last_id).call()) == 0
    except Exception:
        return False


def _resync_registered_wallet(svc, election, voter_id, addr):
    """Audit-3 fix 3: a 'registered' wallet is only truly ready
    when the contract still holds the voter's CURRENT halqas.

    A NADRA correction updates the local voter row (sync fix M7),
    but the contract kept the old halqas and would reject the
    voter's reveal with a constituency mismatch. So: compare the
    on-chain halqas with the current local ones; equal -> ready as
    before. Different -> re-register (registerVoter overwrites),
    but ONLY inside a Setup window; outside Setup, report the
    update as honestly PENDING instead of claiming it was synced.
    Returns the provision_wallet (ok, info) pair.
    """
    import services.security_log as sec_log

    key = get_voter_key(addr)
    if election is None or not election["contract_address"]:
        return True, {"address": addr, "key": key}
    voter_row = voting_db.get_voter(voter_id)
    na_const, pa_const, na_ok, pa_ok = _halqas_for_registration(
        voter_row)
    contract = svc.get_contract(election["contract_address"])
    try:
        onchain_na = contract.functions.voterConstituencyOf(
            addr, 0).call() or ""
        onchain_pa = contract.functions.voterConstituencyOf(
            addr, 1).call() or ""
    except Exception as exc:
        # Audit-4 fix 5: FAIL CLOSED. Registration itself is not in
        # doubt (it was verified when it happened) - but the drift
        # check could not be performed at all (e.g. a lagging or
        # unreachable node), so this wallet's halqas are UNVERIFIED
        # right now. Reporting it "ready" would let voting start on
        # stale halqas and strand the voter at reveal. Report a
        # retryable verification-pending state instead; the next
        # Provision run re-checks.
        sec_log.log("Blockchain", "wallet_resync_check_failed",
                    f"Voter {voter_id}: could not compare on-chain "
                    f"constituencies for drift: {exc}",
                    status="error", tx_hash="")
        return False, (
            f"Constituency verification pending for voter "
            f"{voter_id}: the wallet IS registered on-chain, but "
            "its on-chain constituencies could not be verified "
            "against the current NADRA record just now. Run "
            "Provision again.")
    if onchain_na == na_const and onchain_pa == pa_const:
        return True, {"address": addr, "key": key}

    if not _setup_window_open(contract):
        sec_log.log(
            "Blockchain", "wallet_resync_pending",
            f"Voter {voter_id}: NADRA constituency changed "
            f"(on-chain NA {onchain_na!r} / PA {onchain_pa!r}; "
            f"current NA {na_const!r} / PA {pa_const!r}) but "
            "re-registration is only possible while an election is "
            "in its Setup phase. The update is PENDING.",
            status="warn", tx_hash="")
        return False, (
            f"Constituency update pending for voter {voter_id}: "
            "the voter's NADRA halqa changed, but voters can only "
            "be re-registered while an election is in its Setup "
            "phase. Run Provision again during Setup.")

    from services.election_service import _owner_address, _owner_key
    import time
    reg_tx = ""
    try:
        for attempt in range(3):
            try:
                fn = contract.functions.registerVoter(
                    addr, na_const, pa_const, na_ok, pa_ok,
                    _cnic_hash_bytes(voter_row))
                reg_tx = svc.send_transaction(
                    fn, _owner_address(svc), _owner_key())
                receipt = svc.wait_receipt(reg_tx)
                if getattr(receipt, "status", 1) != 1:
                    raise RuntimeError(
                        "Re-registration transaction reverted.")
                now_na = contract.functions.voterConstituencyOf(
                    addr, 0).call() or ""
                now_pa = contract.functions.voterConstituencyOf(
                    addr, 1).call() or ""
                if now_na != na_const or now_pa != pa_const:
                    raise RuntimeError(
                        "Re-registration not visible on-chain yet.")
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2)
    except Exception as exc:
        sec_log.log("Blockchain", "wallet_reregister_failed",
                    f"Voter {voter_id}: constituency re-registration "
                    f"of {addr} failed: {exc}",
                    status="error", tx_hash=reg_tx or "")
        return False, (f"Constituency re-registration failed for "
                       f"voter {voter_id}: {exc}")
    sec_log.log("Blockchain", "wallet_reregistered",
                f"Voter {voter_id}: wallet {addr} re-registered "
                f"on-chain with the corrected halqas (NA "
                f"{na_const!r} / PA {pa_const!r}).",
                status="ok", tx_hash=reg_tx)
    return True, {"address": addr, "key": key, "resynced": True}


def provision_wallet(svc, election, voter_id: int) -> tuple:
    """Create (or reuse) a voter wallet, fund it from the Admin wallet and
    register it on the contract, so the voter's own wallet is the contract's
    msg.sender for commit/reveal.

    Funding and on-chain registration are SEPARATE steps with
    separate wallet statuses (audit fix): a wallet is only 'ready'
    when its status is "registered" - "funded" alone means the ETH
    arrived but the contract does not know the voter yet.

    Idempotent rules:
      registered            -> return existing, AFTER verifying the
                               on-chain halqas still match the
                               voter's current NADRA halqas (audit-3
                               fix 3 re-sync inside a Setup window)
      funded /
      registration_failed   -> keep the wallet, retry registration only
      pending               -> skip and log a warning
      funding_failed        -> DELETE the old record and retry from scratch
    Every significant step is logged to Security & Log (source=Blockchain).

    Returns (ok, message_or_dict). ok is False when EITHER step fails -
    a funded-but-unregistered voter can never vote, so reporting
    success there (the old behaviour) was a bug.
    """
    import services.security_log as sec_log

    # --- Reuse / skip / clean up existing wallet ---
    address = None
    key_hex = None
    need_funding = True
    row = voting_db.get_wallet(voter_id)
    if row:
        status = row["status"]
        addr   = row["address"]
        if status == "registered":
            # Audit-3 fix 3: verify the on-chain halqas still match
            # the voter's current NADRA halqas before calling this
            # wallet ready (a correction used to strand the voter).
            return _resync_registered_wallet(svc, election, voter_id,
                                             addr)
        if status == "pending":
            sec_log.log("Blockchain", "wallet_provision_skipped",
                        f"Voter {voter_id}: wallet {addr} is still pending. "
                        "Retry after it completes.", status="warn")
            return False, (f"Wallet for voter {voter_id} is still pending. "
                           "Retry after it completes.")
        if status == "funding_failed":
            sec_log.log("Blockchain", "wallet_retry",
                        f"Voter {voter_id}: previous wallet attempt failed. "
                        "Deleting and retrying.", status="warn")
            voting_db.delete_wallet(voter_id)
        elif status in ("funded", "registration_failed"):
            # Keep the funded wallet (its ETH is still there); only
            # the registration step remains.
            address = addr
            key_hex = get_voter_key(addr)
            need_funding = False

    if need_funding:
        # --- Create a fresh wallet ---
        account = svc.w3.eth.account.create()
        address = account.address
        key_hex = account.key.hex()
        voting_db.upsert_wallet(voter_id, address, status="pending")
        store_voter_key(address, key_hex)
        sec_log.log("Blockchain", "wallet_created",
                    f"Voter {voter_id}: new wallet {address} created (pending).",
                    status="ok", tx_hash="")

    if need_funding:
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
        prov      = ""
        if voter_row is not None and \
                "provincial_constituency" in voter_row.keys():
            prov = voter_row["provincial_constituency"] or ""
        na_ok, pa_ok = ballot_eligibility(voter_row)
        # Per-ballot halqas for the new contract: each ballot is
        # registered with ITS OWN halqa (audit fix C1), plus the
        # voter's keyed CNIC hash.
        na_const = const if na_ok else ""
        pa_const = prov if prov else (const if (pa_ok and not na_ok)
                                      else "")
        cnic_hash = _cnic_hash_bytes(voter_row)
        from services.election_service import _owner_address, _owner_key
        contract  = svc.get_contract(election["contract_address"])
        import time
        reg_tx = ""
        for attempt in range(3):
            try:
                fn = contract.functions.registerVoter(
                    address, na_const, pa_const, na_ok, pa_ok, cnic_hash)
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
                    f"for NA halqa {na_const!r} / PA halqa {pa_const!r} "
                    f"(NA={na_ok}, PA={pa_ok}).",
                    status="ok", tx_hash=reg_tx)
    except Exception as exc:
        # Registration failure is a REAL failure now (audit fix): the
        # wallet keeps its funds (status registration_failed) and the
        # next provision run retries registration only - but the
        # caller is told plainly that this voter is NOT ready.
        voting_db.set_wallet_status(voter_id, "registration_failed")
        sec_log.log("Blockchain", "wallet_registration_failed",
                    f"Voter {voter_id}: on-chain registration of {address} failed: {exc}",
                    status="error", tx_hash="")
        return False, (f"On-chain registration failed for voter "
                       f"{voter_id}: {exc}")

    voting_db.set_wallet_status(voter_id, "registered")
    return True, {"address": address, "key": key_hex}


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
import threading

_STORE_LOCK = threading.Lock()
# Reserved store entry holding an encrypted check value (audit-5
# fix 12): if it does not decrypt, VOTING_KEY is wrong and loading
# fails LOUDLY instead of corrupting entries one by one later.
_STORE_CHECK_KEY = "__store_check__"
_STORE_CHECK_PLAIN = "voting-key-store-v1"


def _verify_store(store: dict) -> None:
    token = store.get(_STORE_CHECK_KEY)
    if token is None:
        return  # legacy store: gains a check value on the next save
    try:
        plain = _get_fernet().decrypt(token.encode("utf-8")).decode()
    except InvalidToken:
        raise RuntimeError(
            "The voter key store could not be opened: VOTING_KEY "
            "does not match the key that encrypted the stored voter "
            "wallets. Restore the correct VOTING_KEY in .env - the "
            "stored keys were NOT modified.")
    if plain != _STORE_CHECK_PLAIN:
        raise RuntimeError(
            "The voter key store check value is invalid; the file "
            "may be corrupted. It was NOT modified.")


def _load_store() -> dict:
    if os.path.exists(KEYS_PATH):
        with open(KEYS_PATH, encoding="utf-8") as fh:
            store = json.load(fh)
        _verify_store(store)
        return store
    return {}


def _save_store(store: dict) -> None:
    """Atomic save (audit-5 fix 12): write a temp file in the same
    folder, flush it to disk, then os.replace() it over the store -
    a crash mid-write can never leave a truncated key store."""
    os.makedirs(config.DATA_DIR, exist_ok=True)
    store = dict(store)
    store[_STORE_CHECK_KEY] = _get_fernet().encrypt(
        _STORE_CHECK_PLAIN.encode("utf-8")).decode()
    tmp_path = KEYS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(store, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, KEYS_PATH)


def store_voter_key(address: str, private_key_hex: str) -> None:
    if not private_key_hex.startswith("0x"):
        private_key_hex = "0x" + private_key_hex
    token = _get_fernet().encrypt(
        private_key_hex.encode("utf-8")).decode()
    with _STORE_LOCK:
        store = _load_store()
        store[address.lower()] = token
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
    # Audit-5 fix 16: the shared config rules (same implementation
    # as NADRA validation and halqa_for_ballot): PP- added, and the
    # legacy PS-/PK- prefixes are eligible here exactly as there.
    na_ok = config.normalize_national_constituency(const) is not None
    pa_ok = config.is_provincial_constituency(prov) or \
        config.is_provincial_constituency(const)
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
      pending /
      funding_failed        -> REPAIR the same wallet (audit-5 fixes
                               10/11): check its on-chain balance and
                               top up only the shortfall - the record
                               is never deleted, because a funding
                               transfer whose receipt timed out may
                               already have landed, and a fresh wallet
                               would strand those funds
    Every significant step is logged to Security & Log (source=Blockchain).

    Returns (ok, message_or_dict). ok is False when EITHER step fails -
    a funded-but-unregistered voter can never vote, so reporting
    success there (the old behaviour) was a bug.
    """
    import services.security_log as sec_log

    # --- Already-registered wallets: verify only, never fund ---
    row = voting_db.get_wallet(voter_id)
    if row and row["status"] == "registered":
        # Audit-3 fix 3: verify the on-chain halqas still match
        # the voter's current NADRA halqas before calling this
        # wallet ready (a correction used to strand the voter).
        return _resync_registered_wallet(svc, election, voter_id,
                                         row["address"])

    # --- Audit-5 fix 6: phase guard BEFORE any funds move ---
    # Funding or registering a voter outside the Setup phase can
    # never succeed on-chain (registration closes when voting
    # starts) and would strand test ETH in a wallet that can never
    # be registered. Unless the phase is Setup, refuse clearly and
    # move no funds.
    if election is not None and election["contract_address"] \
            and election["onchain_id"] is not None:
        try:
            _phase = int(svc.get_contract(
                election["contract_address"]).functions.getPhase(
                    election["onchain_id"]).call())
        except Exception as exc:
            sec_log.log("Blockchain", "wallet_provision_phase_unknown",
                        f"Voter {voter_id}: the election phase could "
                        f"not be read ({exc}); provisioning stopped "
                        "before any funds moved.", status="error")
            return False, (f"Provisioning stopped for voter "
                           f"{voter_id}: the election phase could "
                           "not be verified on-chain. No funds were "
                           "moved.")
        if _phase != 0:  # 0 == Setup
            sec_log.log("Blockchain", "wallet_provision_wrong_phase",
                        f"Voter {voter_id}: provisioning refused - "
                        f"the election is in phase {_phase}, not "
                        "Setup. No funds were moved.", status="warn")
            return False, (f"Provisioning refused for voter "
                           f"{voter_id}: the election is no longer "
                           "in its Setup phase, so new voters cannot "
                           "be funded or registered. No funds were "
                           "moved.")

    # --- Reuse / repair an existing wallet ---
    address = None
    key_hex = None
    need_funding = True
    fund_amount = FUNDING_WEI
    if row:
        status = row["status"]
        addr   = row["address"]
        if status in ("funded", "registration_failed"):
            # Keep the funded wallet (its ETH is still there); only
            # the registration step remains.
            address = addr
            key_hex = get_voter_key(addr)
            need_funding = False
        elif status in ("pending", "funding_failed"):
            # Audit-5 fixes 10/11: repair THIS wallet. It used to be
            # skipped forever ('pending') or deleted and recreated
            # ('funding_failed') - the delete stranded any funding
            # that had landed after a receipt timeout.
            try:
                key_hex = get_voter_key(addr)
            except Exception:
                key_hex = None
            try:
                bal_now = svc.w3.eth.get_balance(addr)
            except Exception:
                bal_now = 0
            if key_hex is None:
                if bal_now > 0:
                    sec_log.log(
                        "Blockchain", "wallet_repair_blocked",
                        f"Voter {voter_id}: wallet {addr} holds "
                        "funds on-chain but its private key is "
                        "missing from the key store; automatic "
                        "repair is impossible.", status="error")
                    return False, (
                        f"Wallet for voter {voter_id} holds funds "
                        "but its private key is missing from the "
                        "key store, so it cannot be repaired "
                        "automatically. Restore the key store "
                        "(data/voter_keys.enc) backup.")
                # Never funded and no key: nothing exists to strand,
                # so starting over is safe.
                voting_db.delete_wallet(voter_id)
                sec_log.log(
                    "Blockchain", "wallet_retry",
                    f"Voter {voter_id}: an unfunded wallet with no "
                    "stored key was discarded and will be "
                    "recreated.", status="warn")
            elif bal_now >= FUNDING_WEI:
                address = addr
                need_funding = False
                voting_db.set_wallet_status(voter_id, "funded")
                sec_log.log(
                    "Blockchain", "wallet_funding_confirmed",
                    f"Voter {voter_id}: wallet {addr} already "
                    "holds its funding on-chain; continuing to "
                    "registration.", status="ok")
            else:
                address = addr
                fund_amount = FUNDING_WEI - bal_now
                sec_log.log(
                    "Blockchain", "wallet_topup",
                    f"Voter {voter_id}: wallet {addr} holds "
                    f"{bal_now} wei on-chain; only the shortfall "
                    "will be sent.", status="warn")

    if need_funding and address is None:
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

        need = fund_amount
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

        # --- Send the funding transfer (full amount, or only the
        # shortfall when repairing an existing wallet) ---
        fund_tx = ""
        try:
            fund_tx = svc.send_value(owner.address, address, need, owner_key)
            receipt = svc.wait_receipt(fund_tx)
            if getattr(receipt, "status", 1) != 1:
                raise RuntimeError(
                    f"Funding transaction reverted on chain (tx {fund_tx})")
            if _balance_eventually(svc, address) < FUNDING_WEI:
                raise RuntimeError(
                    "Funding transfer mined but the voter wallet balance "
                    "is still below the required funding amount.")
            voting_db.set_wallet_status(voter_id, "funded", funding_tx_hash=fund_tx)
            sec_log.log("Blockchain", "wallet_funded",
                        f"Voter {voter_id}: wallet {address} funded "
                        f"({svc.w3.from_wei(need,'ether'):.4f} ETH sent).",
                        status="ok", tx_hash=fund_tx)
        except Exception as exc:
            # Audit-5 fix 11: the wallet row and address are KEPT
            # (status funding_failed) - the next Provision run checks
            # the same wallet's on-chain balance and tops up only
            # the shortfall instead of creating a new wallet.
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


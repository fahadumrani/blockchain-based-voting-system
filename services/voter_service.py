"""Voter registration, login and vote casting business logic.

The website calls these functions; voters never touch the databases.
NADRA checks are strictly READ-ONLY via nadra_db.get_citizen().

V2: after successful CNIC verification we also (optionally, in Sepolia
mode) associate a custodial voter wallet and later submit commit + reveal
transactions signed by that wallet. In Local Demo mode the V1 offline
hash-linked ledger path is preserved unchanged. Modes are never mixed.
"""
import os
import re
import secrets
from datetime import date

import config
from database import nadra_db, voting_db
from services import wallet_service

CNIC_PATTERN = re.compile(r"^\d{5}-\d{7}-\d$")


def _normalize_cnic(cnic: str) -> str:
    digits = re.sub(r"\D", "", cnic or "")
    if len(digits) == 13:
        return f"{digits[:5]}-{digits[5:12]}-{digits[12]}"
    return cnic.strip()


def _age_from_dob(dob: str) -> int:
    year, month, day = (int(p) for p in dob.split("-"))
    today = date.today()
    age = today.year - year
    if (today.month, today.day) < (month, day):
        age -= 1
    return age


def register_voter(cnic: str, password: str, confirm: str) -> tuple:
    """Verify the citizen against NADRA, check age >= 18, create voter.

    Constituency is read from NADRA; the voter cannot choose or change it.
    The website does NOT create NADRA records - a citizen must already
    exist in nadra.db (managed by the NADRA desktop app).
    Returns (ok, message).
    """
    from services import security_log
    cnic = _normalize_cnic(cnic)
    if not CNIC_PATTERN.match(cnic):
        return False, "Invalid CNIC format. Use 42101-1234567-1."
    if len(password) < 6:
        return False, "Password must be at least 6 characters."
    if password != confirm:
        return False, "Passwords do not match."

    citizen = nadra_db.get_citizen(cnic)
    if citizen is None:
        security_log.log("Website", "invalid_cnic",
                         "Registration attempted with a CNIC not in the "
                         "NADRA database.")
        return False, "Invalid CNIC: no NADRA record found for this CNIC."

    try:
        age = _age_from_dob(citizen["date_of_birth"])
    except (ValueError, TypeError):
        return False, "NADRA record has an invalid date of birth."
    if age < config.MIN_VOTER_AGE:
        security_log.log("Website", "underage",
                         "Underage registration attempt (age "
                         f"{age}; min {config.MIN_VOTER_AGE}).")
        return False, (f"Ineligible: you must be at least "
                       f"{config.MIN_VOTER_AGE} years old (age {age}).")

    cnic_hash = nadra_db.hash_cnic(cnic)
    if voting_db.get_voter_by_cnic_hash(cnic_hash):
        return False, "This voter is already registered."

    ok, msg = voting_db.create_voter(cnic_hash, citizen["constituency"],
                                     password, _provincial_of(citizen))
    if not ok:
        return False, msg
    return True, (f"Registered successfully. Your constituency is "
                  f"{citizen['constituency']} (read from NADRA).")


# --- NADRA-driven voter accounts (Fahad's design, 2026-10-31) -------------
# There is NO registration on the website. Being a voter comes straight
# from the NADRA record: the Admin app syncs voter accounts from the
# citizens table (read-only) before provisioning. The website itself is
# login + voting only.
#
# Website LOGIN is CNIC + face match against the NADRA record photo
# (login_with_face below) - the website never asks for a password. The
# demo password below only fills the voters table's password column
# for synced accounts. (The service-level register_voter / login_voter
# password helpers remain in place for tests and possible future use.)
DEFAULT_VOTER_PASSWORD = "vote1234"


def sync_voters_from_nadra(default_password: str = DEFAULT_VOTER_PASSWORD) -> tuple:
    """Create voter accounts directly from the NADRA citizens table.

    Constituency always comes from the NADRA record. Citizens under
    MIN_VOTER_AGE are skipped (and logged). Existing accounts are left
    untouched. Returns (created, skipped_underage, already_existing).
    """
    from services import security_log
    created = skipped = existing = 0
    for citizen in nadra_db.get_all_citizens():
        cnic_hash = nadra_db.hash_cnic(citizen["cnic"])
        existing_voter = voting_db.get_voter_by_cnic_hash(cnic_hash)
        if existing_voter:
            prov = _provincial_of(citizen)
            if _provincial_of(existing_voter) != prov:
                with voting_db.get_connection() as conn:
                    conn.execute(
                        "UPDATE voters SET provincial_constituency=?"
                        " WHERE cnic_hash=?", (prov, cnic_hash))
            existing += 1
            continue
        try:
            age = _age_from_dob(citizen["date_of_birth"])
        except (ValueError, TypeError):
            skipped += 1
            continue
        if age < config.MIN_VOTER_AGE:
            skipped += 1
            security_log.log("Blockchain", "voter_sync_underage",
                             "Citizen skipped in NADRA sync: under "
                             f"{config.MIN_VOTER_AGE}.", status="warn")
            continue
        ok, _msg = voting_db.create_voter(cnic_hash,
                                          citizen["constituency"],
                                          default_password,
                                          _provincial_of(citizen))
        if ok:
            created += 1
    security_log.log("Blockchain", "voter_sync",
                     f"Voter accounts synced from NADRA: {created} "
                     f"created, {existing} already existed, {skipped} "
                     "underage skipped.", status="ok")
    return created, skipped, existing


def login_voter(cnic: str, password: str):
    """Returns (voter_row, error_message). Exactly one is set."""
    from services import security_log
    cnic = _normalize_cnic(cnic)
    if not CNIC_PATTERN.match(cnic):
        return None, "Invalid CNIC format."
    cnic_hash = nadra_db.hash_cnic(cnic)
    voter = voting_db.get_voter_by_cnic_hash(cnic_hash)
    if voter is None:
        security_log.log("Website", "failed_login",
                         "Login attempted for an unregistered CNIC.")
        return None, ("No voter account found for this CNIC. Accounts "
                      "are created from NADRA records by the election "
                      "admin - please contact the election office.")
    if not voting_db.verify_password(voter["password"], password):
        security_log.log("Website", "failed_login",
                         "Login failed (incorrect password).")
        return None, "Incorrect password."
    return voter, None


def login_with_face(cnic: str, live_image_bytes):
    """CNIC + face login for the website (the ONLY website login).

    Steps, in order; EVERY attempt - success and failure alike -
    is logged to the Security & Log (source "Website"; a raw CNIC
    is never written to the log, only its hash):
      1. The CNIC must exist in the NADRA record.
      2. The citizen must be MIN_VOTER_AGE+ (age from the NADRA DOB).
      3. The NADRA record must carry a photo (on disk, not just a name).
      4. A voter account must exist (created by the Admin NADRA sync).
      5. The live photo's face must match the NADRA photo
         (services.face_service - DeepFace / ArcFace engine).
    Returns (voter_row, error_message). Exactly one is set.
    """
    from services import face_service, security_log
    cnic = _normalize_cnic(cnic)
    if not CNIC_PATTERN.match(cnic):
        security_log.log("Website", "invalid_cnic",
                         "Face login attempted with an invalid "
                         "CNIC format.")
        return None, ("Invalid CNIC format. Please use the format "
                      "00000-0000000-0.")

    citizen = nadra_db.get_citizen(cnic)
    if citizen is None:
        security_log.log("Website", "invalid_cnic",
                         "Face login attempted with a CNIC that has no "
                         "NADRA record.")
        return None, ("This CNIC was not found in the NADRA record. "
                      "Please contact the NADRA office.")

    try:
        age = _age_from_dob(citizen["date_of_birth"])
    except (ValueError, TypeError):
        security_log.log("Website", "face_login_error",
                         "Face login blocked: the NADRA record has "
                         "an invalid date of birth.", status="error")
        return None, "NADRA record has an invalid date of birth."
    if age < config.MIN_VOTER_AGE:
        security_log.log("Website", "underage",
                         "Face login blocked: citizen is under "
                         f"{config.MIN_VOTER_AGE} (age {age}).")
        return None, (f"Ineligible: you must be at least "
                      f"{config.MIN_VOTER_AGE} years old (age {age}).")

    photo_name = citizen["photo_path"] \
        if "photo_path" in citizen.keys() else ""
    photo_path = nadra_db.photo_abspath(photo_name)
    if not photo_path or not os.path.isfile(photo_path):
        security_log.log("Website", "face_login_no_photo",
                         "Face login blocked: no photo in the NADRA "
                         "record for this CNIC.")
        return None, ("No photograph is available in the NADRA record "
                      "for this CNIC. Please contact the NADRA office.")

    cnic_hash = nadra_db.hash_cnic(cnic)
    voter = voting_db.get_voter_by_cnic_hash(cnic_hash)
    if voter is None:
        security_log.log("Website", "failed_login",
                         "Face login attempted before the voter account "
                         "was created by the NADRA sync.")
        return None, ("Your voter record has not been prepared yet. "
                      "Please contact the election office.")

    locked_secs = voting_db.login_lock_seconds(cnic_hash)
    if locked_secs > 0:
        security_log.log("Website", "face_login_locked",
                         "Face login refused: this CNIC is locked "
                         "after repeated failed matches.")
        mins = max(1, (locked_secs + 59) // 60)
        return None, ("Too many unsuccessful attempts. This CNIC is "
                      f"locked for {mins} minutes. Please try "
                      "again later.")

    if not live_image_bytes:
        security_log.log("Website", "face_login_no_live_photo",
                         "Login attempted without a live camera "
                         "photo (CNIC hash "
                         f"{cnic_hash[:12]}).")
        return None, ("A live photograph is required. Please capture "
                      "your photograph using the camera.")

    ok, detail = face_service.verify_against_nadra_photo(
        photo_path, live_image_bytes)
    if ok:
        voting_db.clear_login_failures(cnic_hash)
        security_log.log("Website", "voter_login",
                         "Voter login successful: the live face "
                         "matched the NADRA record photo (CNIC hash "
                         f"{cnic_hash[:12]}).", status="ok")
        return voter, None
    if detail.startswith("not_configured"):
        security_log.log("Website", "face_login_error",
                         "Face login failed: face verification is not "
                         "configured on this machine.", status="error")
        return None, ("Face verification is not available on this "
                      "system. Please contact the election office.")
    if detail.startswith("too_dark"):
        security_log.log("Website", "face_login_too_dark",
                         "Face login failed: the live photo is too "
                         "dark to judge.")
        return None, ("The photograph is too dark. Please move to a "
                      "well-lit place and capture the photograph again.")
    if detail.startswith("no_face:nadra"):
        security_log.log("Website", "face_login_no_face",
                         "Face login failed: no face could be detected "
                         "in the NADRA record photo.")
        return None, ("No face could be detected in the NADRA record "
                      "photograph. Please contact the NADRA office.")
    if detail.startswith("no_face"):
        security_log.log("Website", "face_login_no_face",
                         "Face login failed: no face detected in the "
                         "live photo.")
        return None, ("No face could be detected in the live "
                      "photograph. Please face the camera directly "
                      "in good light and try again.")
    if detail.startswith("no_match"):
        if voting_db.record_login_failure(cnic_hash):
            security_log.log("Website", "login_lockout",
                             "CNIC locked for 10 minutes after "
                             "repeated failed face matches.",
                             status="warn")
        security_log.log("Website", "face_login_no_match",
                         "Face login denied: the live face did not "
                         "match the NADRA record photo.")
        return None, ("The live face did not match the NADRA record "
                      "photograph. Access denied.")
    security_log.log("Website", "face_login_error",
                     "Face login failed: verification error "
                     f"({detail}).", status="error")
    return None, ("Face verification could not be completed. "
                  "Please try again.")


def _receipt() -> str:
    return "RCP-" + secrets.token_hex(8).upper()


def _provincial_of(row) -> str:
    """The row's subai (provincial) halqa, '' when the column/value
    is absent (older databases / rows)."""
    if row is None:
        return ""
    try:
        if "provincial_constituency" in row.keys():
            return row["provincial_constituency"] or ""
    except Exception:
        pass
    return ""


def halqa_for_ballot(constituency: str, provincial: str,
                     ballot_type: str) -> str:
    """The voter's halqa for ONE ballot, always from NADRA data.

    One citizen, two halqas: the NA ballot uses the national
    constituency and the PA ballot uses the provincial (subai)
    halqa - so the same citizen votes in both assemblies, each
    time only for his own halqa's candidates. Legacy records whose
    single constituency is itself provincial (PB-...) use it for
    the PA ballot. No halqa for a ballot returns the sentinel
    "NO-HALQA", which matches no candidate - never an empty
    string (an empty filter would list every candidate).
    """
    constituency = (constituency or "").strip()
    provincial = (provincial or "").strip()
    if ballot_type == "NA":
        return constituency if constituency.startswith("NA") else "NO-HALQA"
    if provincial:
        return provincial
    if constituency.startswith(("PA", "PB", "PS", "PK")):
        return constituency
    return "NO-HALQA"


def cast_vote(voter_id: int, voter_constituency: str, election_id: int,
              candidate_id: int) -> tuple:
    """Dispatch on the election's mode. Returns (ok, message, extra).

      - local:   extra = receipt_code (V1 offline ledger)
      - sepolia: extra = {tx_hash, block_number, commitment, ...} after a
                 REAL confirmed Sepolia commit transaction.
    """
    election = voting_db.get_election(election_id)
    if not election:
        return False, "Election not found.", None
    if config.normalize_mode(election["mode"]) == "sepolia":
        return cast_vote_sepolia(voter_id, voter_constituency,
                                 election_id, candidate_id)
    return cast_vote_local(voter_id, voter_constituency,
                           election_id, candidate_id)


def cast_vote_local(voter_id: int, voter_constituency: str, election_id: int,
                    candidate_id: int) -> tuple:
    """V1 offline hash-linked ledger path (Local Demo mode)."""
    election = voting_db.get_election(election_id)
    if not election:
        return False, "Election not found.", None
    if election["status"] != "active":
        return False, ("This election is not open for voting"
                       " (status: {}).".format(election["status"])), None

    candidate = next(
        (c for c in voting_db.get_candidates(election_id,
                                             voter_constituency)
         if c["id"] == candidate_id),
        None,
    )
    if candidate is None:
        return False, ("Invalid candidate for your constituency, or the"
                       " candidate is not in this election."), None

    existing = voting_db.get_connection().execute(
        "SELECT 1 FROM votes WHERE election_id=? AND voter_id=?",
        (election_id, voter_id)).fetchone()
    if existing:
        return False, ("Duplicate vote: you have already voted in this"
                       " ballot."), None

    import blockchain

    receipt = _receipt()
    prev_hash = voting_db.last_block_hash() or blockchain_genesis()
    block_index = voting_db.next_block_index()
    index, timestamp, block_hash = blockchain_create_block(
        election_id, candidate_id, receipt, prev_hash, block_index)
    block = {"index": index, "timestamp": timestamp,
             "previous_hash": prev_hash, "block_hash": block_hash}
    ok, msg = voting_db.record_vote(election_id, candidate_id, voter_id,
                                    receipt, block)
    if not ok:
        return False, msg, None
    return True, msg, receipt


def cast_vote_sepolia(voter_id, voter_constituency, election_id,
                     candidate_id) -> tuple:
    """Commit a vote on Sepolia from the voter's own wallet."""
    from services import election_service, security_log

    election = voting_db.get_election(election_id)
    if election["status"] != "active":
        security_log.log("Website", "closed_election_attempt",
                       "Vote attempted while the election is "
                       f"{election['status']}.")
        return False, (f"This election is not open for voting "
                     f"(status: {election['status']})."), None

    candidates = voting_db.get_candidates(election_id, voter_constituency)
    candidate = next((c for c in candidates if c["id"] == candidate_id), None)
    if candidate is None:
        return False, ("Invalid candidate for your constituency, or it is not "
                     "in this election."), None

    svc = election_service.get_web3_service()
    if svc is None:
        return False, ("Sepolia service is not configured. Ask the Admin."), None
    if _has_pending_future(election_id, voter_id):
        return False, ("A pending chain vote for this ballot is awaiting "
                     "confirmation."), None
    existing = voting_db.get_connection().execute(
        "SELECT 1 FROM votes WHERE election_id=? AND voter_id=?",
        (election_id, voter_id)).fetchone()
    if existing:
        security_log.log("Website", "duplicate_vote",
                       "Duplicate vote attempt (rejected).")
        return False, "Duplicate vote: you already voted in this ballot.", None

    wallet = _wallet_for(voter_id, election, svc)
    if not wallet:
        return False, ("Your wallet is not ready (funding/pending). Ask the "
                     "Admin to prepare wallets in the Admin app."), None

    err = svc.connect_or_none()
    if err:
        return False, "Cannot connect to Sepolia: " + err, None

    ballot = _ballot_int(election["ballot_type"])
    nonce = secrets.token_bytes(32)
    from web3_service import compute_commitment
    commitment = compute_commitment(election["onchain_id"], ballot,
                                    candidate["id"], nonce, wallet["address"])

    contract = svc.get_contract(election["contract_address"])
    try:
        fn = contract.functions.commitVote(election["onchain_id"], ballot,
                                           commitment)
        tx = svc.send_transaction(fn, wallet["address"], wallet["key"])
        receipt = svc.wait_receipt(tx)
    except Exception as exc:
        security_log.log("Blockchain", "commit_failed",
                         _plain_commit_error(exc), status="error")
        return False, _plain_commit_error(exc), None
    if getattr(receipt, "status", 1) != 1:
        security_log.log("Blockchain", "commit_failed",
                         "Commit transaction reverted on chain.")
        return False, "The commit transaction was rejected on chain.", None

    block_number = int(receipt.blockNumber)
    from services import wallet_service
    encrypted = wallet_service.encrypt_secret(
        {"candidate_id": candidate["id"], "nonce": nonce.hex()})
    ok, msg = voting_db.add_pending_reveal(
        election_id, voter_id, election["ballot_type"], candidate["id"],
        encrypted, commitment, tx)
    if not ok:
        return False, msg, None
    security_log.log("Blockchain", "commit_success",
                     f"Commitment recorded for ballot {election['ballot_type']}.",
                     tx_hash=tx, status="ok")
    return True, "Commitment submitted on Sepolia.", {
        "tx_hash": tx, "block_number": block_number,
        "receipt": _receipt(), "commitment": commitment,
    }


def _has_pending_future(election_id, voter_id) -> bool:
    for r in voting_db.get_pending_reveals(election_id):
        if r["voter_id"] == voter_id:
            return True
    return False


def _plain_commit_error(exc) -> str:
    low = str(exc).lower()
    if "already committed" in low:
        return "You have already submitted a commitment for this ballot."
    if "not voting phase" in low or "not current election" in low:
        return "This election is not in its voting phase right now."
    if "voter not eligible" in low:
        return "Your wallet is not registered/eligible for this ballot."
    if "insufficient funds" in low:
        return ("The voter wallet lacks Sepolia test ETH. Ask the Admin "
                "to refill it.")
    return "The commitment could not be sent. Please try again later."


def _ballot_int(ballot_type: str) -> int:
    return 0 if ballot_type == "NA" else 1


def _wallet_for(voter_id, election, svc) -> dict | None:
    """Return {address, key} for the voter's stored custodial wallet."""
    row = voting_db.get_wallet(voter_id)
    if row is None:
        return None
    try:
        key = wallet_service.get_voter_key(row["address"])
    except Exception:
        return None
    return {"address": row["address"], "key": key}


# Small indirection helpers so tests / future modules can patch blockchain
# calls without rewriting this service (future: smart-contract backend).
def blockchain_genesis() -> str:
    import blockchain
    return blockchain.genesis_hash()


def blockchain_create_block(election_id, candidate_id, receipt,
                            previous_hash, index):
    import blockchain
    return blockchain.create_block(election_id, candidate_id, receipt,
                                   previous_hash, index)

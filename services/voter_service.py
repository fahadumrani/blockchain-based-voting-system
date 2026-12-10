"""Voter login and vote casting business logic.

The website calls these functions; voters never touch the databases.
NADRA checks are strictly READ-ONLY via nadra_db.get_citizen().

There is NO registration and NO password anywhere: voter accounts are
synced from NADRA by the Admin, and website login is CNIC + face
match only. Elections are Sepolia-only - votes are commit/reveal
transactions signed by the voter's custodial wallet.
"""
import os
import re
import secrets
import sqlite3
import threading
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
    # Audit-5 fix 45: construct the date so impossible values
    # (2000-13-01, 31 February) RAISE instead of silently yielding
    # an age from a tuple comparison.
    date(year, month, day)
    today = date.today()
    age = today.year - year
    if (today.month, today.day) < (month, day):
        age -= 1
    return age


# --- NADRA-driven voter accounts (Fahad's design, 2026-10-31) -------------
# There is NO registration on the website. Being a voter comes straight
# from the NADRA record: the Admin app syncs voter accounts from the
# citizens table (read-only) before provisioning. The website itself is
# login + voting only.
#
# Website LOGIN is CNIC + face match against the NADRA record photo
# (login_with_face below) - the website never asks for a password,
# and there are no password helpers anywhere (removed in the
# 2026-11-02 audit fix pass).


def _voter_halqa_locked(voter_id) -> bool:
    """True when the voter's halqas must NOT be changed by a sync
    (audit-5 fix 9a): the voter is already registered on-chain AND
    no Setup window is open any more (or a vote is already in
    flight) - changing the halqa then would rewrite the electorate
    of an election whose Setup has passed, with no way to repair
    the on-chain registration.

    The correction MAY flow into the local row whenever no
    election is mid-vote: the Provision drift check re-registers
    the corrected halqas on-chain inside the NEXT Setup window
    (audit-3 fix 3 - its D5 scenario corrects the record after
    Finalize, before the next election exists), so local and
    chain stay consistent. It is locked only while a vote is in
    flight (a non-final reveal row) or an election is in its
    Voting / Reveal phase - exactly when Setup has passed and
    the on-chain registration can no longer be repaired."""
    rows = voting_db.get_pending_reveals()
    if any(r["voter_id"] == voter_id and r["status"] in (
            "sending", "sent_unconfirmed", "committed",
            "reveal_failed") for r in rows):
        return True
    wallet = voting_db.get_wallet(voter_id)
    if wallet is None or wallet["status"] != "registered":
        return False
    elections = voting_db.get_elections("sepolia")
    return any(e["status"] in ("active", "reveal")
               for e in elections)


def _refresh_voter_in_place(existing_voter, citizen, cnic_hash,
                            prov) -> bool:
    """Refresh an existing voter row from its NADRA citizen record:
    the keyed CNIC hash (it changes when the install's hash key
    changes - audit-4 fix 6), the NADRA link, and BOTH halqas
    (audit fix M7). Returns True when anything actually changed.

    Audit-5 fix 9a: a voter who is already registered on-chain (or
    has a vote in flight) keeps their existing halqas - the sync
    still refreshes the hash/link and clears the retired flag, but
    the halqa change is skipped and a warning is logged.

    If another row already holds the new hash - a duplicate an
    older sync created after a key rotation - the duplicate is
    merged into the linked row (its wallet / pending-reveal rows
    are re-pointed) and the refresh is retried; if even that is
    impossible, the conflict is logged and the row is left as-is
    rather than crashing the whole sync."""
    from services import security_log
    cur_link = existing_voter["nadra_id"] \
        if "nadra_id" in existing_voter.keys() else None
    retired = ("retired" in existing_voter.keys()
               and bool(existing_voter["retired"]))
    halqa_locked = _voter_halqa_locked(existing_voter["id"])
    keep_const = existing_voter["constituency"]
    keep_prov = _provincial_of(existing_voter)
    halqa_differs = (keep_const != citizen["constituency"]
                     or keep_prov != prov)
    if halqa_locked and halqa_differs:
        security_log.log(
            "Blockchain", "voter_sync_halqa_kept",
            "NADRA sync kept a voter's existing halqas: the voter "
            "is registered on-chain (or has a vote in flight), so "
            "the NADRA halqa correction was NOT applied.",
            status="warn")
    new_const = keep_const if halqa_locked else citizen["constituency"]
    new_prov = keep_prov if halqa_locked else prov
    if (existing_voter["cnic_hash"] == cnic_hash
            and cur_link == citizen["id"]
            and keep_const == new_const
            and keep_prov == new_prov
            and not retired):
        return False

    def _apply():
        with voting_db.get_connection() as conn:
            conn.execute(
                "UPDATE voters SET cnic_hash=?, nadra_id=?,"
                " constituency=?, provincial_constituency=?,"
                " retired=0 WHERE id=?",
                (cnic_hash, citizen["id"], new_const,
                 new_prov, existing_voter["id"]))
            conn.commit()

    try:
        _apply()
        return True
    except sqlite3.IntegrityError:
        pass
    holder = voting_db.get_voter_by_cnic_hash(cnic_hash)
    holder_link = None
    if holder is not None and "nadra_id" in holder.keys():
        holder_link = holder["nadra_id"]
    if holder is None or holder["id"] == existing_voter["id"] \
            or holder_link not in (None, citizen["id"]):
        security_log.log(
            "Blockchain", "voter_sync_conflict",
            "Voter sync could not refresh a voter row: another "
            "row already holds the current CNIC hash and is not "
            "this citizen's duplicate.", status="warn")
        return False
    try:
        with voting_db.get_connection() as conn:
            conn.execute("UPDATE wallets SET voter_id=?"
                         " WHERE voter_id=?",
                         (existing_voter["id"], holder["id"]))
            conn.execute("UPDATE pending_reveals SET voter_id=?"
                         " WHERE voter_id=?",
                         (existing_voter["id"], holder["id"]))
            conn.execute("DELETE FROM voters WHERE id=?",
                         (holder["id"],))
            conn.commit()
        _apply()
        security_log.log(
            "Blockchain", "voter_sync_merged",
            "Voter sync merged a duplicate voter row (created by "
            "an older sync after a hash-key change) into the "
            "NADRA-linked row.", status="warn")
        return True
    except sqlite3.IntegrityError:
        security_log.log(
            "Blockchain", "voter_sync_conflict",
            "Voter sync could not merge a duplicate voter row; "
            "it was left untouched for manual review.",
            status="warn")
        return False


def sync_voters_from_nadra() -> tuple:
    """Create voter accounts directly from the NADRA citizens table.

    Constituency always comes from the NADRA record. Citizens under
    MIN_VOTER_AGE are skipped (and logged). Existing accounts are
    refreshed IN PLACE from the current NADRA record: BOTH halqas
    (audit fix M7 - previously only the provincial halqa was
    refreshed, so an NA halqa corrected at the NADRA office never
    reached the voter) and the keyed CNIC hash itself, located via
    the stable NADRA link (audit-4 fix 6 - the hash changes when
    the install's hash key changes, and a database carried to
    another install used to orphan every synced voter and then
    duplicate them on re-sync).
    Returns (created, skipped_underage, already_existing) - the
    refreshed-in-place rows are part of "already_existing", exactly
    as before; the log line reports how many were updated.
    """
    from services import security_log
    created = skipped = existing = updated = 0
    for citizen in nadra_db.get_all_citizens():
        cnic_hash = nadra_db.hash_cnic(citizen["cnic"])
        prov = _provincial_of(citizen)
        existing_voter = voting_db.get_voter_by_nadra_id(
            citizen["id"])
        if existing_voter is None:
            existing_voter = voting_db.get_voter_by_cnic_hash(
                cnic_hash)
        if existing_voter is not None:
            if _refresh_voter_in_place(existing_voter, citizen,
                                       cnic_hash, prov):
                updated += 1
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
        ok, _msg = voting_db.create_voter(
            cnic_hash, citizen["constituency"], prov,
            nadra_id=citizen["id"])
        if ok:
            created += 1
    security_log.log("Blockchain", "voter_sync",
                     f"Voter accounts synced from NADRA: {created} "
                     f"created, {existing} already existed "
                     f"({updated} updated in place), {skipped} "
                     "underage skipped.", status="ok")
    return created, skipped, existing


def login_with_face(cnic: str, live_image_bytes, client_ip: str = ""):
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
    # H4: every login event carries the keyed CNIC hash - for an
    # invalidly formatted CNIC, the hash of the canonicalized typed
    # value - so one CNIC's attempts can be audited end to end
    # without ever logging a raw CNIC.
    cnic_hash = nadra_db.hash_cnic(cnic)
    if not CNIC_PATTERN.match(cnic):
        security_log.log("Website", "invalid_cnic",
                         "Face login attempted with an invalid "
                         "CNIC format.", cnic_hash=cnic_hash)
        return None, ("Invalid CNIC format. Please use the format "
                      "35202-0000001-0.")

    citizen = nadra_db.get_citizen(cnic)
    if citizen is None:
        security_log.log("Website", "invalid_cnic",
                         "Face login attempted with a CNIC that has no "
                         "NADRA record.", cnic_hash=cnic_hash)
        return None, ("This CNIC was not found in the NADRA record. "
                      "Please contact the NADRA office.")

    try:
        age = _age_from_dob(citizen["date_of_birth"])
    except (ValueError, TypeError):
        security_log.log("Website", "face_login_error",
                         "Face login blocked: the NADRA record has "
                         "an invalid date of birth.", status="error",
                         cnic_hash=cnic_hash)
        return None, "NADRA record has an invalid date of birth."
    if age < config.MIN_VOTER_AGE:
        security_log.log("Website", "underage",
                         "Face login blocked: citizen is under "
                         f"{config.MIN_VOTER_AGE} (age {age}).",
                         cnic_hash=cnic_hash)
        return None, (f"Ineligible: you must be at least "
                      f"{config.MIN_VOTER_AGE} years old (age {age}).")

    photo_name = citizen["photo_path"] \
        if "photo_path" in citizen.keys() else ""
    photo_path = nadra_db.photo_abspath(photo_name)
    if not photo_path or not os.path.isfile(photo_path):
        security_log.log("Website", "face_login_no_photo",
                         "Face login blocked: no photo in the NADRA "
                         "record for this CNIC.", cnic_hash=cnic_hash)
        return None, ("No photograph is available in the NADRA record "
                      "for this CNIC. Please contact the NADRA office.")

    voter = voting_db.get_voter_by_cnic_hash(cnic_hash)
    if voter is None:
        security_log.log("Website", "failed_login",
                         "Face login attempted before the voter account "
                         "was created by the NADRA sync.",
                         cnic_hash=cnic_hash)
        return None, ("Your voter record has not been prepared yet. "
                      "Please contact the election office.")
    if "retired" in voter.keys() and voter["retired"]:
        # Audit-5 fix 5: the NADRA record was removed, so the voter
        # account is retired - preserved for history, but login is
        # refused.
        security_log.log("Website", "failed_login",
                         "Face login refused: the voter account is "
                         "retired (the NADRA record was removed).",
                         cnic_hash=cnic_hash)
        return None, ("Your voter record is no longer active. "
                      "Please contact the election office.")

    # Audit-5 fix 3/4: the lockout is scoped to (CNIC, client IP) -
    # failures from one address cannot lock the real voter out from
    # theirs. Every attempt is still logged per CNIC above/below.
    locked_secs = voting_db.login_lock_seconds(cnic_hash,
                                               scope=client_ip)
    if locked_secs > 0:
        security_log.log("Website", "face_login_locked",
                         "Face login refused: this CNIC is locked "
                         "after repeated failed matches.",
                         cnic_hash=cnic_hash)
        mins = max(1, (locked_secs + 59) // 60)
        return None, ("Too many unsuccessful attempts from this "
                      "connection. Login for this CNIC is locked "
                      f"from this connection for {mins} minutes. "
                      "Please try again later.")

    if not live_image_bytes:
        security_log.log("Website", "face_login_no_live_photo",
                         "Login attempted without a live camera "
                         "photo (CNIC hash "
                         f"{cnic_hash[:12]}).", cnic_hash=cnic_hash)
        return None, ("A live photograph is required. Please capture "
                      "your photograph using the camera.")

    ok, detail = face_service.verify_against_nadra_photo(
        photo_path, live_image_bytes)
    if ok:
        voting_db.clear_login_failures(cnic_hash, scope=client_ip)
        security_log.log("Website", "voter_login",
                         "Voter login successful: the live face "
                         "matched the NADRA record photo (CNIC hash "
                         f"{cnic_hash[:12]}).", status="ok",
                         cnic_hash=cnic_hash)
        return voter, None
    if detail.startswith("not_configured"):
        security_log.log("Website", "face_login_error",
                         "Face login failed: face verification is not "
                         "configured on this machine.", status="error",
                         cnic_hash=cnic_hash)
        return None, ("Face verification is not available on this "
                      "system. Please contact the election office.")
    if detail.startswith("too_dark"):
        security_log.log("Website", "face_login_too_dark",
                         "Face login failed: the live photo is too "
                         "dark to judge.", cnic_hash=cnic_hash)
        return None, ("The photograph is too dark. Please move to a "
                      "well-lit place and capture the photograph again.")
    if detail.startswith("no_face:nadra"):
        security_log.log("Website", "face_login_no_face",
                         "Face login failed: no face could be detected "
                         "in the NADRA record photo.",
                         cnic_hash=cnic_hash)
        return None, ("No face could be detected in the NADRA record "
                      "photograph. Please contact the NADRA office.")
    if detail.startswith("multiple_faces"):
        security_log.log("Website", "face_login_multiple_faces",
                         "Face login failed: more than one face was "
                         "detected in the live photo.",
                         cnic_hash=cnic_hash)
        return None, ("More than one face was detected in the "
                      "photograph. Please make sure only you are in "
                      "front of the camera and try again.")
    if detail.startswith("no_face"):
        security_log.log("Website", "face_login_no_face",
                         "Face login failed: no face detected in the "
                         "live photo.", cnic_hash=cnic_hash)
        return None, ("No face could be detected in the live "
                      "photograph. Please face the camera directly "
                      "in good light and try again.")
    if detail.startswith("no_match"):
        if voting_db.record_login_failure(cnic_hash,
                                          scope=client_ip):
            security_log.log("Website", "login_lockout",
                             "This CNIC was locked for 10 minutes "
                             "for this connection after repeated "
                             "failed face matches.",
                             status="warn", cnic_hash=cnic_hash)
        security_log.log("Website", "face_login_no_match",
                         "Face login denied: the live face did not "
                         "match the NADRA record photo.",
                         cnic_hash=cnic_hash)
        return None, ("The live face did not match the NADRA record "
                      "photograph. Access denied.")
    security_log.log("Website", "face_login_error",
                     "Face login failed: verification error "
                     f"({detail}).", status="error",
                     cnic_hash=cnic_hash)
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
    # Audit-5 fix 16: the shared config rules decide validity, so
    # this lookup can never disagree with NADRA validation or the
    # wallet eligibility check (PP- added; PS-/PK- legacy prefixes
    # behave identically everywhere).
    constituency = (constituency or "").strip().upper()
    provincial = (provincial or "").strip().upper()
    if ballot_type == "NA":
        return (constituency if config.normalize_national_constituency(
            constituency) else "NO-HALQA")
    if provincial and config.is_provincial_constituency(provincial):
        return provincial
    if config.is_provincial_constituency(constituency):
        return constituency
    return "NO-HALQA"


def cast_vote(voter_id: int, voter_constituency: str, election_id: int,
              candidate_id: int) -> tuple:
    """Cast a vote. Elections are Sepolia-only. Returns
    (ok, message, extra) where extra = {tx_hash, block_number,
    commitment, ...} after a REAL confirmed Sepolia commit."""
    election = voting_db.get_election(election_id)
    if not election:
        return False, "Election not found.", None
    if config.normalize_mode(election["mode"]) != "sepolia":
        return False, ("This election belongs to the removed local "
                       "mode and can no longer be voted in."), None
    return cast_vote_sepolia(voter_id, voter_constituency,
                             election_id, candidate_id)


# One in-process lock per (voter, election): a double-click or a
# resubmitted form can never race two commit transactions (M6).
_CAST_LOCKS: dict = {}
_CAST_LOCKS_GUARD = threading.Lock()


def _cast_lock(voter_id: int, election_id: int) -> threading.Lock:
    key = (voter_id, election_id)
    with _CAST_LOCKS_GUARD:
        lock = _CAST_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CAST_LOCKS[key] = lock
        return lock


STILL_CONFIRMING_MESSAGE = (
    "Your previous vote submission is still confirming on the "
    "blockchain. Please wait and try again.")


def _reconcile_pending_commit(svc, contract, election, row, wallet):
    """Reconcile a non-final pending-reveal row with the chain
    (audit-3 fix 1).

    Returns ("committed", receipt_or_None) when the original commit
    provably landed - the row is marked "committed" here and its
    stored secret/commitment stay untouched, because they are the
    ONLY ones that can ever reveal that on-chain commitment;
    ("fresh", None) when the original attempt provably never landed
    (its transaction reverted on chain, or no hash was ever recorded
    and the chain shows no commitment), so a fresh commit may
    replace the secret; and ("refuse", None) when a transaction
    hash exists but its outcome is still unknown - nothing may be
    changed or resent yet.
    """
    from services import security_log

    tx = (row["commit_tx_hash"] or "").strip()
    ballot = _ballot_int(row["ballot_type"])
    receipt = None
    if tx:
        receipt = svc.get_receipt_by_hash(tx)
        if receipt is not None:
            if getattr(receipt, "status", 1) == 1:
                voting_db.update_pending_commit(row["id"], tx,
                                                "committed")
                security_log.log(
                    "Blockchain", "commit_reconciled",
                    "An earlier commit was confirmed on the "
                    "blockchain during reconciliation; no new "
                    "transaction was sent.", tx_hash=tx, status="ok")
                return "committed", receipt
            return "fresh", None  # mined, but it reverted
    try:
        landed = contract.functions.hasCommitted(
            election["onchain_id"], wallet["address"], ballot).call()
    except Exception:
        landed = False
    if landed:
        voting_db.update_pending_commit(row["id"], tx, "committed")
        security_log.log(
            "Blockchain", "commit_reconciled",
            "The chain shows this ballot already committed; the "
            "local record was reconciled without a new transaction.",
            tx_hash=tx, status="ok")
        return "committed", receipt
    if tx:
        return "refuse", None
    return "fresh", None


def cast_vote_sepolia(voter_id, voter_constituency, election_id,
                      candidate_id) -> tuple:
    """Commit a vote on Sepolia from the voter's own wallet.

    The encrypted pending-reveal row is written FIRST, in status
    "sending" (audit fix M6), so a crash can never leave a vote that
    exists on-chain but has no reveal secret stored; the row is then
    marked "committed" with its tx hash, or "failed" if the send
    fails. Before anything is sent, the CONTRACT phase is read
    (audit fix H7): outside the Voting phase the commit would only
    revert, so the voter gets a clear message and nothing is sent.

    If the transaction IS broadcast but its receipt cannot be
    confirmed in time, the row becomes "sent_unconfirmed" and KEEPS
    its real tx hash, secret and commitment (audit-3 fix 1); the
    next attempt reconciles with the chain before deciding anything,
    so a late-mining transaction can never strand the vote.
    """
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

    lock = _cast_lock(voter_id, election_id)
    if not lock.acquire(blocking=False):
        return False, ("A vote submission for this ballot is already "
                       "in progress. Please wait for it to finish."), None
    try:
        return _cast_vote_sepolia_locked(
            svc, election, voter_id, voter_constituency, candidate)
    finally:
        lock.release()


def _cast_vote_sepolia_locked(svc, election, voter_id,
                              voter_constituency, candidate) -> tuple:
    from services import security_log

    election_id = election["id"]
    ballot_type = election["ballot_type"]
    existing = voting_db.get_pending_reveal_row(
        election_id, voter_id, ballot_type)
    if existing is not None and existing["status"] in (
            "committed", "revealed"):
        security_log.log("Website", "duplicate_vote",
                         "Duplicate vote attempt (rejected).")
        return False, ("Duplicate vote: you already voted in this "
                       "ballot."), None

    wallet = _wallet_for(voter_id, election, svc)
    if not wallet:
        return False, ("Your wallet is not ready (funding/pending). Ask the "
                       "Admin to prepare wallets in the Admin app."), None

    err = svc.connect_or_none()
    if err:
        return False, "Cannot connect to Sepolia: " + err, None

    contract = svc.get_contract(election["contract_address"])

    if existing is not None:
        # Audit-3 fix 1: a previous attempt ended in a non-final
        # state ("sending" / "failed" / "sent_unconfirmed").
        # Reconcile with the chain BEFORE anything new is built or
        # sent - the original transaction may already have landed.
        outcome, landed_receipt = _reconcile_pending_commit(
            svc, contract, election, existing, wallet)
        if outcome == "committed":
            return True, ("Your vote was confirmed on the "
                          "blockchain."), {
                "tx_hash": existing["commit_tx_hash"] or "",
                "block_number": int(landed_receipt.blockNumber)
                if landed_receipt is not None else 0,
                "receipt": _receipt(),
                "commitment": existing["commitment"]}
        if outcome == "refuse":
            return False, STILL_CONFIRMING_MESSAGE, None
        # "fresh": the original attempt provably never landed; fall
        # through and commit afresh (the row's secret is replaced
        # below, which is safe only because reconciliation ran).

    # H7: trust the CONTRACT, not the local status, for the phase.
    try:
        phase = contract.functions.getPhase(
            election["onchain_id"]).call()
    except Exception:
        return False, ("The election phase could not be verified on "
                       "the blockchain. Please try again later."), None
    if phase != 1:  # 1 == Voting
        security_log.log(
            "Website", "vote_wrong_phase",
            "Vote refused before sending: the contract is not in "
            f"its Voting phase (phase {phase}).", status="warn")
        return False, ("Voting is not open on the blockchain for "
                       "this election at the moment, so your vote "
                       "was not sent."), None

    ballot = _ballot_int(ballot_type)
    nonce = secrets.token_bytes(32)
    from web3_service import (BroadcastUncertainError,
                              DefiniteRejectionError,
                              compute_commitment)
    commitment = compute_commitment(election["onchain_id"], ballot,
                                    candidate["id"], nonce,
                                    wallet["address"])
    encrypted = wallet_service.encrypt_secret(
        {"candidate_id": candidate["id"], "nonce": nonce.hex()})

    # M6: the reveal secret is stored BEFORE the transaction is sent.
    if existing is not None:  # a reconciled-fresh row is retried
        voting_db.update_pending_secret(existing["id"], encrypted,
                                        commitment)
        row_id = existing["id"]
    else:
        ok, msg = voting_db.add_pending_reveal(
            election_id, voter_id, ballot_type, encrypted, commitment,
            "", status="sending")
        if not ok:
            return False, msg, None
        row_id = voting_db.get_pending_reveal_row(
            election_id, voter_id, ballot_type)["id"]

    fn = contract.functions.commitVote(election["onchain_id"], ballot,
                                       commitment)
    try:
        tx = svc.send_transaction(fn, wallet["address"], wallet["key"])
    except BroadcastUncertainError as bue:
        # Audit-4 fix 1: the signed transaction was handed to the
        # node but the broadcast response was lost, so the commit
        # MAY already be on chain. The hash was computed locally
        # before broadcast, so persist it with the ORIGINAL secret
        # and commitment as "sent_unconfirmed" - exactly like the
        # receipt-timeout path below. Nothing is resent; the next
        # attempt reconciles with the chain first, so a vote that
        # actually landed can never be stranded or overwritten.
        voting_db.update_pending_commit(row_id, bue.tx_hash,
                                        "sent_unconfirmed")
        security_log.log(
            "Blockchain", "commit_unconfirmed",
            "A commit transaction was broadcast but the node's "
            "response was lost, so its outcome is unknown. The "
            "vote will be reconciled with the blockchain before "
            "any new attempt is made.",
            tx_hash=bue.tx_hash, status="warn")
        return False, STILL_CONFIRMING_MESSAGE, None
    except DefiniteRejectionError as exc:
        # Audit-5 fix 1: the node DEFINITIVELY rejected the commit
        # (insufficient funds, nonce, rate limit, revert) - it was
        # never broadcast, so there is no phantom hash to reconcile:
        # the row is simply "failed" with the plain-language reason,
        # and the voter may retry.
        voting_db.update_pending_commit(row_id, "", "failed")
        security_log.log("Blockchain", "commit_failed",
                         _plain_commit_error(exc), status="error")
        return False, _plain_commit_error(exc), None
    except Exception as exc:
        # No transaction hash exists: the send itself failed before
        # broadcast, so the plain "failed" state - and a later
        # fresh retry - is correct.
        voting_db.update_pending_commit(row_id, "", "failed")
        security_log.log("Blockchain", "commit_failed",
                         _plain_commit_error(exc), status="error")
        return False, _plain_commit_error(exc), None
    # Audit-3 fix 1: persist the real hash IMMEDIATELY, before the
    # receipt wait - a later timeout must never lose it.
    voting_db.update_pending_commit(row_id, tx, "sending")
    try:
        receipt = svc.wait_receipt(tx)
    except Exception:
        # The transaction was broadcast but its outcome is unknown.
        # Keep the hash, the secret and the commitment untouched;
        # the next attempt reconciles instead of resending.
        voting_db.update_pending_commit(row_id, tx, "sent_unconfirmed")
        security_log.log(
            "Blockchain", "commit_unconfirmed",
            "A commit transaction was sent but its receipt could "
            "not be confirmed in time. The vote will be reconciled "
            "with the blockchain before any new attempt is made.",
            tx_hash=tx, status="warn")
        return False, STILL_CONFIRMING_MESSAGE, None
    if getattr(receipt, "status", 1) != 1:
        voting_db.update_pending_commit(row_id, tx, "failed")
        security_log.log("Blockchain", "commit_failed",
                         "Commit transaction reverted on chain.",
                         status="error")
        return False, "The commit transaction was rejected on chain.", None

    voting_db.update_pending_commit(row_id, tx, "committed")
    security_log.log("Blockchain", "commit_success",
                     f"Commitment recorded for ballot {ballot_type}.",
                     tx_hash=tx, status="ok")
    return True, "Commitment submitted on Sepolia.", {
        "tx_hash": tx, "block_number": int(receipt.blockNumber),
        "receipt": _receipt(), "commitment": commitment,
    }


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
    if "rate limit" in low or "too many requests" in low \
            or "429" in low:
        return ("The blockchain node is busy (rate limit reached). "
                "Please try again in a few minutes.")
    if "nonce" in low:
        return ("A wallet transaction conflict occurred (nonce). "
                "Please try again.")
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

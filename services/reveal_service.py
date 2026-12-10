"""Admin-side Reveal & Count orchestration for Sepolia elections.

Pending reveals are stored in voting.db with the candidate selection and
nonce ENCRYPTED at rest (wallet_service.encrypt_secret). This module
decrypts them server-side, signs the reveal transaction with the VOTER's
own wallet, and records the real reveal transaction receipt.

The contract recomputes the commitment, verifies candidate/assembly/
constituency, and counts each valid reveal exactly once - so calling this
operation again is safe and never double-counts.
"""
from services import election_service, security_log, wallet_service
import config


def list_pending(election_id: int) -> list:
    from database import voting_db
    return voting_db.get_pending_reveals(election_id)


def reveal_all(election_id: int) -> dict:
    """Reveal every not-yet-revealed pending vote for an election.

    Returns a summary dict:
      {"total", "revealed", "failed", "skipped", "rows": [...]}
    """
    from database import voting_db
    from services import voter_service

    election = voting_db.get_election(election_id)
    svc = election_service.get_web3_service()
    if not election or config.normalize_mode(election["mode"]) != "sepolia":
        return {"error": "Not a Sepolia election."}
    if svc is None:
        return {"error": "No Web3Service configured."}
    err = svc.connect_or_none()
    if err:
        return {"error": f"Cannot reach contract: {err}"}

    # Audit-3 fix 2: rows whose reveal failed are retried too - a
    # failed reveal (RPC hiccup, receipt timeout) leaves the
    # commitment on-chain and uncounted, and the Admin instruction
    # "run Reveal & Count again" must actually pick it up. The
    # hasVoted guard below keeps any retry from ever
    # double-counting.
    # Audit-4 fix 2: the retry set is "committed" + "reveal_failed"
    # ONLY. A plain "failed" row is a vote submission whose commit
    # never landed (or reverted): there is NO commitment on chain
    # for it, so revealVote would revert forever - it is not an
    # unrevealed vote and is never retried here.
    pending = [r for r in voting_db.get_pending_reveals(election_id)
               if r["status"] in ("committed", "reveal_failed")]
    summary = {"total": len(pending), "revealed": 0, "failed": 0,
               "skipped": 0, "rows": []}
    contract = svc.get_contract(election["contract_address"])
    # Audit-5 fix 9b: check the CONTRACT phase before touching any
    # row. Outside the Reveal phase every revealVote would revert;
    # the old code burned a failing transaction per row and marked
    # rows reveal_failed for what was really an operator sequencing
    # mistake. Refuse clearly and touch nothing.
    try:
        phase = int(contract.functions.getPhase(
            election["onchain_id"]).call())
    except Exception as exc:
        return {"error": "Reveal & Count refused: the election "
                         f"phase could not be read on-chain ({exc}). "
                         "No votes were touched."}
    if phase != 2:  # 2 == Reveal
        phase_name = ["Setup", "Voting", "Reveal", "Closed"][phase] \
            if 0 <= phase <= 3 else str(phase)
        security_log.log(
            "Blockchain", "reveal_wrong_phase",
            f"Reveal & Count refused for election {election_id}: "
            f"the contract is in phase {phase_name}, not Reveal. "
            "No rows were touched.", status="warn")
        return {"error": "Reveal & Count refused: the election is "
                         f"in its {phase_name} phase on-chain, not "
                         "the Reveal phase. Stop the election first "
                         "to begin the Reveal phase. No votes were "
                         "touched."}
    for row in pending:
        # Already revealed on-chain? -> safe retry: skip.
        wallet = voting_db.get_wallet(row["voter_id"])
        if not wallet:
            summary["failed"] += 1
            summary["rows"].append((row["id"], row["ballot_type"], "no-wallet"))
            continue
        try:
            already = contract.functions.hasVoted(
                election["onchain_id"], wallet["address"],
                voter_service._ballot_int(row["ballot_type"])).call()
        except Exception:
            already = False
        if already:
            voting_db.update_pending_reveal(row["id"], "revealed",
                                            row["reveal_tx_hash"])
            summary["skipped"] += 1
            summary["rows"].append((row["id"], row["ballot_type"], "already"))
            continue
        try:
            secret = wallet_service.decrypt_secret(row["encrypted_secret"])
            key = wallet_service.get_voter_key(wallet["address"])
        except Exception as exc:
            summary["failed"] += 1
            security_log.log("Blockchain", "reveal_prepare_failed",
                             f"Could not prepare reveal (row {row['id']}): "
                             f"{exc}", status="error")
            summary["rows"].append((row["id"], row["ballot_type"], "decrypt-failed"))
            continue
        try:
            fn = contract.functions.revealVote(
                election["onchain_id"],
                voter_service._ballot_int(row["ballot_type"]),
                secret["candidate_id"],
                bytes.fromhex(secret["nonce"]))
            tx = svc.send_transaction(fn, wallet["address"], key)
            receipt = svc.wait_receipt(tx)
            if getattr(receipt, "status", 1) != 1:
                raise RuntimeError("reveal reverted")
            voting_db.update_pending_reveal(row["id"], "revealed", tx)
            summary["revealed"] += 1
            summary["rows"].append((row["id"], row["ballot_type"], "revealed"))
            security_log.log("Blockchain", "reveal_success",
                             f"Revealed ballot {row['ballot_type']} "
                             f"(row {row['id']}).", tx_hash=tx, status="ok")
        except Exception as exc:
            # Audit-4 fix 2: a reveal failure gets its OWN status,
            # "reveal_failed" - the commitment IS on chain and still
            # unrevealed, unlike a plain "failed" row (a commit that
            # never landed). Only this status is retried above and
            # counted as unrevealed by the Finalize guard.
            voting_db.update_pending_reveal(row["id"], "reveal_failed")
            summary["failed"] += 1
            security_log.log("Blockchain", "reveal_failed",
                             f"Reveal failed for row {row['id']}: {exc}",
                             status="error")
            summary["rows"].append((row["id"], row["ballot_type"], "failed"))
    return summary


def incomplete_status(election_id: int) -> str:
    """Plain-language status of unrevealed/failed reveals.

    Audit-4 fix 2 wording: only rows with a real on-chain
    commitment (committed / reveal_failed / sent_unconfirmed) are
    described as the unrevealed remainder. Plain "failed" rows -
    vote submissions whose commit never landed - are reported in a
    separate neutral sentence, because they are not votes waiting
    to be revealed."""
    from database import voting_db
    pending = voting_db.get_pending_reveals(election_id)
    committed = [r for r in pending if r["status"] == "committed"]
    reveal_failed = [r for r in pending
                     if r["status"] == "reveal_failed"]
    failed = [r for r in pending if r["status"] == "failed"]
    unconfirmed = [r for r in pending
                   if r["status"] == "sent_unconfirmed"]
    if not pending:
        return "No commitments to reveal."
    if not committed and not reveal_failed and not unconfirmed:
        text = "All commitments revealed and counted on-chain."
        if failed:
            text += (f" ({len(failed)} vote submission(s) failed "
                     "before reaching the blockchain; they were "
                     "never votes and do not block Finalize.)")
        return text
    parts = []
    if committed:
        parts.append(f"{len(committed)} unrevealed")
    if reveal_failed:
        parts.append(f"{len(reveal_failed)} failed reveal(s)")
    if unconfirmed:
        parts.append(f"{len(unconfirmed)} commit(s) still "
                     "unconfirmed on-chain")
    text = (" + ".join(parts) + " remain. Run Reveal & Count again, "
            "or investigate failures before finalizing.")
    if failed:
        text += (f" Separately, {len(failed)} vote submission(s) "
                 "failed before reaching the blockchain; they are "
                 "not unrevealed votes.")
    return text

"""Election and candidate management (Admin app).

Sepolia phase control, contract status sync and persistent security
logging. Elections are Sepolia-only: the V1 local demo engine was
removed in the 2026-11-02 audit fix pass (legacy local rows remain
readable history but cannot be created, started or voted in).

Attach model (audit fix H1): the NA and PA records of one election
are two ballots of ONE on-chain election - they share a single
(contract, onchain_id); creating the second record ATTACHES to the
election the first record already created on-chain.
"""
import config
from database import voting_db
from services import security_log

# Admin-injected Web3Service (None until the Admin app connects).
_active_svc = None


def set_web3_service(svc):
    """Bind the Web3Service used for Sepolia elections (tests can inject
    an EthereumTester-backed service; the Admin app injects a real one)."""
    global _active_svc
    _active_svc = svc
    return svc


def get_web3_service():
    """Return the active Web3Service.

    The Admin app injects its connected service via set_web3_service.
    Other processes (the voter website) never get an injected service,
    so build one lazily from the configured RPC URL (.env) - without
    this the website could never cast a Sepolia vote and every attempt
    failed with 'Sepolia service is not configured'.
    """
    global _active_svc
    if _active_svc is None:
        try:
            from web3_service import Web3Service
            svc = Web3Service()
            if svc.connect_or_none() is None:
                _active_svc = svc
        except Exception:
            return None
    return _active_svc


# ---------------- creation / listing ----------------
def _paired_records(election) -> list:
    """All local Sepolia records sharing this election's
    (contract, onchain_id) - the NA record and its PA pair."""
    if not election or not election["contract_address"] \
            or election["onchain_id"] is None:
        return [election] if election else []
    addr = (election["contract_address"] or "").lower()
    return [e for e in voting_db.get_elections("sepolia")
            if (e["contract_address"] or "").lower() == addr
            and e["onchain_id"] == election["onchain_id"]]


def _set_status_for_records(election, status: str) -> None:
    """Phase changes apply to the whole on-chain election, so BOTH
    paired local records move together (audit fix H1)."""
    for rec in _paired_records(election):
        voting_db.set_election_status(rec["id"], status)


def create_election(title: str, ballot_type: str, mode: str = "sepolia",
                    onchain_id: int = None,
                    contract_address: str = None) -> tuple:
    """Create an election (Sepolia only).

    The election is created ON THE CONTRACT FIRST (signed by the
    Admin wallet via VOTING_ADMIN_KEY), then the local record is
    stored with the ASSIGNED on-chain id and the create tx hash. If
    the on-chain call fails, the whole create fails loudly - the UI
    never sees 'Election created' for an election that exists only
    locally.

    Attach rule (H1): if a record already exists for this
    (contract, onchain_id) with the COMPLEMENTARY ballot type, the
    new record attaches to that same on-chain election - no second
    createElection call. A second record with the SAME ballot type,
    or a third record, is refused.
    """
    mode = config.normalize_mode(mode)
    if mode != "sepolia":
        return False, ("Elections are Sepolia-only: the local mode "
                       "was removed and no local election can be "
                       "created.")
    if mode == "sepolia":
        if _active_svc is None:
            security_log.log(
                "Blockchain", "no_connection",
                "Sepolia election create attempted without a connected "
                "Web3Service.", status="error")
            return False, ("Connect to Sepolia first (Blockchain Controls "
                           "tab -> Connect).")
        if not onchain_id:
            return False, "Onchain ID is required for a Sepolia election."
        if not contract_address:
            return False, ("Contract address is required for a Sepolia "
                           "election.")
        dup = [e for e in voting_db.get_elections("sepolia")
               if (e["contract_address"] or "").lower()
               == contract_address.lower()
               and e["onchain_id"] == int(onchain_id)]
        if len(dup) >= 2:
            security_log.log(
                "Blockchain", "create_election_failed",
                f"Third record blocked: contract {contract_address} "
                f"id {onchain_id} already has both an NA and a PA "
                "record.", status="error")
            return False, ("This on-chain election already has both "
                           "its NA and PA records. One on-chain "
                           "election carries exactly two ballots.")
        if len(dup) == 1 and dup[0]["ballot_type"] == ballot_type:
            security_log.log(
                "Blockchain", "create_election_failed",
                f"Duplicate on-chain election blocked: contract "
                f"{contract_address} id {onchain_id} already used by "
                f"local election {dup[0]['id']}.", status="error")
            return False, ("This contract + Onchain ID is already used "
                           f"by local election {dup[0]['id']} "
                           f"('{dup[0]['title']}'). Use a different "
                           "Onchain ID.")
        if len(dup) == 1:
            # ATTACH: the complementary ballot of an election that
            # already exists on-chain. No createElection call - just
            # record the pair, after confirming the chain knows it.
            try:
                contract = _active_svc.get_contract(contract_address)
                exists = _sepolia_election_exists(contract,
                                                  int(onchain_id))
            except Exception:
                exists = False
            if not exists:
                return False, ("Cannot attach: election "
                               f"{onchain_id} does not exist on-chain "
                               "at this contract address.")
            stored_ok, store_msg = voting_db.create_election(
                title, ballot_type, "sepolia", int(onchain_id),
                contract_address,
                create_tx_hash=dup[0]["create_tx_hash"] or "")
            if not stored_ok:
                return False, ("The local record could not be saved: "
                               f"{store_msg}")
            security_log.log(
                "Blockchain", "election_attached",
                f"{ballot_type} record attached to on-chain election "
                f"{onchain_id} (pair of local election "
                f"{dup[0]['id']}).", status="ok")
            return True, (f"{ballot_type} ballot attached to the "
                          f"existing on-chain election {onchain_id} "
                          "- both ballots now share one election.")
        ok, msg, assigned, tx = create_sepolia_election_onchain(
            _active_svc, title, onchain_id, contract_address)
        if not ok:
            return False, msg
        stored_ok, store_msg = voting_db.create_election(
            title, ballot_type, "sepolia", assigned, contract_address,
            create_tx_hash=tx)
        if not stored_ok:
            security_log.log(
                "Blockchain", "create_election_failed",
                f"On-chain OK (id {assigned}) but local save failed: "
                f"{store_msg}", status="error")
            return False, ("Created on-chain but the local record could "
                           f"not be saved: {store_msg}")
        return True, (f"Sepolia election created on-chain (id {assigned}, "
                      f"tx {tx[:16]}...) and saved locally.")
    return voting_db.create_election(title, ballot_type, mode)


def create_sepolia_election_onchain(svc, title: str, onchain_id,
                                    contract_address: str) -> tuple:
    """Call VotingContract.createElection, signed by the Admin wallet.

    Returns (ok, message, assigned_onchain_id, create_tx_hash). Never
    writes the local database - the caller does that only on success.
    """
    err = svc.connect_or_none()
    if err:
        security_log.log("Blockchain", "rpc_failure",
                         f"Cannot reach Sepolia: {err}", status="error")
        return False, f"Cannot reach Sepolia: {err}", None, ""
    try:
        contract = svc.get_contract(contract_address)
    except Exception as exc:
        security_log.log("Blockchain", "wrong_contract",
                         f"Bad contract address '{contract_address}': {exc}",
                         status="error")
        return False, f"Bad contract address: {exc}", None, ""
    if not svc.code_exists(contract_address):
        security_log.log("Blockchain", "wrong_contract",
                         "No bytecode at the configured contract address.",
                         status="error")
        return False, "No bytecode at the configured contract address.", \
            None, ""
    if _sepolia_election_exists(contract, onchain_id):
        security_log.log("Blockchain", "create_election_failed",
                         f"Election id {onchain_id} already exists "
                         "on-chain.", status="error")
        return False, (f"Election id {onchain_id} already exists on-chain "
                       "- use a different Onchain ID."), None, ""
    # One open election at a time: the contract REVERTS a create
    # while the previous election is still open, which wastes gas
    # and surfaces only as a bare "reverted on chain" (seen live
    # 2026-10-31: creates for ids 8 and 9 reverted while election
    # 7 sat open in Setup). Check first and say it plainly.
    try:
        last_id = int(contract.functions.lastElectionId().call())
        if last_id and _sepolia_election_exists(contract, last_id):
            last_phase = int(contract.functions.getPhase(last_id).call())
            if last_phase != 3:  # 3 = Closed
                security_log.log("Blockchain", "create_election_failed",
                                 f"createElection({onchain_id}) blocked: "
                                 f"election {last_id} is still open "
                                 "on-chain. Close it before creating "
                                 "a new one.", status="error")
                return False, (f"Election {last_id} is still open "
                               "on-chain. Close it first (Stop -> "
                               "Reveal, then Finalize in Blockchain "
                               "Controls), then create the new "
                               "election."), None, ""
    except Exception:
        pass  # the guard must never block a create by itself
    try:
        fn = contract.functions.createElection(int(onchain_id), title)
        tx = svc.send_transaction(fn, _owner_address(svc), _owner_key())
        receipt = svc.wait_receipt(tx)
        if getattr(receipt, "status", 1) != 1:
            raise RuntimeError("createElection reverted on chain")
        # Read back the id the contract actually stores so the local
        # record can never keep a value that differs from the chain.
        # Take it from THIS transaction's ElectionCreated event
        # first: a single counter read can hit a lagging RPC node
        # that still reports the PREVIOUS election (seen live
        # 2026-10-31: election 6 created, the app read back 3 and
        # stored 3, so every later step hit the old CLOSED
        # election - "phase is 3, not Setup"). The receipt is
        # authoritative; the counter is only a polled fallback.
        assigned = None
        try:
            from web3.logs import DISCARD
            events = contract.events.ElectionCreated().process_receipt(
                receipt, errors=DISCARD)
            if events:
                assigned = int(events[0]["args"]["electionId"])
        except Exception:
            assigned = None
        if assigned is None:
            import time
            for _ in range(10):
                assigned = int(contract.functions.lastElectionId().call())
                if assigned == int(onchain_id):
                    break
                time.sleep(2)
        if assigned != int(onchain_id):
            # Audit-5 hygiene: never save a last-polled id that did
            # not match - that is exactly how a local record once
            # ended up pointing at an old, closed election.
            raise RuntimeError(
                f"the contract did not confirm the new election id "
                f"{onchain_id} (last value read: {assigned})")
    except Exception as exc:
        security_log.log("Blockchain", "create_election_failed",
                         f"createElection({onchain_id}) failed: {exc}",
                         status="error")
        return False, f"On-chain creation failed: {_plain_revert(exc)}", \
            None, ""
    security_log.log("Blockchain", "election_created_onchain",
                     f"Election {assigned} created on-chain.",
                     tx_hash=tx, status="ok")
    return True, "Election created on-chain.", assigned, tx


def _sepolia_election_exists(contract, onchain_id) -> bool:
    """True when the contract actually knows this election.

    getTitle() is a safe getter: it returns '' for an unknown id instead
    of reverting, so this never raises on a missing election.
    """
    try:
        return bool(contract.functions.getTitle(int(onchain_id)).call())
    except Exception:
        return False


def add_candidate_onchain(svc, election, name, party, symbol,
                            constituency, ballot_type,
                            candidate_id=None, photo_ref="") -> tuple:
    """Call VotingContract.addCandidate signed by the Admin wallet.

    Returns (ok, message, tx_hash).  Never writes the local database -
    the caller (admin_desktop) does that only on success.
    On failure logs to Security & Log and returns (False, reason, "").
    """
    from services import security_log as _sl

    if svc is None:
        _sl.log("Blockchain", "add_candidate_no_svc",
                "Sepolia candidate add attempted without Web3Service.",
                status="error")
        return False, "Not connected to Sepolia. Click Connect first.", ""

    err = svc.connect_or_none()
    if err:
        _sl.log("Blockchain", "rpc_failure",
                f"addCandidate RPC failure: {err}", status="error")
        return False, f"Cannot reach Sepolia: {err}", ""

    contract = svc.get_contract(election["contract_address"])

    # Guard: contract existence check
    try:
        if not svc.code_exists(election["contract_address"]):
            _sl.log("Blockchain", "wrong_contract",
                    f"No bytecode at {election['contract_address']}",
                    status="error")
            return False, "No contract at the configured address.", ""
    except Exception as exc:
        return False, f"Contract error: {exc}", ""

    # Guard: election must exist on-chain
    if not _sepolia_election_exists(contract, election["onchain_id"]):
        _sl.log("Blockchain", "election_not_onchain",
                f"Candidate add blocked: election {election['onchain_id']} "
                "not created on-chain.", status="error")
        return False, "Election not on-chain yet. Create it with Mode=Sepolia first.", ""

    # Guard: Setup phase only
    try:
        phase = contract.functions.getPhase(election["onchain_id"]).call()
        if phase != 0:  # 0 = Setup
            _sl.log("Blockchain", "add_candidate_wrong_phase",
                    f"Candidate add rejected: phase is {phase}, "
                    "not Setup.", status="error")
            return False, "Cannot add candidates: election is past Setup phase. Candidates can only be added before voting starts.", ""
    except Exception as exc:
        _sl.log("Blockchain", "phase_read_failed",
                f"Could not read phase for election "
                f"{election['onchain_id']}: {exc}", status="error")
        return False, f"Cannot read election phase: {exc}", ""

    if candidate_id is None:
        _sl.log("Blockchain", "add_candidate_failed",
                "addCandidate called without a candidate_id.", status="error")
        return False, "Internal error: candidate_id missing.", ""

    # Make the on-chain call. The contract signature is
    # addCandidate(electionId, candidateId, name, photoRef, party,
    # symbol, constituency, assemblyType) - the candidateId is the
    # candidate's LOCAL database id (the same id commit/reveal use).
    try:
        assembly_type = 0 if ballot_type == "NA" else 1
        fn = contract.functions.addCandidate(
            election["onchain_id"], int(candidate_id), name,
            photo_ref or "", party, symbol, constituency, assembly_type)
        owner = _owner_address(svc)
        tx = svc.send_transaction(fn, owner, _owner_key())
        receipt = svc.wait_receipt(tx)
        if getattr(receipt, "status", 1) != 1:
            raise RuntimeError(
                f"addCandidate reverted. "
                f"https://sepolia.etherscan.io/tx/{tx}")
        _sl.log("Blockchain", "candidate_added_onchain",
                f"Election {election['onchain_id']}: '{name}' "
                f"({party}) added on-chain. tx: {tx}",
                tx_hash=tx, status="ok")
        return True, f"Candidate added on-chain (tx {tx[:16]}...)", tx
    except Exception as exc:
        _sl.log("Blockchain", "add_candidate_failed",
                f"Election {election['onchain_id']}: addCandidate failed: "
                f"{exc}", status="error")
        return False, f"Contract rejected: {_plain_revert(exc)}", ""


def _candidate_chain_guard(svc, election, action: str):
    """Shared guards for candidate add/edit/remove on-chain.
    Returns (contract, error_message); error_message '' means go."""
    from services import security_log as _sl
    if svc is None:
        return None, "Not connected to Sepolia. Click Connect first."
    err = svc.connect_or_none()
    if err:
        return None, f"Cannot reach Sepolia: {err}"
    contract = svc.get_contract(election["contract_address"])
    try:
        if not svc.code_exists(election["contract_address"]):
            return None, "No contract at the configured address."
    except Exception as exc:
        return None, f"Contract error: {exc}"
    if not _sepolia_election_exists(contract, election["onchain_id"]):
        return None, ("Election not on-chain yet. Create it with "
                      "Mode=Sepolia first.")
    try:
        phase = contract.functions.getPhase(
            election["onchain_id"]).call()
        if phase != 0:  # 0 = Setup
            return None, (f"Cannot {action} candidates: election is "
                          "past Setup phase. Candidates can only be "
                          "managed before voting starts.")
    except Exception as exc:
        return None, f"Cannot read election phase: {exc}"
    return contract, ""


def edit_candidate_onchain(svc, election, candidate_id, name, party,
                           symbol, constituency, ballot_type,
                           photo_ref="") -> tuple:
    """Call VotingContract.editCandidate signed by the Admin wallet
    (audit fix: edits used to be local-only). Returns (ok, msg, tx)."""
    from services import security_log as _sl
    contract, err_msg = _candidate_chain_guard(svc, election, "edit")
    if contract is None:
        _sl.log("Blockchain", "edit_candidate_failed",
                f"Election {election['onchain_id']}: {err_msg}",
                status="error")
        return False, err_msg, ""
    try:
        assembly_type = 0 if ballot_type == "NA" else 1
        fn = contract.functions.editCandidate(
            election["onchain_id"], int(candidate_id), name,
            photo_ref or "", party, symbol, constituency, assembly_type)
        tx = svc.send_transaction(fn, _owner_address(svc), _owner_key())
        receipt = svc.wait_receipt(tx)
        if getattr(receipt, "status", 1) != 1:
            raise RuntimeError(f"editCandidate reverted (tx {tx})")
        _sl.log("Blockchain", "candidate_edited_onchain",
                f"Election {election['onchain_id']}: candidate "
                f"{candidate_id} ('{name}') edited on-chain.",
                tx_hash=tx, status="ok")
        return True, f"Candidate updated on-chain (tx {tx[:16]}...)", tx
    except Exception as exc:
        _sl.log("Blockchain", "edit_candidate_failed",
                f"Election {election['onchain_id']}: editCandidate "
                f"failed: {exc}", status="error")
        return False, f"Contract rejected: {_plain_revert(exc)}", ""


def remove_candidate_onchain(svc, election, candidate_id) -> tuple:
    """Call VotingContract.removeCandidate signed by the Admin
    wallet (audit fix: removals used to be local-only). The contract
    marks the candidate inactive; the caller deletes the local row
    only on success. Returns (ok, msg, tx)."""
    from services import security_log as _sl
    contract, err_msg = _candidate_chain_guard(svc, election, "remove")
    if contract is None:
        _sl.log("Blockchain", "remove_candidate_failed",
                f"Election {election['onchain_id']}: {err_msg}",
                status="error")
        return False, err_msg, ""
    try:
        fn = contract.functions.removeCandidate(
            election["onchain_id"], int(candidate_id))
        tx = svc.send_transaction(fn, _owner_address(svc), _owner_key())
        receipt = svc.wait_receipt(tx)
        if getattr(receipt, "status", 1) != 1:
            raise RuntimeError(f"removeCandidate reverted (tx {tx})")
        _sl.log("Blockchain", "candidate_removed_onchain",
                f"Election {election['onchain_id']}: candidate "
                f"{candidate_id} removed on-chain.",
                tx_hash=tx, status="ok")
        return True, f"Candidate removed on-chain (tx {tx[:16]}...)", tx
    except Exception as exc:
        _sl.log("Blockchain", "remove_candidate_failed",
                f"Election {election['onchain_id']}: removeCandidate "
                f"failed: {exc}", status="error")
        return False, f"Contract rejected: {_plain_revert(exc)}", ""


def get_onchain_candidate_count(svc, election) -> int | None:
    """Return the on-chain candidate count, or None if unreachable."""
    if svc is None:
        return None
    err = svc.connect_or_none()
    if err:
        return None
    try:
        contract = svc.get_contract(election["contract_address"])
        return contract.functions.getCandidateCount(
            election["onchain_id"]).call()
    except Exception:
        return None


def _plain_revert(exc) -> str:
    """Plain-language explanation for common contract reverts."""
    low = str(exc).lower()
    if "previous election not closed" in low:
        return ("The previous election is still open. "
                "Finalize/close it before creating a new election.")
    if "election exists" in low:
        return "An election with this Onchain ID already exists on-chain."
    if "not owner" in low:
        return "The Admin wallet is not the contract owner."
    if "insufficient funds" in low:
        return "The Admin wallet lacks Sepolia test ETH for gas."
    if "no candidates" in low:
        return "No candidates on-chain for this election. Add candidates first."
    return str(exc)


def list_elections(mode: str = None) -> list:
    if mode:
        mode = config.normalize_mode(mode)
    return voting_db.get_elections(mode)


def _unregistered_eligible_voters(svc, election) -> set:
    """The ids of voters eligible for THIS ballot who are not
    registered on-chain (audit fix: Start Voting pre-check). A voter
    is eligible when his halqa for this ballot has candidates in
    this election (or, with no candidates yet, when he has a halqa
    at all). Raises on infrastructure failure - the caller must
    fail CLOSED (audit-5 fix 8)."""
    from services import voter_service
    contract = svc.get_contract(election["contract_address"])
    consts = {c["constituency"]
              for c in voting_db.get_candidates(election["id"])}
    found = set()
    with voting_db.get_connection() as conn:
        voters = conn.execute(
            "SELECT * FROM voters WHERE COALESCE(retired, 0) = 0"
        ).fetchall()
    for voter in voters:
        halqa = voter_service.halqa_for_ballot(
            voter["constituency"],
            voter["provincial_constituency"]
            if "provincial_constituency" in voter.keys() else "",
            election["ballot_type"])
        if consts:
            if halqa not in consts:
                continue
        elif halqa == "NO-HALQA":
            continue
        wallet = voting_db.get_wallet(voter["id"])
        registered = False
        if wallet is not None:
            # An isRegistered read failure counts as NOT registered:
            # the check fails closed rather than waving the voter
            # through (audit-5 fix 8).
            try:
                registered = bool(contract.functions.isRegistered(
                    wallet["address"]).call())
            except Exception:
                registered = False
        if not registered:
            found.add(voter["id"])
    return found


def start_election(election_id: int) -> tuple:
    """Sepolia: call setPhase(Voting) on-chain - but only once every
    eligible voter is registered on-chain (registration locks when
    voting starts, so an unregistered voter discovered later could
    never vote)."""
    election = voting_db.get_election(election_id)
    if not election:
        return False, "Election not found."
    if config.normalize_mode(election["mode"]) != "sepolia":
        return False, ("This is a legacy local election; the local "
                       "mode was removed and it cannot be started.")
    if _active_svc is not None:
        # Audit-5 fixes 7+8: the pre-check covers BOTH ballots of
        # the shared on-chain election (the NA and PA records), and
        # it FAILS CLOSED - any error aborts the start with the
        # error surfaced. The old code defaulted unregistered=0 on
        # exception, silently starting elections that eligible
        # voters could never vote in.
        try:
            unregistered_ids = set()
            for rec in _paired_records(election):
                unregistered_ids |= _unregistered_eligible_voters(
                    _active_svc, rec)
            unregistered = len(unregistered_ids)
        except Exception as exc:
            security_log.log(
                "Blockchain", "start_blocked_check_failed",
                f"Start Voting blocked for election {election_id}: "
                f"the registration pre-check failed ({exc}). "
                "Nothing was started.", status="error")
            return False, (f"Start Voting blocked: the registration "
                           f"pre-check could not be completed "
                           f"({exc}). Nothing was started - check "
                           "the connection and try again.")
        if unregistered:
            security_log.log(
                "Blockchain", "start_blocked_unregistered",
                f"Start Voting blocked for election {election_id}: "
                f"{unregistered} eligible voter(s) are not "
                "registered on-chain.", status="warn")
            return False, (f"Start Voting blocked: {unregistered} "
                           "eligible voter(s) are not registered "
                           "on-chain yet. Run wallet provisioning "
                           "first - registration is impossible after "
                           "voting starts.")
    return _sepolia_set_phase(election, "Voting")


def stop_election(election_id: int) -> tuple:
    """Sepolia: start the Reveal phase (not the final close)."""
    election = voting_db.get_election(election_id)
    if not election:
        return False, "Election not found."
    if config.normalize_mode(election["mode"]) != "sepolia":
        return False, ("This is a legacy local election; the local "
                       "mode was removed and it cannot be stopped.")
    return _sepolia_set_phase(election, "Reveal")


def unrevealed_commitment_count(election) -> int:
    """Committed-but-unrevealed votes across BOTH paired records of
    this on-chain election.

    Audit-4 fix 2: counts ONLY rows that hold a real on-chain
    commitment still waiting to be revealed - 'sending',
    'committed', 'sent_unconfirmed' (a sent_unconfirmed commit may
    already be on chain, audit-3 fix 1) and 'reveal_failed' (the
    commit landed but its reveal failed, audit-4 fix 2). A plain
    'failed' row is a vote submission whose commit never landed or
    reverted - there is no commitment on chain for it - so it no
    longer blocks Finalize."""
    total = 0
    for rec in _paired_records(election):
        for row in voting_db.get_pending_reveals(rec["id"]):
            if row["status"] in ("sending", "committed",
                                 "sent_unconfirmed", "reveal_failed"):
                total += 1
    return total


def finalize_sepolia(election_id: int, force: bool = False) -> tuple:
    """Sepolia: Reveal -> Closed (owner transition) then update local.

    Guard (audit fix): while committed-but-unrevealed votes exist,
    Finalize is BLOCKED - closing would erase those votes from the
    count forever. It proceeds only when the caller passes
    force=True, which the Admin UI sets solely after the admin
    confirms the override in its warning dialog. There is no silent
    path past this guard."""
    election = voting_db.get_election(election_id)
    if not election or config.normalize_mode(election["mode"]) != "sepolia":
        return False, "Not a Sepolia election."
    unrevealed = unrevealed_commitment_count(election)
    if unrevealed and not force:
        security_log.log(
            "Blockchain", "finalize_blocked",
            f"Finalize blocked for election {election_id}: "
            f"{unrevealed} committed vote(s) have not been revealed "
            "and counted yet.", status="warn")
        return False, (f"Finalize blocked: {unrevealed} committed "
                       "vote(s) have not been revealed and counted "
                       "yet. Run Reveal & Count first - closing now "
                       "would leave those votes uncounted.")
    if unrevealed and force:
        security_log.log(
            "Blockchain", "finalize_forced",
            f"Finalize FORCED for election {election_id} with "
            f"{unrevealed} unrevealed commitment(s), after the "
            "admin's explicit confirmation.", status="warn")
    return _sepolia_set_phase(election, "Closed")


def _sepolia_set_phase(election, new_phase) -> tuple:
    svc = _active_svc
    if svc is None:
        security_log.log("Blockchain", "no_connection",
                         "Sepolia election selected but no Web3Service "
                         "injected. Open the Admin app's Blockchain tab first.")
        return False, "No Web3Service configured (see Blockchain tab)."
    err = svc.connect_or_none()
    if err:
        return False, f"Cannot reach contract: {err}"
    try:
        contract = svc.get_contract(election["contract_address"]) \
            if election["contract_address"] else None
    except Exception as exc:
        return False, f"Bad contract address: {exc}"
    if contract is None:
        return False, "No contract address for this election."
    # Existence check FIRST: a friendly message instead of a raw revert
    # dump when the election was never created on-chain.
    if not _sepolia_election_exists(contract, election["onchain_id"]):
        security_log.log("Blockchain", "election_not_onchain",
                         f"Phase change blocked: election "
                         f"{election['onchain_id']} does not exist on-chain.",
                         status="error")
        return False, ("Election not created on-chain yet. Connect, then "
                       "recreate it from the Elections tab with "
                       "Mode=Sepolia so createElection is sent.")
    try:
        fn = contract.functions.setPhase(election["onchain_id"],
                                         _phase_to_int(new_phase))
        owner = _owner_address(svc)
        tx = svc.send_transaction(fn, owner, _owner_key())
        receipt = svc.wait_receipt(tx)
        if getattr(receipt, "status", 1) != 1:
            return False, "Transaction reverted on chain."
    except Exception as exc:
        security_log.log("Blockchain", "phase_change_failed",
                         f"setPhase({new_phase}) failed: {exc}",
                         status="error")
        if "no such election" in str(exc).lower():
            return False, ("Election not created on-chain yet. Recreate "
                           "the Sepolia election while connected so "
                           "createElection is sent.")
        return False, f"Contract phase change failed: {_plain_revert(exc)}"
    _set_status_for_records(election, _status_for_phase(new_phase))
    security_log.log("Blockchain", "phase_changed",
                     f"Contract phase -> {new_phase}", tx_hash=tx,
                     status="ok")
    return True, f"Contract phase set to {new_phase} (tx {tx[:16]}...)"


# ---------------- Sepolia helpers ----------------
def _phase_to_int(name: str) -> int:
    return {"Setup": 0, "Voting": 1, "Reveal": 2, "Closed": 3}[name]


def _status_for_phase(name: str) -> str:
    # H7: Reveal is its OWN local status - mapping it to "active"
    # made the website believe voting was still open while the
    # contract was already in the Reveal phase.
    return {"Setup": "pending", "Voting": "active", "Reveal": "reveal",
            "Closed": "closed"}[name]


def _owner_key() -> str | None:
    """Owner private key: VOTING_ADMIN_KEY env in real use; None is fine
    for tester-based (unlocked) providers where we don't sign."""
    try:
        from web3_service import admin_key
        return admin_key()
    except Exception:
        return None


def _owner_address(svc) -> str:
    """Owner address: from env key if possible, else the tester owner."""
    key = _owner_key()
    if key:
        return svc.w3.eth.account.from_key(key).address
    # EthereumTesterProvider default owner is the first account. A
    # real RPC node returns NO accounts, so without a key there is
    # no sender: say that plainly instead of dying with "list index
    # out of range" (the usual cause is running the app from a
    # folder whose .env file is missing, e.g. a fresh zip extract -
    # the zip excludes .env on purpose).
    accounts = svc.w3.eth.accounts
    if not accounts:
        raise RuntimeError(
            "Admin key not found: VOTING_ADMIN_KEY is not set and "
            "this folder has no .env file. Run the app from the "
            "project folder that contains your .env, or copy .env "
            "into this folder first.")
    return accounts[0]


def chain_current_election(svc, contract_address) -> dict:
    """Read the contract DIRECTLY and report its latest election.

    The Admin app's local list only knows the elections saved in this
    folder's database; the chain is the source of truth for what is
    actually running (Fahad's requirement, 2026-10-31). Returns a dict:
    exists, onchain_id, title, phase, phase_name, candidates, running
    (running = the election exists and is not Closed yet).
    """
    out = {"exists": False, "onchain_id": None, "title": "",
           "phase": None, "phase_name": "", "candidates": 0,
           "running": False}
    if not contract_address:
        return out
    contract = svc.get_contract(contract_address)
    last_id = int(contract.functions.lastElectionId().call())
    if not last_id or not _sepolia_election_exists(contract, last_id):
        return out
    phase = int(contract.functions.getPhase(last_id).call())
    out.update(exists=True, onchain_id=last_id,
               title=contract.functions.getTitle(last_id).call(),
               phase=phase,
               phase_name=["Setup", "Voting", "Reveal", "Closed"][phase],
               candidates=int(contract.functions.getCandidateCount(
                   last_id).call()),
               running=phase != 3)
    return out

def sync_contract_phase(election_id: int) -> tuple:
    """Read the contract phase and make the local status match."""
    election = voting_db.get_election(election_id)
    svc = _active_svc
    if not election or config.normalize_mode(election["mode"]) != "sepolia":
        return False, "Not a Sepolia election."
    if svc is None:
        return False, "No Web3Service configured."
    err = svc.connect_or_none()
    if err:
        return False, f"Cannot reach contract: {err}"
    try:
        contract = svc.get_contract(election["contract_address"])
        phase = contract.functions.getPhase(
            election["onchain_id"]).call()
        name = ["Setup", "Voting", "Reveal", "Closed"][phase]
        _set_status_for_records(election, _status_for_phase(name))
        return True, f"Contract phase is {name}; local status updated."
    except Exception as exc:
        return False, f"Could not read contract phase: {exc}"


def election_stats(election_id: int) -> dict:
    """Total votes, eligible constituencies and turnout estimate."""
    election = voting_db.get_election(election_id)
    if not election:
        return {}
    candidates = voting_db.get_candidates(election_id)
    constituencies = sorted({c["constituency"] for c in candidates})
    with voting_db.get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM pending_reveals"
            " WHERE election_id=? AND status='revealed'",
            (election_id,)).fetchone()["n"]
        # Eligible voters = voters whose halqa FOR THIS BALLOT has
        # candidates in this election. Audit-5 fix 14: for a PA
        # election the candidate constituencies are provincial, so
        # voters must be counted by their PROVINCIAL constituency
        # field - counting voters.constituency (the NA halqa) made
        # PA turnout meaningless.
        halqa_field = ("provincial_constituency"
                       if election["ballot_type"] == "PA"
                       else "constituency")
        eligible = 0
        for constituency in constituencies:
            eligible += conn.execute(
                f"SELECT COUNT(*) AS n FROM voters WHERE "
                f"{halqa_field}=? AND COALESCE(retired, 0) = 0",
                (constituency,)).fetchone()["n"]
    turnout = (total / eligible * 100) if eligible else 0.0
    return {"total_votes": total, "eligible": eligible,
            "turnout_percent": round(turnout, 1)}


def verify_deployed_contract(election_id: int) -> tuple:
    """Sepolia: confirm contract code exists and phase is readable."""
    election = voting_db.get_election(election_id)
    svc = _active_svc
    if not election or config.normalize_mode(election["mode"]) != "sepolia":
        return False, "Not a Sepolia election."
    if svc is None:
        return False, "No Web3Service configured."
    err = svc.connect_or_none()
    if err:
        security_log.log("Blockchain", "wrong_chain",
                        f"Contract verification failed: {err}", status="error")
        return False, err
    try:
        contract = svc.get_contract(election["contract_address"])
        if not _sepolia_election_exists(contract, election["onchain_id"]):
            return False, ("Contract deployed, but this election was never "
                           "created on-chain. Recreate it with "
                           "Mode=Sepolia while connected.")
        exists = svc.code_exists(election["contract_address"])
        phase = contract.functions.getPhase(election["onchain_id"]).call()
        name = ["Setup", "Voting", "Reveal", "Closed"][phase]
        if not exists:
            return False, "No bytecode at the stored contract address."
        return True, (f"Contract deployed and verified. Chain matches; "
                      f"on-chain phase: {name}.")
    except Exception as exc:
        security_log.log("Blockchain", "wrong_contract",
                         f"Contract verification failed: {exc}",
                         status="error")
        return False, f"Contract verification failed: {_plain_revert(exc)}"


def list_voter_wallets() -> list:
    """Wallet associations for the Admin app (public addresses only)."""
    rows = voting_db.get_wallet if hasattr(voting_db, "get_wallet") else None
    with voting_db.get_connection() as conn:
        return conn.execute(
            "SELECT w.*, v.constituency FROM wallets w JOIN voters v"
            " ON v.id = w.voter_id ORDER BY w.id").fetchall()

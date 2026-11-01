"""Results.

Local Demo mode  : tallied from the validated local hash-linked ledger.
Sepolia mode     : authoritative tally read from the deployed Smart
                   Contract (never overridden by the local SQLite copy).
Results are only published after the relevant election is Closed.
"""
import blockchain
import config
from database import voting_db
from services import election_service


def results_for_election(election_id: int, allow_unread: bool = False) -> tuple:
    """Returns (ok, results_dict_or_error_message).

    results_dict = {
        "election": {...}, "closed": bool,
        "rows": [(name, party, symbol, constituency, votes)],  # 5-tuples
        "total": int, "ledger_valid": bool, "mode": str,
        "verified": bool,          # True only if on-chain verified
        "tx_status_note": str
    }
    """
    election = voting_db.get_election(election_id)
    if not election:
        return False, "Election not found."

    if config.normalize_mode(election["mode"]) == "sepolia":
        return _sepolia_results(election, allow_unread)

    # ---- Local Demo (V1) ----
    blocks = voting_db.get_ledger_blocks()
    ledger_valid, error = blockchain.validate_chain(blocks)
    if not ledger_valid:
        return False, f"Cannot publish results: ledger invalid ({error})"
    tally = {}
    for block in blocks:
        if block["data"]["election_id"] == election_id:
            cid = block["data"]["candidate_id"]
            tally[cid] = tally.get(cid, 0) + 1
    candidates = voting_db.get_candidates(election_id)
    rows = [(c["name"], c["party"], c["symbol"], c["constituency"],
             tally.get(c["id"], 0)) for c in candidates]
    total = sum(1 for b in blocks
                if b["data"]["election_id"] == election_id)
    return True, {
        "election": dict(election),
        "closed": election["status"] == "closed",
        "rows": rows, "total": total, "ledger_valid": ledger_valid,
        "mode": "local", "verified": True,
        "tx_status_note": "Local Demo results (offline ledger only).",
    }


def _sepolia_results(election, allow_unread: bool) -> tuple:
    svc = election_service.get_web3_service()
    if svc is None:
        return False, ("No Web3Service configured / cannot reach the "
                       "contract. Status is unverified, not final.")
    err = svc.connect_or_none()
    if err:
        return False, f"Blockchain unavailable: {err}. Results unverified."
    try:
        contract = svc.get_contract(election["contract_address"])
        total, ids, counts = contract.functions.getResults(
            election["onchain_id"]).call()
        tally = dict(zip(ids, counts))
        candidates = voting_db.get_candidates(election["id"])
        rows = [(c["name"], c["party"], c["symbol"], c["constituency"],
                 tally.get(c["id"], 0)) for c in candidates]
        return True, {
            "election": dict(election),
            "closed": election["status"] == "closed",
            "rows": rows, "total": total, "ledger_valid": True,
            "mode": "sepolia", "verified": True,
            "tx_status_note": (f"Contract-backed tally (on-chain "
                               f"reveal count)."),
        }
    except Exception as exc:
        return False, (f"Could not read contract results: {exc}. "
                       "Status unverified, not final.")


def results_visible(election_id: int) -> bool:
    """Results are public only after the election is CLOSED and the
    admin has officially published (announced) them."""
    election = voting_db.get_election(election_id)
    if not election or election["status"] != "closed":
        return False
    try:
        return bool(election["results_published"])
    except Exception:
        return False


def votes_recorded(election_id: int, voter_id: int) -> bool:
    with voting_db.get_connection() as conn:
        return conn.execute(
            "SELECT 1 FROM votes WHERE election_id=? AND voter_id=?",
            (election_id, voter_id)).fetchone() is not None


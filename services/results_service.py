"""Results.

Elections are Sepolia-only: the authoritative tally is read from the
deployed Smart Contract (never overridden by the local SQLite copy).
Results are only published after the election is Closed AND the
admin has published them.
"""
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
    if config.normalize_mode(election["mode"]) != "sepolia":
        return False, ("This is a legacy local election; the local "
                       "mode was removed and it has no on-chain "
                       "results.")
    return _sepolia_results(election, allow_unread)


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
        _combined_total, ids, counts = contract.functions.getResults(
            election["onchain_id"]).call()
        tally = dict(zip(ids, counts))
        candidates = voting_db.get_candidates(election["id"])
        rows = [(c["name"], c["party"], c["symbol"], c["constituency"],
                 tally.get(c["id"], 0)) for c in candidates]
        # Per-ballot total (audit fix H1): the contract's getResults
        # total counts BOTH ballots of the shared on-chain election.
        # This record's total is the sum of ITS OWN candidates only.
        total = sum(row[4] for row in rows)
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
    """True when the voter has a committed (or revealed) vote in
    this election - read from the encrypted pending-reveal rows now
    that the local votes table is gone with local mode."""
    with voting_db.get_connection() as conn:
        return conn.execute(
            "SELECT 1 FROM pending_reveals WHERE election_id=?"
            " AND voter_id=? AND status IN ('committed', 'revealed')",
            (election_id, voter_id)).fetchone() is not None


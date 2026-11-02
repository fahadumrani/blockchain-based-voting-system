"""Unified persistent Security & Log service for V2.

Categories must be safe to log. NEVER log: private keys, passwords, OTP
secrets, raw CNICs, nonces or unrevealed candidate selections.
"""
from database import voting_db


def log(source: str, event: str, message: str, tx_hash: str = "",
        status: str = "", cnic_hash: str = "") -> bool:
    """Persist a log entry. source is 'Website', 'Blockchain',
    'Admin' or 'NADRA'. cnic_hash carries the keyed CNIC hash for
    login events (H4) - never a raw CNIC.

    Never raises - logging must not crash callers even if the DB is
    down - but a failure is NO LONGER silent (audit fix): it is
    written to stderr and False is returned."""
    try:
        voting_db.log_security(source, event, message, tx_hash, status,
                               cnic_hash)
        return True
    except Exception as exc:
        import sys as _sys
        print(f"[security_log] FAILED to record {source}/{event}: "
              f"{exc}", file=_sys.stderr)
        return False


def get_entries(limit: int = 200) -> list:
    try:
        return voting_db.get_security_log(limit)
    except Exception:
        return []

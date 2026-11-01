"""Unified persistent Security & Log service for V2.

Categories must be safe to log. NEVER log: private keys, passwords, OTP
secrets, raw CNICs, nonces or unrevealed candidate selections.
"""
from database import voting_db


def log(source: str, event: str, message: str, tx_hash: str = "",
        status: str = ""):
    """Persist a log entry. source is 'Website' or 'Blockchain'.

    Never raises - logging must not crash callers even if the DB is down.
    """
    try:
        voting_db.log_security(source, event, message, tx_hash, status)
    except Exception:
        pass


def get_entries(limit: int = 200) -> list:
    try:
        return voting_db.get_security_log(limit)
    except Exception:
        return []

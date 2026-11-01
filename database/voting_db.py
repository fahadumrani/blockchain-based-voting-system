"""Voting system database (data/voting.db) — schema and queries.

Stores voter accounts (CNIC stored as a SHA-256 hash, never raw),
elections, candidates, votes and the blockchain ledger blocks.
"""
import hashlib
import os
import secrets
import sqlite3

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS voters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cnic_hash TEXT UNIQUE NOT NULL,   -- SHA-256 of CNIC; raw CNIC NOT stored
    constituency TEXT NOT NULL,
    provincial_constituency TEXT DEFAULT '',  -- subai halqa (PB-...)
    password TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS elections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    ballot_type TEXT NOT NULL CHECK (ballot_type IN ('NA', 'PA')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'closed')),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    mode TEXT DEFAULT 'local',           -- V2: 'local' or 'sepolia'
    onchain_id INTEGER,                  -- V2: assigned by Sepolia contract
    contract_address TEXT,              -- V2: deployed Sepolia contract
    results_published INTEGER DEFAULT 0,-- V2: 1=results shown on website
    create_tx_hash TEXT DEFAULT ''     -- V2: Sepolia createElection tx hash
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    election_id INTEGER NOT NULL REFERENCES elections(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    party TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    constituency TEXT NOT NULL,
    photo_path TEXT DEFAULT '',
    symbol_path TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS votes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    election_id INTEGER NOT NULL REFERENCES elections(id) ON DELETE CASCADE,
    candidate_id INTEGER NOT NULL REFERENCES candidates(id),
    voter_id INTEGER NOT NULL REFERENCES voters(id),
    receipt TEXT UNIQUE NOT NULL,
    block_index INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (election_id, voter_id)   -- one vote per voter per election
);
CREATE TABLE IF NOT EXISTS login_attempts (
    cnic_hash TEXT PRIMARY KEY,
    fails INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ledger (
    block_index INTEGER PRIMARY KEY,
    election_id INTEGER NOT NULL,
    candidate_id INTEGER NOT NULL,
    receipt TEXT UNIQUE NOT NULL,
    timestamp REAL NOT NULL,
    previous_hash TEXT NOT NULL,
    block_hash TEXT NOT NULL
);
-- ===== V2 additions (created via migration, safe to re-run) =====
CREATE TABLE IF NOT EXISTS security_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
    source TEXT NOT NULL,            -- 'Website' or 'Blockchain'
    event TEXT NOT NULL,             -- event / operation type
    message TEXT NOT NULL,
    tx_hash TEXT DEFAULT '',
    status TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS wallets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voter_id INTEGER NOT NULL UNIQUE REFERENCES voters(id),
    address TEXT NOT NULL UNIQUE,    -- public address only, never a key
    status TEXT NOT NULL DEFAULT 'unfunded',  -- pending/funded/funding_failed
    funding_tx_hash TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pending_reveals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    election_id INTEGER NOT NULL REFERENCES elections(id) ON DELETE CASCADE,
    voter_id INTEGER NOT NULL REFERENCES voters(id),
    ballot_type TEXT NOT NULL CHECK (ballot_type IN ('NA', 'PA')),
    candidate_id INTEGER NOT NULL,
    -- nonce and candidate selection are stored ENCRYPTED (handle points at
    -- the wallet_service ciphertext blob) - never plaintext at rest.
    encrypted_secret TEXT NOT NULL,
    commitment TEXT NOT NULL,
    commit_tx_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'committed',  -- committed/revealed/failed
    reveal_tx_hash TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (election_id, voter_id, ballot_type)
);
"""


def _migrate_add_missing_columns(conn: sqlite3.Connection) -> None:
    """Add any V2 columns to existing tables if they are missing.

    Safe to call repeatedly; each ALTER TABLE only runs if the column
    does not already exist.  This repairs databases that were created
    before V2 (before elections.mode / elections.contract_address etc.)
    were added to the SCHEMA definition.
    """
    election_cols = [r[1] for r in conn.execute("PRAGMA table_info(elections)")]
    for col, defn in [
        ("mode",               "TEXT DEFAULT 'local'"),
        ("onchain_id",         "INTEGER"),
        ("contract_address",   "TEXT"),
        ("results_published", "INTEGER DEFAULT 0"),
        ("create_tx_hash",     "TEXT DEFAULT ''"),
    ]:
        if col not in election_cols:
            conn.execute(f"ALTER TABLE elections ADD COLUMN {col} {defn}")
    cand_cols = [r[1] for r in conn.execute("PRAGMA table_info(candidates)")]
    if cand_cols and "photo_path" not in cand_cols:
        conn.execute(
            "ALTER TABLE candidates ADD COLUMN photo_path TEXT DEFAULT ''")
    if cand_cols and "symbol_path" not in cand_cols:
        conn.execute(
            "ALTER TABLE candidates ADD COLUMN symbol_path TEXT DEFAULT ''")


def get_connection() -> sqlite3.Connection:
    os.makedirs(config.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(config.VOTING_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create tables if missing. Safe to run repeatedly."""
    with get_connection() as conn:
        conn.executescript(SCHEMA)
    migrate()


def _column_names(conn, table: str) -> set:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate() -> None:
    """Non-destructive V2 migration: add columns only if absent."""
    with get_connection() as conn:
        cols = _column_names(conn, "elections")
        additions = {
            "mode": "TEXT NOT NULL DEFAULT 'local'",
            "onchain_id": "INTEGER",
            "contract_address": "TEXT",
            "results_published": "INTEGER DEFAULT 0",
            "create_tx_hash": "TEXT DEFAULT ''",
        }
        for col, definition in additions.items():
            if col not in cols:
                conn.execute(
                    f"ALTER TABLE elections ADD COLUMN {col} {definition}")
        voter_cols = _column_names(conn, "voters")
        if "provincial_constituency" not in voter_cols:
            conn.execute("ALTER TABLE voters ADD COLUMN"
                         " provincial_constituency TEXT DEFAULT ''")
        missing = [c for c in ("cnic_hash", "password")
                   if c not in _column_names(conn, "voters")]
        # safety: do not auto-drop; voters table already has these columns.
        _ = missing


# ---------------- Voters ----------------

# ---------------- Login lockout (website face login) ----------------
MAX_LOGIN_FAILS = 5        # failed face matches before a lockout
LOGIN_LOCK_MINUTES = 10    # lockout duration


def login_lock_seconds(cnic_hash: str) -> int:
    """Seconds left on this CNIC's lockout (0 = not locked)."""
    from datetime import datetime
    with get_connection() as conn:
        row = conn.execute(
            "SELECT locked_until FROM login_attempts WHERE cnic_hash=?",
            (cnic_hash,)).fetchone()
    if not row or not row["locked_until"]:
        return 0
    try:
        until = datetime.fromisoformat(row["locked_until"])
    except ValueError:
        return 0
    secs = int((until - datetime.utcnow()).total_seconds())
    return secs if secs > 0 else 0


def record_login_failure(cnic_hash: str) -> bool:
    """Count one failed face match. Returns True when this failure
    trips the lockout (MAX_LOGIN_FAILS reached)."""
    from datetime import datetime, timedelta
    now = datetime.utcnow()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT fails, locked_until FROM login_attempts"
            " WHERE cnic_hash=?", (cnic_hash,)).fetchone()
        fails = (row["fails"] if row else 0) + 1
        locked_until = ""
        if row and row["locked_until"]:
            try:
                if datetime.fromisoformat(row["locked_until"]) <= now:
                    fails = 1  # old lock expired - a fresh window
            except ValueError:
                pass
        tripped = fails >= MAX_LOGIN_FAILS
        if tripped:
            locked_until = (
                now + timedelta(minutes=LOGIN_LOCK_MINUTES)).isoformat()
        conn.execute(
            "INSERT INTO login_attempts (cnic_hash, fails, locked_until)"
            " VALUES (?,?,?) ON CONFLICT(cnic_hash) DO UPDATE SET"
            " fails=excluded.fails, locked_until=excluded.locked_until",
            (cnic_hash, fails, locked_until))
        conn.commit()
    return tripped


def clear_login_failures(cnic_hash: str) -> None:
    """A successful login wipes the failure counter."""
    with get_connection() as conn:
        conn.execute("DELETE FROM login_attempts WHERE cnic_hash=?",
                     (cnic_hash,))
        conn.commit()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt), 100_000).hex()
    return f"{salt}${digest}"


def verify_password(stored: str, password: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    calc = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               bytes.fromhex(salt), 100_000).hex()
    return secrets.compare_digest(calc, digest)


def create_voter(cnic_hash: str, constituency: str, password: str,
                 provincial_constituency: str = "") -> tuple:
    """Returns (ok, message)."""
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO voters (cnic_hash, constituency, password,"
                " provincial_constituency) VALUES (?,?,?,?)",
                (cnic_hash, constituency, hash_password(password),
                 (provincial_constituency or "").strip()),
            )
        return True, "Voter registered successfully."
    except sqlite3.IntegrityError:
        return False, "This voter is already registered."


def get_voter_by_cnic_hash(cnic_hash: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM voters WHERE cnic_hash = ?", (cnic_hash,)
        ).fetchone()


def get_voter(voter_id: int):
    """One voter row by id (wallet provisioning / registration)."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM voters WHERE id = ?", (voter_id,)
        ).fetchone()


def get_all_voters() -> list:
    """List all registered voters (Admin app / wallet provisioning)."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, constituency, created_at FROM voters ORDER BY id"
        ).fetchall()


# ---------------- Elections ----------------

def create_election(title: str, ballot_type: str, mode: str = "local",
                    onchain_id: int = None,
                    contract_address: str = None,
                    create_tx_hash: str = "") -> tuple:
    """Store an election. For Sepolia elections the CALLER (election
    service) must have created the election on-chain FIRST and passes the
    ASSIGNED on-chain id plus the create tx hash; this function only
    records it. Returns (ok, message)."""
    if ballot_type not in config.BALLOT_TYPES:
        return False, "Ballot type must be NA or PA."
    # Canonicalize first: the Admin UI offers "Sepolia"/"Local" (any case),
    # stored values are always the lowercase canonical forms.
    mode = config.normalize_mode(mode)
    if mode not in config.ELECTION_MODES:
        return False, "Mode must be 'local' or 'sepolia'."
    if not title.strip():
        return False, "Election title is required."
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO elections (title, ballot_type, mode, onchain_id,"
            " contract_address, create_tx_hash) VALUES (?,?,?,?,?,?)",
            (title.strip(), ballot_type, mode, onchain_id,
             contract_address, create_tx_hash or ""),
        )
    return True, "Election created."


def get_elections(mode: str = None) -> list:
    with get_connection() as conn:
        if mode:
            # Canonical filter so 'Sepolia'/'LOCAL' still match stored forms.
            mode = config.normalize_mode(mode)
            if mode:
                return conn.execute(
                    "SELECT * FROM elections WHERE mode = ? ORDER BY id DESC",
                    (mode,)).fetchall()
            return []  # filter requested but not a valid mode
        return conn.execute(
            "SELECT * FROM elections ORDER BY id DESC").fetchall()


def get_election(election_id: int):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM elections WHERE id = ?", (election_id,)
        ).fetchone()


def set_results_published(election_id: int, published: bool = True) -> tuple:
    """Mark an election's results as officially published (or not).

    Results appear on the voter website only for a CLOSED election
    whose results the admin has published - the official announcement
    step, mirroring how an election commission declares results.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM elections WHERE id=?",
            (election_id,)).fetchone()
        if row is None:
            return False, "Election not found."
        conn.execute(
            "UPDATE elections SET results_published=? WHERE id=?",
            (1 if published else 0, election_id))
        conn.commit()
    return True, ("Results published." if published
                  else "Results unpublished.")


def set_election_status(election_id: int, status: str) -> tuple:
    if status not in ("pending", "active", "closed"):
        return False, "Invalid status."
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE elections SET status=? WHERE id=?", (status, election_id))
    return (True, f"Election status set to {status}.") if cur.rowcount \
        else (False, "Election not found.")


# ---------------- Candidates ----------------

def add_candidate(election_id: int, name: str, party: str, symbol: str,
                  constituency: str, photo_path: str = "",
                  symbol_path: str = "") -> tuple:
    if not name.strip() or not party.strip():
        return False, "Candidate name and party are required."
    election = get_election(election_id)
    if not election:
        return False, "Election not found."
    if election["status"] != "pending":
        return False, "Candidates can only be managed before voting starts."
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO candidates (election_id, name, party, symbol,"
            " constituency, photo_path, symbol_path)"
            " VALUES (?,?,?,?,?,?,?)",
            (election_id, name.strip(), party.strip(), symbol.strip(),
             constituency.strip(), (photo_path or "").strip(),
             (symbol_path or "").strip()),
        )
    return True, "Candidate added."


def set_candidate_symbol(candidate_id: int, symbol_path: str) -> tuple:
    """Record a candidate's party-symbol image file name (kept in
    CANDIDATE_PHOTOS_DIR alongside candidate photos).

    The symbol image is shown on the voter website's ballot in place
    of the text symbol - the nishan a voter recognises."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE candidates SET symbol_path=? WHERE id=?",
            ((symbol_path or "").strip(), candidate_id))
    return (True, "Candidate symbol saved.") if cur.rowcount \
        else (False, "Candidate not found.")


def set_candidate_photo(candidate_id: int, photo_path: str) -> tuple:
    """Record a candidate's photo file name (in CANDIDATE_PHOTOS_DIR).

    The photo is shown on the voter website's ballot next to the
    candidate's name, party and symbol."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE candidates SET photo_path=? WHERE id=?",
            ((photo_path or "").strip(), candidate_id))
    return (True, "Candidate photo saved.") if cur.rowcount \
        else (False, "Candidate not found.")


def update_candidate(candidate_id: int, name: str, party: str, symbol: str,
                     constituency: str) -> tuple:
    if not name.strip() or not party.strip():
        return False, "Candidate name and party are required."
    with get_connection() as conn:
        election = conn.execute(
            "SELECT e.status FROM candidates c JOIN elections e"
            " ON e.id = c.election_id WHERE c.id = ?", (candidate_id,)
        ).fetchone()
        if not election:
            return False, "Candidate not found."
        if election["status"] != "pending":
            return False, "Candidates can only be edited before voting starts."
        conn.execute(
            "UPDATE candidates SET name=?, party=?, symbol=?, constituency=?"
            " WHERE id=?",
            (name.strip(), party.strip(), symbol.strip(), constituency.strip(),
             candidate_id),
        )
    return True, "Candidate updated."


def delete_candidate(candidate_id: int) -> tuple:
    with get_connection() as conn:
        election = conn.execute(
            "SELECT e.status FROM candidates c JOIN elections e"
            " ON e.id = c.election_id WHERE c.id = ?", (candidate_id,)
        ).fetchone()
        if not election:
            return False, "Candidate not found."
        if election["status"] != "pending":
            return False, "Candidates can only be removed before voting starts."
        cur = conn.execute("DELETE FROM candidates WHERE id=?", (candidate_id,))
        return (True, "Candidate removed.") if cur.rowcount else \
            (False, "Candidate not found.")


def get_candidates(election_id: int, constituency: str = None) -> list:
    """List candidates for an election, optionally by constituency."""
    with get_connection() as conn:
        if constituency:
            return conn.execute(
                "SELECT * FROM candidates WHERE election_id=? AND"
                " constituency=? ORDER BY id",
                (election_id, constituency),
            ).fetchall()
        return conn.execute(
            "SELECT * FROM candidates WHERE election_id=? ORDER BY id",
            (election_id,),
        ).fetchall()


# ---------------- Votes + Ledger ----------------

def record_vote(election_id: int, candidate_id: int, voter_id: int,
                receipt: str, block: dict) -> tuple:
    """Atomically insert the vote and its ledger block.

    The UNIQUE (election_id, voter_id) constraint is the final guard
    against duplicate votes. Returns (ok, message).
    """
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO votes (election_id, candidate_id, voter_id,"
                " receipt, block_index) VALUES (?,?,?,?,?)",
                (election_id, candidate_id, voter_id, receipt, block["index"]),
            )
            conn.execute(
                "INSERT INTO ledger (block_index, election_id, candidate_id,"
                " receipt, timestamp, previous_hash, block_hash)"
                " VALUES (?,?,?,?,?,?,?)",
                (block["index"], election_id, candidate_id, receipt,
                 block["timestamp"], block["previous_hash"],
                 block["block_hash"]),
            )
        return True, "Vote recorded on the ledger."
    except sqlite3.IntegrityError as exc:
        msg = str(exc)
        if "voter_id" in msg:
            return False, "Duplicate vote: you already voted in this ballot."
        return False, f"Could not record vote: {msg}"


def get_ledger_blocks() -> list:
    """Return ledger rows as blockchain.validate_chain-compatible dicts."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM ledger ORDER BY block_index").fetchall()
    return [{
        "index": row["block_index"],
        "data": {"election_id": row["election_id"],
                 "candidate_id": row["candidate_id"],
                 "receipt": row["receipt"]},
        "timestamp": row["timestamp"],
        "previous_hash": row["previous_hash"],
        "block_hash": row["block_hash"],
    } for row in rows]


def next_block_index() -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(block_index), 0) AS m FROM ledger").fetchone()
    return row["m"] + 1


def last_block_hash() -> str:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT block_hash FROM ledger ORDER BY block_index DESC LIMIT 1"
        ).fetchone()
    return row["block_hash"] if row else None


# ---------------- Security Log (V2) ----------------
def log_security(source: str, event: str, message: str, tx_hash: str = "",
                 status: str = "") -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO security_log (source, event, message, tx_hash,"
            " status) VALUES (?,?,?,?,?)",
            (source, event, message, tx_hash or "", status or ""))


def get_security_log(limit: int = 200) -> list:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM security_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()


# ---------------- Wallets (V2, custodial) ----------------
def upsert_wallet(voter_id: int, address: str, status: str = "unfunded",
                  funding_tx_hash: str = "") -> tuple:
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO wallets (voter_id, address, status,"
                " funding_tx_hash) VALUES (?,?,?,?)",
                (voter_id, address, status, funding_tx_hash or ""))
        return True, "Wallet associated."
    except sqlite3.IntegrityError:
        with get_connection() as conn:
            conn.execute(
                "UPDATE wallets SET address=?, status=?, funding_tx_hash=?"
                " WHERE voter_id=?",
                (address, status, funding_tx_hash or "", voter_id))
            conn.commit()
        return True, "Wallet updated."


def get_wallet(voter_id: int):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM wallets WHERE voter_id=?", (voter_id,)
        ).fetchone()


def set_wallet_status(voter_id: int, status: str, funding_tx_hash: str = ""):
    with get_connection() as conn:
        conn.execute(
            "UPDATE wallets SET status=?, funding_tx_hash=COALESCE(?, "
            "funding_tx_hash) WHERE voter_id=?",
            (status, funding_tx_hash or None, voter_id))


def delete_wallet(voter_id: int) -> None:
    """Remove a voter wallet record (for retry / cleanup)."""
    with get_connection() as conn:
        conn.execute("DELETE FROM wallets WHERE voter_id=?", (voter_id,))
        conn.commit()


def add_candidate_txhash(candidate_id: int, tx_hash: str) -> None:
    """Store the on-chain addCandidate transaction hash on the candidate row."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE candidates SET add_tx_hash=? WHERE id=?",
            (tx_hash or "", candidate_id))


# ---------------- Pending Reveals (V2) ----------------
def add_pending_reveal(election_id: int, voter_id: int, ballot_type: str,
                       candidate_id: int, encrypted_secret: str,
                       commitment: str, commit_tx_hash: str) -> tuple:
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO pending_reveals (election_id, voter_id,"
                " ballot_type, candidate_id, encrypted_secret, commitment,"
                " commit_tx_hash) VALUES (?,?,?,?,?,?,?)",
                (election_id, voter_id, ballot_type, candidate_id,
                 encrypted_secret, commitment, commit_tx_hash))
        return True, "Pending reveal stored."
    except sqlite3.IntegrityError:
        return False, "A pending reveal already exists for this ballot."


def get_pending_reveals(election_id: int = None,
                        status: str = None) -> list:
    with get_connection() as conn:
        if election_id and status:
            return conn.execute(
                "SELECT * FROM pending_reveals WHERE election_id=? AND"
                " status=? ORDER BY id", (election_id, status)).fetchall()
        if election_id:
            return conn.execute(
                "SELECT * FROM pending_reveals WHERE election_id=?"
                " ORDER BY id", (election_id,)).fetchall()
        return conn.execute(
            "SELECT * FROM pending_reveals ORDER BY id").fetchall()


def update_pending_reveal(row_id: int, status: str,
                          reveal_tx_hash: str = ""):
    with get_connection() as conn:
        conn.execute(
            "UPDATE pending_reveals SET status=?, reveal_tx_hash=? WHERE id=?",
            (status, reveal_tx_hash or "", row_id))


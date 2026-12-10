"""Voting system database (data/voting.db) — schema and queries.

Stores voter accounts (CNIC stored as a keyed HMAC hash, never raw,
and never a password - login is CNIC + face only), elections,
candidates, custodial wallets, encrypted pending reveals and the
append-only Security & Log.
"""
import os
import sqlite3

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS voters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cnic_hash TEXT UNIQUE NOT NULL,   -- keyed HMAC of CNIC; raw CNIC NOT stored
    nadra_id INTEGER,                 -- NADRA citizens.id (internal FK link,
                                      -- audit-4 fix 6; NOT sensitive data)
    constituency TEXT NOT NULL,
    provincial_constituency TEXT DEFAULT '',  -- subai halqa (PB-...)
    retired INTEGER DEFAULT 0,        -- audit-5 fix 5: NADRA record
                                      -- removed -> retired, never deleted
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS elections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    ballot_type TEXT NOT NULL CHECK (ballot_type IN ('NA', 'PA')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'reveal', 'closed')),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    mode TEXT DEFAULT 'sepolia',         -- V2: elections are Sepolia-only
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
    symbol_path TEXT DEFAULT '',
    add_tx_hash TEXT DEFAULT ''      -- Sepolia addCandidate tx hash
);
CREATE TABLE IF NOT EXISTS login_attempts (
    cnic_hash TEXT PRIMARY KEY,
    fails INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT DEFAULT '',
    first_fail_at TEXT DEFAULT ''   -- start of the current failure window
);
-- ===== V2 additions (created via migration, safe to re-run) =====
CREATE TABLE IF NOT EXISTS security_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
    source TEXT NOT NULL,            -- 'Website'/'Blockchain'/'Admin'/'NADRA'
    event TEXT NOT NULL,             -- event / operation type
    message TEXT NOT NULL,
    tx_hash TEXT DEFAULT '',
    status TEXT DEFAULT '',
    cnic_hash TEXT DEFAULT ''        -- keyed CNIC hash for login events (H4)
);
CREATE TABLE IF NOT EXISTS wallets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voter_id INTEGER NOT NULL UNIQUE REFERENCES voters(id),
    address TEXT NOT NULL UNIQUE,    -- public address only, never a key
    status TEXT NOT NULL DEFAULT 'unfunded',  -- unfunded/funded/registered/
                                              -- funding_failed/registration_failed
    funding_tx_hash TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pending_reveals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    election_id INTEGER NOT NULL REFERENCES elections(id) ON DELETE CASCADE,
    voter_id INTEGER NOT NULL REFERENCES voters(id),
    ballot_type TEXT NOT NULL CHECK (ballot_type IN ('NA', 'PA')),
    -- The chosen candidate id exists ONLY inside the encrypted blob
    -- (audit fix C2): there is deliberately NO plaintext candidate_id
    -- column, so this table alone cannot link a voter to a candidate.
    encrypted_secret TEXT NOT NULL,
    commitment TEXT NOT NULL,
    commit_tx_hash TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'committed',  -- sending/committed/
                            -- sent_unconfirmed/revealed/reveal_failed/failed
    reveal_tx_hash TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (election_id, voter_id, ballot_type)
);
"""


def _add_column_if_missing(conn, table: str, col: str, defn: str) -> None:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    if cols and col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {defn}")


def _migrate_add_missing_columns(conn: sqlite3.Connection) -> None:
    """Add any missing columns to existing tables (idempotent).

    This is the ONE column-migration used by both init_db() and
    migrate() (audit fix L5 - the logic used to live in two places).
    Repairs databases created before V2 columns existed."""
    for col, defn in [
        ("mode",               "TEXT DEFAULT 'sepolia'"),
        ("onchain_id",         "INTEGER"),
        ("contract_address",   "TEXT"),
        ("results_published", "INTEGER DEFAULT 0"),
        ("create_tx_hash",     "TEXT DEFAULT ''"),
    ]:
        _add_column_if_missing(conn, "elections", col, defn)
    _add_column_if_missing(conn, "candidates", "photo_path",
                           "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "candidates", "symbol_path",
                           "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "candidates", "add_tx_hash",
                           "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "voters", "provincial_constituency",
                           "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "voters", "nadra_id", "INTEGER")
    _add_column_if_missing(conn, "voters", "retired",
                           "INTEGER DEFAULT 0")
    _add_column_if_missing(conn, "security_log", "cnic_hash",
                           "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "login_attempts", "first_fail_at",
                           "TEXT DEFAULT ''")


def _table_sql(conn, table: str) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row[0] if row else ""


def _rebuild_table(conn, table: str, create_body: str, columns: list) -> None:
    """Rebuild a table with a new definition, copying shared columns.

    Used when a column must be DROPPED or a CHECK constraint changed -
    SQLite cannot do either in place. Foreign keys are disabled by the
    caller for the duration."""
    cols = ", ".join(columns)
    conn.execute(f"CREATE TABLE {table}_new ({create_body})")
    conn.execute(f"INSERT INTO {table}_new ({cols}) SELECT {cols}"
                 f" FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")


def get_connection() -> sqlite3.Connection:
    os.makedirs(config.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(config.VOTING_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create tables if missing. Safe to run repeatedly."""
    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    migrate()


def _column_names(conn, table: str) -> set:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


_ELECTIONS_BODY = """
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    ballot_type TEXT NOT NULL CHECK (ballot_type IN ('NA', 'PA')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'reveal', 'closed')),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    mode TEXT DEFAULT 'sepolia',
    onchain_id INTEGER,
    contract_address TEXT,
    results_published INTEGER DEFAULT 0,
    create_tx_hash TEXT DEFAULT ''
"""

_VOTERS_BODY = """
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cnic_hash TEXT UNIQUE NOT NULL,
    nadra_id INTEGER,
    constituency TEXT NOT NULL,
    provincial_constituency TEXT DEFAULT '',
    retired INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
"""

_PENDING_BODY = """
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    election_id INTEGER NOT NULL REFERENCES elections(id) ON DELETE CASCADE,
    voter_id INTEGER NOT NULL REFERENCES voters(id),
    ballot_type TEXT NOT NULL CHECK (ballot_type IN ('NA', 'PA')),
    encrypted_secret TEXT NOT NULL,
    commitment TEXT NOT NULL,
    commit_tx_hash TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'committed',
    reveal_tx_hash TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (election_id, voter_id, ballot_type)
"""


def migrate() -> None:
    """Bring any existing voting.db up to the current schema.

    Idempotent and non-destructive: adds missing columns, rebuilds
    the three tables whose definitions changed in the 2026-11-02
    audit fix pass (voters: password column dropped; elections:
    'reveal' status allowed; pending_reveals: plaintext candidate_id
    dropped - C2), and installs the append-only triggers on
    security_log (H5)."""
    with get_connection() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        _migrate_add_missing_columns(conn)
        if "password" in _column_names(conn, "voters"):
            _rebuild_table(conn, "voters", _VOTERS_BODY,
                           ["id", "cnic_hash", "nadra_id",
                            "constituency",
                            "provincial_constituency", "retired",
                            "created_at"])
        if "'reveal'" not in _table_sql(conn, "elections"):
            _rebuild_table(conn, "elections", _ELECTIONS_BODY,
                           ["id", "title", "ballot_type", "status",
                            "created_at", "mode", "onchain_id",
                            "contract_address", "results_published",
                            "create_tx_hash"])
        if "candidate_id" in _column_names(conn, "pending_reveals"):
            _rebuild_table(conn, "pending_reveals", _PENDING_BODY,
                           ["id", "election_id", "voter_id", "ballot_type",
                            "encrypted_secret", "commitment",
                            "commit_tx_hash", "status", "reveal_tx_hash",
                            "created_at"])
        conn.executescript("""
            CREATE TRIGGER IF NOT EXISTS security_log_no_update
            BEFORE UPDATE ON security_log
            BEGIN SELECT RAISE(ABORT, 'security_log is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS security_log_no_delete
            BEFORE DELETE ON security_log
            BEGIN SELECT RAISE(ABORT, 'security_log is append-only'); END;
        """)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.commit()


# ---------------- Voters ----------------

# ---------------- Login lockout (website face login) ----------------
MAX_LOGIN_FAILS = 5        # failed face matches before a lockout
LOGIN_LOCK_MINUTES = 10    # lockout duration


def _lockout_key(cnic_hash: str, scope: str = "") -> str:
    """Lockout accounting key. With a scope (the client IP), failures
    count per (CNIC, IP) pair - audit-5 fix 3/4: a stranger failing
    face matches from their own address can no longer lock the real
    voter out of the website. Without a scope the key is the bare
    CNIC hash (the original behaviour, kept for other callers)."""
    return f"{cnic_hash}|{scope}" if scope else cnic_hash


def _parse_lock_dt(value):
    """Parse a stored lockout timestamp; naive values written by
    older code are read as UTC."""
    from datetime import datetime, timezone
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def login_lock_seconds(cnic_hash: str, scope: str = "") -> int:
    """Seconds left on this (CNIC, scope) lockout (0 = not locked)."""
    from datetime import datetime, timezone
    with get_connection() as conn:
        row = conn.execute(
            "SELECT locked_until FROM login_attempts WHERE cnic_hash=?",
            (_lockout_key(cnic_hash, scope),)).fetchone()
    if not row or not row["locked_until"]:
        return 0
    until = _parse_lock_dt(row["locked_until"])
    if until is None:
        return 0
    secs = int((until - datetime.now(timezone.utc)).total_seconds())
    return secs if secs > 0 else 0


def record_login_failure(cnic_hash: str, scope: str = "") -> bool:
    """Count one failed face match. Returns True when this failure
    trips the lockout (MAX_LOGIN_FAILS reached).

    Failures only accumulate inside a LOGIN_LOCK_MINUTES window
    (audit fix M3): a failure older than the window no longer counts
    toward the lock - the window restarts at the next failure.

    Audit-5 hygiene: the read-modify-write runs under BEGIN
    IMMEDIATE so two simultaneous failures cannot lose a count, and
    timestamps are timezone-aware (datetime.utcnow() is deprecated).
    """
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    window = timedelta(minutes=LOGIN_LOCK_MINUTES)
    key = _lockout_key(cnic_hash, scope)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT fails, locked_until, first_fail_at FROM login_attempts"
            " WHERE cnic_hash=?", (key,)).fetchone()
        fails = (row["fails"] if row else 0) + 1
        first_fail_at = row["first_fail_at"] if row else ""
        locked_until = row["locked_until"] if row else ""
        lock_active = False
        if locked_until:
            parsed_lock = _parse_lock_dt(locked_until)
            lock_active = bool(parsed_lock and parsed_lock > now)
        if not lock_active:
            window_expired = True
            if first_fail_at:
                parsed_first = _parse_lock_dt(first_fail_at)
                if parsed_first is not None:
                    window_expired = (now - parsed_first > window)
            if window_expired:
                fails = 1
                first_fail_at = now.isoformat()
                locked_until = ""
        tripped = fails >= MAX_LOGIN_FAILS
        if tripped:
            locked_until = (now + window).isoformat()
        conn.execute(
            "INSERT INTO login_attempts (cnic_hash, fails, locked_until,"
            " first_fail_at) VALUES (?,?,?,?)"
            " ON CONFLICT(cnic_hash) DO UPDATE SET"
            " fails=excluded.fails, locked_until=excluded.locked_until,"
            " first_fail_at=excluded.first_fail_at",
            (key, fails, locked_until, first_fail_at))
        conn.commit()
    finally:
        conn.close()
    return tripped


def clear_login_failures(cnic_hash: str, scope: str = "") -> None:
    """A successful login wipes the failure counter."""
    with get_connection() as conn:
        conn.execute("DELETE FROM login_attempts WHERE cnic_hash=?",
                     (_lockout_key(cnic_hash, scope),))
        conn.commit()


def create_voter(cnic_hash: str, constituency: str,
                 provincial_constituency: str = "",
                 nadra_id: int = None) -> tuple:
    """Create a voter account from a NADRA sync. There is no password
    anywhere in the system - website login is CNIC + face only.
    `nadra_id` links the row to its NADRA citizens record (audit-4
    fix 6) so a later sync can find the row even after the CNIC
    hash key changes. Returns (ok, message)."""
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO voters (cnic_hash, nadra_id,"
                " constituency, provincial_constituency)"
                " VALUES (?,?,?,?)",
                (cnic_hash, nadra_id, constituency,
                 (provincial_constituency or "").strip()),
            )
        return True, "Voter account created from the NADRA record."
    except sqlite3.IntegrityError:
        return False, "This voter is already registered."


def get_voter_by_cnic_hash(cnic_hash: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM voters WHERE cnic_hash = ?", (cnic_hash,)
        ).fetchone()


def get_voter_by_nadra_id(nadra_id: int):
    """One voter row by its NADRA citizens.id link (audit-4 fix 6),
    or None. This is the stable identity the NADRA sync uses: the
    CNIC hash changes when the install's hash key changes, the
    link does not."""
    if nadra_id is None:
        return None
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM voters WHERE nadra_id = ?", (nadra_id,)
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
            "SELECT id, constituency, created_at FROM voters"
            " WHERE COALESCE(retired, 0) = 0 ORDER BY id"
        ).fetchall()


# ---------------- Elections ----------------

def create_election(title: str, ballot_type: str, mode: str = "sepolia",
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
    if mode != "sepolia":
        return False, ("Elections are Sepolia-only: the local mode was "
                       "removed. Legacy local rows remain readable as "
                       "history but cannot be created.")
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
    if status not in ("pending", "active", "reveal", "closed"):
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
    # Audit-3 fix 5: the symbol TEXT and the constituency are part
    # of the ballot itself - a candidate with an empty constituency
    # can never match a voter at reveal, so both are mandatory.
    if not (symbol or "").strip():
        return False, "Candidate symbol (text) is required."
    if not (constituency or "").strip():
        return False, "Candidate constituency is required."
    election = get_election(election_id)
    if not election:
        return False, "Election not found."
    if election["status"] != "pending":
        return False, "Candidates can only be managed before voting starts."
    # Audit-5 fix 17: the constituency must match the ballot type
    # (NA-... for a National ballot, a provincial prefix for a
    # Provincial ballot) and is stored normalised ('na-254' ->
    # 'NA-254'), using the one shared implementation in config.
    norm_const = config.normalize_candidate_constituency(
        constituency, election["ballot_type"])
    if norm_const is None:
        return False, ("Candidate constituency must be NA-<number> "
                       "for a National Assembly ballot or PB-/PP-/"
                       "PS-/PK-<number> for a Provincial Assembly "
                       "ballot.")
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO candidates (election_id, name, party, symbol,"
            " constituency, photo_path, symbol_path)"
            " VALUES (?,?,?,?,?,?,?)",
            (election_id, name.strip(), party.strip(), symbol.strip(),
             norm_const, (photo_path or "").strip(),
             (symbol_path or "").strip()),
        )
    return True, "Candidate added."


def _candidate_election_status(conn, candidate_id: int):
    row = conn.execute(
        "SELECT e.status FROM candidates c JOIN elections e"
        " ON e.id = c.election_id WHERE c.id = ?", (candidate_id,)
    ).fetchone()
    return row["status"] if row else None


def set_candidate_symbol(candidate_id: int, symbol_path: str) -> tuple:
    """Record a candidate's party-symbol image file name (kept in
    CANDIDATE_PHOTOS_DIR alongside candidate photos).

    The symbol image is shown on the voter website's ballot in place
    of the text symbol - the nishan a voter recognises. Same
    pending-only guard as add/update/delete (audit fix pass)."""
    with get_connection() as conn:
        status = _candidate_election_status(conn, candidate_id)
        if status is None:
            return False, "Candidate not found."
        if status != "pending":
            return False, ("Candidate symbols can only be changed "
                           "before voting starts.")
        conn.execute(
            "UPDATE candidates SET symbol_path=? WHERE id=?",
            ((symbol_path or "").strip(), candidate_id))
    return True, "Candidate symbol saved."


def set_candidate_photo(candidate_id: int, photo_path: str) -> tuple:
    """Record a candidate's photo file name (in CANDIDATE_PHOTOS_DIR).

    The photo is shown on the voter website's ballot next to the
    candidate's name, party and symbol. Same pending-only guard as
    add/update/delete (audit fix pass)."""
    with get_connection() as conn:
        status = _candidate_election_status(conn, candidate_id)
        if status is None:
            return False, "Candidate not found."
        if status != "pending":
            return False, ("Candidate photos can only be changed "
                           "before voting starts.")
        conn.execute(
            "UPDATE candidates SET photo_path=? WHERE id=?",
            ((photo_path or "").strip(), candidate_id))
    return True, "Candidate photo saved."


def update_candidate(candidate_id: int, name: str, party: str, symbol: str,
                     constituency: str) -> tuple:
    if not name.strip() or not party.strip():
        return False, "Candidate name and party are required."
    if not (symbol or "").strip():
        return False, "Candidate symbol (text) is required."
    if not (constituency or "").strip():
        return False, "Candidate constituency is required."
    with get_connection() as conn:
        election = conn.execute(
            "SELECT e.status, e.ballot_type FROM candidates c JOIN"
            " elections e ON e.id = c.election_id WHERE c.id = ?",
            (candidate_id,)
        ).fetchone()
        if not election:
            return False, "Candidate not found."
        if election["status"] != "pending":
            return False, "Candidates can only be edited before voting starts."
        norm_const = config.normalize_candidate_constituency(
            constituency, election["ballot_type"])
        if norm_const is None:
            return False, ("Candidate constituency must be NA-<number>"
                           " for a National Assembly ballot or PB-/PP-/"
                           "PS-/PK-<number> for a Provincial Assembly"
                           " ballot.")
        conn.execute(
            "UPDATE candidates SET name=?, party=?, symbol=?, constituency=?"
            " WHERE id=?",
            (name.strip(), party.strip(), symbol.strip(), norm_const,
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


# (The local-mode votes/ledger tables and their helpers were
# removed with the local engine in the 2026-11-02 audit fix
# pass; Sepolia votes live on-chain and their encrypted
# reveal rows are managed below.)

# ---------------- Security Log (V2) ----------------
def log_security(source: str, event: str, message: str, tx_hash: str = "",
                 status: str = "", cnic_hash: str = "") -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO security_log (source, event, message, tx_hash,"
            " status, cnic_hash) VALUES (?,?,?,?,?,?)",
            (source, event, message, tx_hash or "", status or "",
             cnic_hash or ""))


def get_security_log(limit: int = 200, source: str = None) -> list:
    """Latest security-log entries, newest first. The optional source
    filter runs in SQL (audit-5 hygiene) instead of filtering a full
    page in the Admin UI."""
    with get_connection() as conn:
        if source:
            return conn.execute(
                "SELECT * FROM security_log WHERE source=?"
                " ORDER BY id DESC LIMIT ?", (source, limit)
            ).fetchall()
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
    """Store the on-chain addCandidate transaction hash on the candidate row.

    Safe on any initialized database (L4): the column is added first
    if an older database does not have it yet."""
    with get_connection() as conn:
        _add_column_if_missing(conn, "candidates", "add_tx_hash",
                               "TEXT DEFAULT ''")
        conn.execute(
            "UPDATE candidates SET add_tx_hash=? WHERE id=?",
            (tx_hash or "", candidate_id))


# ---------------- Pending Reveals (V2) ----------------
def add_pending_reveal(election_id: int, voter_id: int, ballot_type: str,
                       encrypted_secret: str, commitment: str,
                       commit_tx_hash: str = "",
                       status: str = "committed") -> tuple:
    """Store one encrypted reveal row. The candidate id is inside
    encrypted_secret ONLY (C2) - it is never a plaintext column."""
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO pending_reveals (election_id, voter_id,"
                " ballot_type, encrypted_secret, commitment,"
                " commit_tx_hash, status) VALUES (?,?,?,?,?,?,?)",
                (election_id, voter_id, ballot_type,
                 encrypted_secret, commitment, commit_tx_hash or "",
                 status))
        return True, "Pending reveal stored."
    except sqlite3.IntegrityError:
        return False, "A pending reveal already exists for this ballot."


def get_pending_reveal_row(election_id: int, voter_id: int,
                           ballot_type: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM pending_reveals WHERE election_id=?"
            " AND voter_id=? AND ballot_type=?",
            (election_id, voter_id, ballot_type)).fetchone()


def update_pending_secret(row_id: int, encrypted_secret: str,
                          commitment: str) -> None:
    """Refresh a 'failed' pending-reveal row for a retry (M6): new
    encrypted blob + commitment, back to status 'sending'."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE pending_reveals SET encrypted_secret=?,"
            " commitment=?, commit_tx_hash='', status='sending'"
            " WHERE id=?", (encrypted_secret, commitment, row_id))
        conn.commit()


def update_pending_commit(row_id: int, commit_tx_hash: str,
                          status: str) -> None:
    """Record the commit transaction outcome on a 'sending' row (M6)."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE pending_reveals SET commit_tx_hash=?, status=?"
            " WHERE id=?", (commit_tx_hash or "", status, row_id))
        conn.commit()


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


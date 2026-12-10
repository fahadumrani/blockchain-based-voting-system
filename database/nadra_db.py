"""NADRA citizen database (data/nadra.db) — schema and queries.

Only this module and the NADRA desktop app write to nadra.db. The voter
website backend performs controlled READ-ONLY checks via get_citizen().
"""
import hashlib
import os
import shutil
import sqlite3

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS citizens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cnic TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    date_of_birth TEXT NOT NULL,      -- stored as YYYY-MM-DD
    mobile_number TEXT NOT NULL,
    constituency TEXT NOT NULL,       -- national constituency, e.g. NA-101
    provincial_constituency TEXT DEFAULT '',  -- provincial constituency, e.g. PB-13
    photo_path TEXT DEFAULT '',       -- photo file name (data/nadra_photos/)
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def get_connection() -> sqlite3.Connection:
    os.makedirs(config.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(config.NADRA_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create tables if missing. Safe to run repeatedly."""
    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    ensure_photo_column()
    ensure_provincial_column()
    ensure_officer_table()
    ensure_officer_recovery_table()


_photo_column_ready = False


def ensure_photo_column() -> None:
    """Add citizens.photo_path to databases created before NADRA photos.

    Idempotent (PRAGMA check first), so an existing nadra.db gains the
    column with no data loss. Also called from get_citizen() so the
    website's lookup path works on a not-yet-migrated database too.
    """
    global _photo_column_ready
    if _photo_column_ready:
        return
    with get_connection() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(citizens)")]
        if cols and "photo_path" not in cols:
            conn.execute(
                "ALTER TABLE citizens ADD COLUMN photo_path"
                " TEXT DEFAULT ''")
            conn.commit()
    _photo_column_ready = True

_provincial_column_ready = False


def ensure_provincial_column() -> None:
    """Add citizens.provincial_constituency to older databases.

    The provincial constituency: a citizen has TWO constituencies - a
    national one (constituency, NA-...) and a provincial one
    (PB-... in Balochistan). Idempotent, same pattern as
    ensure_photo_column().
    """
    global _provincial_column_ready
    if _provincial_column_ready:
        return
    with get_connection() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(citizens)")]
        if cols and "provincial_constituency" not in cols:
            conn.execute(
                "ALTER TABLE citizens ADD COLUMN provincial_constituency"
                " TEXT DEFAULT ''")
            conn.commit()
    _provincial_column_ready = True


def photos_dir() -> str:
    """Directory holding citizen photos (created on demand)."""
    os.makedirs(config.NADRA_PHOTOS_DIR, exist_ok=True)
    return config.NADRA_PHOTOS_DIR


def photo_abspath(photo_path: str):
    """Absolute path for a stored photo file name, or None.

    Only the base name is used (L9): a stored value can never escape
    the photos directory."""
    if not photo_path:
        return None
    return os.path.join(config.NADRA_PHOTOS_DIR,
                        os.path.basename(photo_path))


def set_citizen_photo(citizen_id: int, photo_path: str) -> None:
    ensure_photo_column()
    with get_connection() as conn:
        conn.execute("UPDATE citizens SET photo_path=? WHERE id=?",
                     (photo_path, citizen_id))


def attach_photo(citizen_id: int, source_path: str) -> tuple:
    """Copy an image into data/nadra_photos/ onto the citizen's record.

    The stored file is named after the citizen's CNIC (keeping the
    source extension), so each citizen has exactly one current photo
    file. Returns (ok, message).
    """
    ensure_photo_column()
    with get_connection() as conn:
        citizen = conn.execute("SELECT * FROM citizens WHERE id=?",
                               (citizen_id,)).fetchone()
    if citizen is None:
        return False, "Record not found."
    if not os.path.isfile(source_path):
        return False, "Photo file not found."
    ext = os.path.splitext(source_path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
        ext = ".jpg"
    filename = citizen["cnic"] + ext
    dest = os.path.join(photos_dir(), filename)
    try:
        if os.path.abspath(source_path) != os.path.abspath(dest):
            shutil.copyfile(source_path, dest)
    except OSError as exc:
        return False, f"Photo copy failed: {exc}"
    old = citizen["photo_path"] if "photo_path" in citizen.keys() else ""
    if old and old != filename:
        try:
            os.remove(os.path.join(config.NADRA_PHOTOS_DIR, old))
        except OSError:
            pass
    set_citizen_photo(citizen_id, filename)
    return True, "Photo attached to the NADRA record."



OFFICER_SCHEMA = """
CREATE TABLE IF NOT EXISTS nadra_officer (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL DEFAULT '',
    photo_path TEXT NOT NULL DEFAULT ''
);
"""


def ensure_officer_table() -> None:
    """Create the single-row officer table if it is missing.

    Idempotent (CREATE TABLE IF NOT EXISTS), so an existing nadra.db
    gains the table with no data loss. The row holds the authorized
    NADRA officer's (the app owner's) record for face login.
    """
    with get_connection() as conn:
        conn.executescript(OFFICER_SCHEMA)


def get_officer():
    """Return the officer record as a dict, or None if not set up."""
    ensure_officer_table()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM nadra_officer WHERE id = 1").fetchone()
    return dict(row) if row is not None else None


def set_officer(name: str, photo_path: str) -> None:
    """Insert or replace the single officer row (id = 1)."""
    ensure_officer_table()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO nadra_officer (id, name, photo_path)"
            " VALUES (1, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET name = excluded.name,"
            " photo_path = excluded.photo_path",
            (name, photo_path))


def officer_photo_abspath():
    """Absolute path of the officer's photo, or None.

    None when no officer record exists, no photo is set on it, or the
    photo file itself is missing from data/nadra_photos/.
    """
    officer = get_officer()
    if not officer or not officer.get("photo_path"):
        return None
    path = photo_abspath(officer["photo_path"])
    if path is None or not os.path.isfile(path):
        return None
    return path


def attach_officer_photo(source_path: str) -> tuple:
    """Copy an image into data/nadra_photos/ as the officer's photo.

    The stored file always uses the fixed base name "officer" (keeping
    the source extension), so the officer has exactly one current
    photo file. Upserts the nadra_officer row (id = 1), preserving any
    name already recorded. Returns (ok, message).
    """
    ensure_officer_table()
    if not os.path.isfile(source_path):
        return False, "Photo file not found."
    ext = os.path.splitext(source_path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
        ext = ".jpg"
    filename = "officer" + ext
    dest = os.path.join(photos_dir(), filename)
    try:
        if os.path.abspath(source_path) != os.path.abspath(dest):
            shutil.copyfile(source_path, dest)
    except OSError as exc:
        return False, f"Photo copy failed: {exc}"
    officer = get_officer()
    old = officer["photo_path"] if officer else ""
    if old and old != filename:
        try:
            os.remove(os.path.join(config.NADRA_PHOTOS_DIR, old))
        except OSError:
            pass
    name = officer["name"] if officer and officer["name"] else "Officer"
    set_officer(name, filename)
    return True, "Officer photo recorded."


def officer_cnic():
    """The officer's CNIC, or None when it cannot be determined.

    The officer is a NADRA citizen: the CNIC is resolved from the
    citizens register as the UNIQUE citizen whose full name matches
    the officer record's name. None when there is no officer record,
    or when the name match is missing or ambiguous - recovery then
    refuses rather than guessing (audit-3 fix 8).
    """
    officer = get_officer()
    if not officer or not (officer.get("name") or "").strip():
        return None
    name = officer["name"].strip()
    matches = [c for c in get_all_citizens()
               if (c["full_name"] or "").strip() == name]
    if len(matches) != 1:
        return None
    return matches[0]["cnic"]


# ---------------- Officer recovery code (audit-4 fix 3) ----------------
# The officer photograph recovery used to rest on the officer's
# CNIC alone - but a CNIC is semi-public (it is printed in this
# very register), so anyone with machine access who knew it could
# replace the officer's photograph with their own. The recovery
# CODE is a secret the officer chooses at enrollment: it is stored
# ONLY as a salted PBKDF2 hash in nadra.db (never plaintext), and
# it is NOT a login credential - login stays face-only; the code
# is used for photograph recovery and nothing else.

RECOVERY_CODE_MIN_LEN = 8
_RECOVERY_PBKDF2_ROUNDS = 200_000

OFFICER_RECOVERY_SCHEMA = """
CREATE TABLE IF NOT EXISTS officer_recovery (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    code_salt TEXT NOT NULL DEFAULT '',
    code_hash TEXT NOT NULL DEFAULT ''
);
"""


def ensure_officer_recovery_table() -> None:
    """Create the single-row officer recovery-code table if missing.

    Idempotent, same pattern as ensure_officer_table()."""
    with get_connection() as conn:
        conn.executescript(OFFICER_RECOVERY_SCHEMA)


def officer_recovery_code_is_set() -> bool:
    """True when the officer has set a recovery code."""
    ensure_officer_recovery_table()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT code_salt, code_hash FROM officer_recovery"
            " WHERE id = 1").fetchone()
    return bool(row and row["code_salt"] and row["code_hash"])


def _recovery_code_digest(code: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", (code or "").encode("utf-8"), salt,
        _RECOVERY_PBKDF2_ROUNDS).hex()


def set_officer_recovery_code(code: str) -> tuple:
    """Set (or change) the officer's recovery code.

    Only a salted PBKDF2 hash is stored; the code itself is never
    written anywhere. Returns (ok, message)."""
    import secrets as _secrets
    code = code or ""
    if len(code) < RECOVERY_CODE_MIN_LEN:
        return False, (f"The recovery code must be at least "
                       f"{RECOVERY_CODE_MIN_LEN} characters long.")
    ensure_officer_recovery_table()
    salt = _secrets.token_bytes(16)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO officer_recovery (id, code_salt, code_hash)"
            " VALUES (1, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET"
            " code_salt = excluded.code_salt,"
            " code_hash = excluded.code_hash",
            (salt.hex(), _recovery_code_digest(code, salt)))
    return True, "Recovery code recorded (stored only as a hash)."


def verify_officer_recovery_code(code: str) -> bool:
    """True when `code` matches the stored recovery-code hash.

    False when no code is set (there is nothing to match against)
    and when the code is wrong; the two cases are deliberately not
    distinguished to callers beyond officer_recovery_code_is_set().
    """
    import hmac as _hmac
    ensure_officer_recovery_table()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT code_salt, code_hash FROM officer_recovery"
            " WHERE id = 1").fetchone()
    if not row or not row["code_salt"] or not row["code_hash"]:
        return False
    try:
        salt = bytes.fromhex(row["code_salt"])
    except ValueError:
        return False
    return _hmac.compare_digest(
        _recovery_code_digest(code or "", salt), row["code_hash"])


def recover_officer_photo(cnic_input: str, source_path: str,
                          recovery_code: str = None) -> tuple:
    """Guarded recovery of a MISSING officer photograph file
    (audit-3 fix 8, strengthened by audit-4 fix 3).

    Reachable ONLY when an officer record exists AND its photograph
    file is missing or unreadable - the one state in which face
    login can never pass and (by the H8 rule) enrollment must stay
    closed. The operator must type the officer's CNIC; it is
    compared, normalized, against the officer's own record. When a
    recovery code has been set (audit-4 fix 3), the correct code is
    ALSO required - the CNIC alone is semi-public and is no longer
    enough. Legacy records with no code set may still recover with
    the CNIC alone (loudly logged), and the caller must then make
    the officer set a code. This function can NEVER create an
    officer identity or a second officer row, and NEVER changes
    the officer's name - it only restores the photograph of the
    EXISTING record. Every attempt, successful or refused, is
    written to the Security & Log. Returns (ok, message).
    """
    try:
        from services import security_log as _sec_log
    except Exception:
        _sec_log = None

    def _log(event, message, status):
        if _sec_log is not None:
            try:
                _sec_log.log("NADRA", event, message, status=status)
            except Exception:
                pass

    officer = get_officer()
    if officer is None:
        return False, ("No officer record exists. Photograph "
                       "recovery is not available - use the "
                       "first-time setup to enroll the officer.")
    if officer_photo_abspath() is not None:
        return False, ("The officer photograph is present and "
                       "readable. Recovery is only available when "
                       "the photograph file is missing.")
    expected = officer_cnic()
    typed = normalize_cnic(cnic_input)
    if expected is None or typed is None \
            or typed != normalize_cnic(expected):
        _log("officer_photo_recovery_failed",
             "Officer photograph recovery REFUSED: the CNIC "
             "entered does not match the officer record.",
             "warn")
        return False, ("The CNIC entered does not match the "
                       "officer record. Recovery refused.")
    if officer_recovery_code_is_set():
        # Audit-4 fix 3: a set recovery code is MANDATORY - CNIC
        # knowledge alone (semi-public) no longer restores the
        # photograph of record.
        if not recovery_code:
            _log("officer_photo_recovery_failed",
                 "Officer photograph recovery REFUSED: a recovery "
                 "code is set for this officer but none was "
                 "entered.", "warn")
            return False, ("A recovery code is set for the "
                           "officer. Please enter it to recover "
                           "the photograph.")
        if not verify_officer_recovery_code(recovery_code):
            _log("officer_photo_recovery_failed",
                 "Officer photograph recovery REFUSED: the "
                 "recovery code entered is incorrect.", "warn")
            return False, ("The recovery code entered is "
                           "incorrect. Recovery refused.")
    ok, msg = attach_officer_photo(source_path)
    if not ok:
        _log("officer_photo_recovery_failed",
             "Officer photograph recovery failed while saving the "
             f"new photograph: {msg}", "error")
        return False, msg
    _how = ("the officer CNIC and recovery code matched"
            if officer_recovery_code_is_set() else
            "the officer CNIC matched (LEGACY recovery: no "
            "recovery code was set yet)")
    _log("officer_photo_recovered",
         "WARNING: the officer photograph was replaced through "
         "the guarded recovery path (the officer record existed, "
         f"its photograph file was missing, and {_how}).", "warn")
    return True, ("Officer photograph recovered. This recovery "
                  "has been recorded in the Security & Log.")


def normalize_cnic(raw) -> str | None:
    """The one canonical CNIC form: 13 digits hyphenated 5-7-1.

    Hyphens or no hyphens (or spaces) in the input make NO difference
    - "3520200000235" and "35202-0000023-5" are the same citizen
    everywhere in this project (the owner's rule, 2026-10-31).
    Returns None when the input is not exactly 13 digits.
    """
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) != 13:
        return None
    return f"{digits[:5]}-{digits[5:12]}-{digits[12]}"


def normalize_mobile(raw) -> str | None:
    """Canonical Pakistani mobile: 03XXXXXXXXX (11 digits).

    Accepts 03.., +92.. and 92.. writings; anything else is None.
    """
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if digits.startswith("92") and len(digits) == 12:
        digits = "0" + digits[2:]
    if len(digits) == 11 and digits.startswith("03"):
        return digits
    return None


def hash_cnic(cnic: str) -> str:
    """Used by the voting system so raw CNICs never sit in voting.db.

    The CANONICAL CNIC is hashed, so the hash is identical whether
    the CNIC was typed with hyphens or without. The hash is
    HMAC-SHA256 keyed by a machine-local secret (audit fix H6): the
    CNIC space is small enough that an UNSALTED hash of a leaked
    database could be brute-forced, a keyed one cannot.
    """
    import hmac as _hmac
    canonical = normalize_cnic(cnic) or str(cnic or "").strip()
    return _hmac.new(config.cnic_hash_key(),
                     canonical.encode("utf-8"),
                     hashlib.sha256).hexdigest()


def _log_voting_side_failure(action: str, detail: str) -> None:
    """Record a voting.db side-effect failure in the Security & Log.
    Best-effort only: the caller still surfaces the warning."""
    try:
        from database import voting_db
        voting_db.log_security(
            "NADRA", "voter_record_sync_failed",
            f"{action}: {detail}", status="error")
    except Exception:
        pass


def _migrate_voter_identity(old_hash: str, new_hash: str = None,
                            retire: bool = False) -> str:
    """Keep voting.db consistent with a NADRA CNIC change / removal
    WITHOUT destroying anything (audit-5 fix 5).

    The old behaviour deleted the voter row, its wallet and its
    pending_reveals - wiping an in-flight vote and stranding funds.
    Now:
      * CNIC change -> the voter row is RE-KEYED to the new CNIC
        hash; wallet, pending reveals and history move with it.
      * Citizen removed -> the voter row is marked retired=1; the
        wallet and pending reveals are preserved for audit/reveal.
    Returns "" on success, or a plain warning string on failure
    (failures are also written to the Security & Log, never
    swallowed)."""
    import sqlite3 as _sqlite3
    try:
        vconn = _sqlite3.connect(config.VOTING_DB_PATH)
        try:
            cols = [r[1] for r in
                    vconn.execute("PRAGMA table_info(voters)")]
            if cols and "retired" not in cols:
                vconn.execute("ALTER TABLE voters ADD COLUMN"
                              " retired INTEGER DEFAULT 0")
            row = vconn.execute(
                "SELECT id FROM voters WHERE cnic_hash=?",
                (old_hash,)).fetchone()
            if row is None:
                vconn.commit()
                return ""
            if retire:
                vconn.execute(
                    "UPDATE voters SET retired=1 WHERE id=?",
                    (row[0],))
            elif new_hash and new_hash != old_hash:
                clash = vconn.execute(
                    "SELECT id FROM voters WHERE cnic_hash=?",
                    (new_hash,)).fetchone()
                if clash is not None:
                    # A row for the new CNIC already exists (created
                    # by an earlier sync): keep it live and retire
                    # the old-keyed duplicate instead of violating
                    # the UNIQUE constraint.
                    vconn.execute(
                        "UPDATE voters SET retired=1 WHERE id=?",
                        (row[0],))
                else:
                    vconn.execute(
                        "UPDATE voters SET cnic_hash=? WHERE id=?",
                        (new_hash, row[0]))
            vconn.commit()
        finally:
            vconn.close()
        return ""
    except Exception as exc:
        detail = (f"voting.db voter record could not be updated "
                  f"({exc.__class__.__name__}: {exc})")
        _log_voting_side_failure("NADRA record change", detail)
        return detail


def _normalize_national_field(value):
    """Storage form of the national-constituency field: 'NA-254'
    for a national halqa, or the upper-cased provincial code for
    the legacy single-halqa pattern (see _validate); None when the
    value is neither (e.g. 'Lahore')."""
    nat = config.normalize_national_constituency(value)
    if nat is not None:
        return nat
    if config.is_provincial_constituency(value):
        return (value or "").strip().upper()
    return None


def _normalize_dob(dob: str) -> str:
    """Zero-padded YYYY-MM-DD storage form of a validated DOB
    (audit-5 fix 45): '2000-1-5' is stored as '2000-01-05'."""
    import datetime as _dt
    year, month, day = (int(p) for p in (dob or "").split("-"))
    return _dt.date(year, month, day).isoformat()


def _validate(cnic: str, full_name: str, dob: str, mobile: str,
              constituency: str, provincial: str = "") -> str | None:
    if normalize_cnic(cnic) is None:
        return ("The CNIC must contain exactly 13 digits (format: "
                "35202-0000005-1). Hyphens are optional.")
    if not full_name.strip():
        return "Full name is required."
    # Audit-5 fix 17: strict halqa formats, one shared implementation
    # (config.normalize_*): 'Lahore' is rejected, 'na-254' is
    # accepted and stored normalised as 'NA-254'. A well-formed
    # PROVINCIAL code is also accepted in this field: the legacy
    # single-halqa pattern (a citizen recorded with only a
    # provincial halqa, e.g. 'PB-24') is supported across the whole
    # system (halqa_for_ballot / ballot_eligibility fallbacks).
    if _normalize_national_field(constituency) is None:
        return ("The national constituency must be in the format "
                "NA-254.")
    try:
        import datetime as _dt
        year, month, day = (int(p) for p in dob.split("-"))
        parsed = _dt.date(year, month, day)  # rejects 31 Feb and
        # other impossible calendar dates, not just out-of-range
        # numbers (audit-5 fix 45)
        if not (1900 <= year <= 2100):
            return "Date of birth must be a valid date (YYYY-MM-DD)."
        if parsed > _dt.date.today():
            return ("Date of birth cannot be in the future.")
    except (ValueError, OverflowError):
        return "Date of birth must be in YYYY-MM-DD format."
    if config.normalize_provincial_constituency(provincial) is None:
        return ("The provincial constituency is invalid. Please "
                "enter a value in the format PB-13, or leave the "
                "field empty.")
    if normalize_mobile(mobile) is None:
        return ("Mobile number must be a valid Pakistani number "
                "(03XX-XXXXXXX).")
    return None


def add_citizen(cnic: str, full_name: str, dob: str, mobile: str,
                constituency: str, provincial_constituency: str = "") -> tuple:
    """Returns (ok, message)."""
    err = _validate(cnic, full_name, dob, mobile, constituency,
                    provincial_constituency)
    if err:
        return False, err
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO citizens (cnic, full_name, date_of_birth,"
                " mobile_number, constituency, provincial_constituency)"
                " VALUES (?,?,?,?,?,?)",
                (normalize_cnic(cnic), full_name.strip(),
                 _normalize_dob(dob),
                 normalize_mobile(mobile),
                 _normalize_national_field(constituency),
                 config.normalize_provincial_constituency(
                     provincial_constituency) or ""),
            )
        return True, "Citizen record added successfully."
    except sqlite3.IntegrityError:
        return False, "A citizen with this CNIC already exists."


def get_citizen(cnic: str):
    """Read-only lookup used for voter verification.

    (ensure_photo_column() may run one idempotent migration first so
    pre-photo databases answer with the photo_path column present.)
    """
    ensure_photo_column()
    ensure_provincial_column()
    canonical = normalize_cnic(cnic)
    if canonical is None:
        return None
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM citizens WHERE cnic = ?", (canonical,)
        ).fetchone()


def get_all_citizens(search: str = "") -> list:
    with get_connection() as conn:
        if search.strip():
            # Escape LIKE wildcards in the search text itself, so a
            # search for '%' or '_' cannot match every row
            # (audit-5 hygiene).
            esc = (search.strip().replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
            like = f"%{esc}%"
            digits = "".join(ch for ch in search if ch.isdigit())
            digit_like = f"%{digits}%" if len(digits) >= 3 else like
            return conn.execute(
                "SELECT * FROM citizens WHERE cnic LIKE ? ESCAPE '\\'"
                " OR REPLACE(cnic, '-', '') LIKE ? ESCAPE '\\'"
                " OR full_name LIKE ? ESCAPE '\\'"
                " OR constituency LIKE ? ESCAPE '\\' ORDER BY id",
                (like, digit_like, like, like)
            ).fetchall()
        return conn.execute(
            "SELECT * FROM citizens ORDER BY id").fetchall()


def update_citizen(citizen_id: int, cnic: str, full_name: str, dob: str,
                   mobile: str, constituency: str,
                   provincial_constituency: str = "") -> tuple:
    err = _validate(cnic, full_name, dob, mobile, constituency,
                    provincial_constituency)
    if err:
        return False, err
    old = None
    try:
        ensure_photo_column()
        with get_connection() as conn:
            old = conn.execute("SELECT * FROM citizens WHERE id=?",
                               (citizen_id,)).fetchone()
    except Exception:
        old = None
    try:
        with get_connection() as conn:
            cur = conn.execute(
                "UPDATE citizens SET cnic=?, full_name=?, date_of_birth=?,"
                " mobile_number=?, constituency=?,"
                " provincial_constituency=? WHERE id=?",
                (normalize_cnic(cnic), full_name.strip(),
                 _normalize_dob(dob),
                 normalize_mobile(mobile),
                 _normalize_national_field(constituency),
                 config.normalize_provincial_constituency(
                     provincial_constituency) or "",
                 citizen_id),
            )
            if cur.rowcount == 0:
                return False, "Record not found."
        # If the CNIC changed, the photo file is named after the
        # CNIC - rename it to the new CNIC - and the voter account is
        # RE-KEYED to the new CNIC hash (audit-5 fix 5): wallet,
        # pending reveals and history are preserved, never deleted.
        if old is not None:
            new_canonical = normalize_cnic(cnic)
            if old["cnic"] != new_canonical:
                warn = _migrate_voter_identity(
                    hash_cnic(old["cnic"]), hash_cnic(new_canonical))
                old_photo = old["photo_path"] or ""
                if old_photo:
                    src = photo_abspath(old_photo)
                    ext = os.path.splitext(old_photo)[1] or ".jpg"
                    new_name = f"{new_canonical}{ext}"
                    dst = os.path.join(config.NADRA_PHOTOS_DIR, new_name)
                    try:
                        if src and os.path.exists(src):
                            os.replace(src, dst)
                        set_citizen_photo(citizen_id, new_name)
                    except OSError:
                        pass
                if warn:
                    return True, ("Citizen record updated. Warning: "
                                  + warn)
        return True, "Citizen record updated."
    except sqlite3.IntegrityError:
        return False, "Another citizen is already registered with this CNIC."


def delete_citizen(citizen_id: int) -> tuple:
    # L6: capture the record first so its photo file and its voter
    # account do not outlive the citizen.
    old = None
    try:
        ensure_photo_column()
        with get_connection() as conn:
            old = conn.execute("SELECT * FROM citizens WHERE id=?",
                               (citizen_id,)).fetchone()
    except Exception:
        old = None
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM citizens WHERE id=?", (citizen_id,))
        deleted = cur.rowcount
    if not deleted:
        return False, "Record not found."
    if old is not None:
        # Audit-5 fix 5: the voter row is marked retired, NOT
        # deleted - its wallet and any pending reveal survive so a
        # committed vote can still be revealed and audited.
        warn = _migrate_voter_identity(hash_cnic(old["cnic"]),
                                       retire=True)
        if old["photo_path"]:
            try:
                path = photo_abspath(old["photo_path"])
                if path and os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass
        if warn:
            return True, ("Citizen record deleted. Warning: " + warn)
    return True, "Citizen record deleted."

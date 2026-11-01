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
        conn.executescript(SCHEMA)
    ensure_photo_column()
    ensure_provincial_column()
    ensure_officer_table()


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
    """Absolute path for a stored photo file name, or None."""
    if not photo_path:
        return None
    return os.path.join(config.NADRA_PHOTOS_DIR, photo_path)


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


def normalize_cnic(raw) -> str | None:
    """The one canonical CNIC form: 13 digits hyphenated 5-7-1.

    Hyphens or no hyphens (or spaces) in the input make NO difference
    - "5440155555555" and "54401-5555555-5" are the same citizen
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
    the CNIC was typed with hyphens or without.
    """
    canonical = normalize_cnic(cnic) or str(cnic or "").strip()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate(cnic: str, full_name: str, dob: str, mobile: str,
              constituency: str, provincial: str = "") -> str | None:
    if normalize_cnic(cnic) is None:
        return ("The CNIC must contain exactly 13 digits (format: "
                "42101-1234567-1). Hyphens are optional.")
    if not full_name.strip():
        return "Full name is required."
    if not constituency.strip():
        return "The national constituency is required."
    try:
        year, month, day = (int(p) for p in dob.split("-"))
        if not (1900 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31):
            return "Date of birth must be a valid date (YYYY-MM-DD)."
    except ValueError:
        return "Date of birth must be in YYYY-MM-DD format."
    prov = (provincial or "").strip().upper()
    if prov and not prov.startswith(("PA-", "PB-", "PS-", "PK-")):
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
                (normalize_cnic(cnic), full_name.strip(), dob.strip(),
                 normalize_mobile(mobile), constituency.strip(),
                 (provincial_constituency or "").strip().upper()),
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
            like = f"%{search.strip()}%"
            digits = "".join(ch for ch in search if ch.isdigit())
            digit_like = f"%{digits}%" if len(digits) >= 3 else like
            return conn.execute(
                "SELECT * FROM citizens WHERE cnic LIKE ?"
                " OR REPLACE(cnic, '-', '') LIKE ? OR full_name LIKE ?"
                " OR constituency LIKE ? ORDER BY id",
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
    try:
        with get_connection() as conn:
            cur = conn.execute(
                "UPDATE citizens SET cnic=?, full_name=?, date_of_birth=?,"
                " mobile_number=?, constituency=?,"
                " provincial_constituency=? WHERE id=?",
                (normalize_cnic(cnic), full_name.strip(), dob.strip(),
                 normalize_mobile(mobile), constituency.strip(),
                 (provincial_constituency or "").strip().upper(),
                 citizen_id),
            )
            if cur.rowcount == 0:
                return False, "Record not found."
        return True, "Citizen record updated."
    except sqlite3.IntegrityError:
        return False, "Another citizen is already registered with this CNIC."


def delete_citizen(citizen_id: int) -> tuple:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM citizens WHERE id=?", (citizen_id,))
        return (True, "Citizen record deleted.") if cur.rowcount else \
            (False, "Record not found.")

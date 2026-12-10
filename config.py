"""Central configuration for the Blockchain-Based Voting System.

All tunable settings live here so future features (blockchain
networking, etc.) can be added without touching application code.
Elections are Sepolia-only: the old local/offline mode was removed
entirely (2026-11-02 audit fix pass); see DEFAULT_MODE below.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")


# --- Optional .env loading (no third-party dependency) ----------------------
# A local .env file (see .env.example) may hold SEPOLIA_RPC_URL,
# VOTING_ADMIN_KEY and VOTING_KEY. Real environment variables always win.
def _load_dotenv() -> None:
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, _, value = line.partition("=")
                name, value = name.strip(), value.strip().strip('"').strip("'")
                if name and name not in os.environ:
                    os.environ[name] = value
    except OSError:
        pass  # never crash the app over a missing/unreadable .env


_load_dotenv()

# --- Databases (kept strictly separate) ---
NADRA_DB_PATH = os.path.join(DATA_DIR, "nadra.db")
VOTING_DB_PATH = os.path.join(DATA_DIR, "voting.db")
# Citizen photos for NADRA records (used by the website's CNIC + face
# login). Only file NAMES are stored in nadra.db (citizens.photo_path);
# the images themselves live in this folder.
NADRA_PHOTOS_DIR = os.path.join(DATA_DIR, "nadra_photos")
CANDIDATE_PHOTOS_DIR = os.path.join(DATA_DIR, "candidate_photos")

# --- Flask voter website ---
FLASK_HOST = os.environ.get("FLASK_HOST", "127.0.0.1")
FLASK_PORT = 5000
FLASK_DEBUG = False
# Hosting hardening (2026-10-31): when the website is hosted behind
# an HTTPS tunnel/proxy, set WEB_SECURE_COOKIES=1 (session cookie
# only travels over HTTPS) and WEB_BEHIND_PROXY=1 (trust the proxy's
# forwarded headers). Both default off for the local demo.
WEB_SECURE_COOKIES = os.environ.get(
    "WEB_SECURE_COOKIES", "").strip().lower() in ("1", "true", "yes")
WEB_BEHIND_PROXY = os.environ.get(
    "WEB_BEHIND_PROXY", "").strip().lower() in ("1", "true", "yes")


def _secret_key() -> str:
    """The Flask session secret - NEVER a hard-coded value.

    Taken from the FLASK_SECRET_KEY environment variable (.env or
    the host's environment). Otherwise a random key is generated
    once and persisted in data/.secret_key, so sessions survive
    restarts on this machine and nobody who merely holds the
    project code can forge a session."""
    env = os.environ.get("FLASK_SECRET_KEY", "").strip()
    if env:
        return env
    path = os.path.join(DATA_DIR, ".secret_key")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            saved = fh.read().strip()
        if saved:
            return saved
    except OSError:
        pass
    import secrets as _secrets
    value = _secrets.token_hex(32)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(value)
    except OSError:
        pass
    return value


SECRET_KEY = _secret_key()

# --- CNIC hash key (H6) ---
# CNIC hashes are HMAC-SHA256 keyed by a secret (see
# nadra_db.hash_cnic) so the small CNIC space cannot be brute-forced
# from a leaked database. The key comes from the CNIC_HASH_KEY
# environment variable, else a generated key persisted in
# data/.hash_key - exactly like the Flask secret above. The file is
# machine-local: never ship it in the project zip or on GitHub.
CNIC_HASH_KEY_PATH = os.path.join(DATA_DIR, ".hash_key")


def cnic_hash_key() -> bytes:
    env = os.environ.get("CNIC_HASH_KEY", "").strip()
    if env:
        return env.encode("utf-8")
    try:
        with open(CNIC_HASH_KEY_PATH, "r", encoding="utf-8") as fh:
            saved = fh.read().strip()
        if saved:
            return saved.encode("utf-8")
    except OSError:
        pass
    import secrets as _secrets
    value = _secrets.token_hex(32)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CNIC_HASH_KEY_PATH, "w", encoding="utf-8") as fh:
            fh.write(value)
    except OSError:
        pass
    return value.encode("utf-8")

# --- Desktop app logins ---
# Both desktop apps (NADRA and Admin) are face-only; there
# are no password credentials anywhere in the system.

# --- Voting rules ---
MIN_VOTER_AGE = 18
BALLOT_TYPES = ("NA", "PA")  # National Assembly / Provincial Assembly

# --- Sepolia Mode (V2) ---
# Elections are Sepolia-only. The old 'local' offline mode (V1 ledger)
# was removed entirely in the 2026-11-02 audit fix pass: no new local
# election can be created anywhere. The DB keeps its mode column so
# legacy 'local' rows stay readable as history only.
DEFAULT_MODE = "sepolia"
SEPOLIA_CHAIN_ID = 11155111
SEPOLIA_EXPLORER = "https://sepolia.etherscan.io/tx"
# Free RPC endpoints; override via the SEPOLIA_RPC_URL environment variable
# (or a local .env file). drpc.org (free tier) and publicnode are free
# options. If the configured endpoint has no free capacity, switch the RPC
# URL - never a paid service, and never fake a successful transaction.
SEPOLIA_RPC_URL = os.environ.get("SEPOLIA_RPC_URL", "").strip() \
    or "https://sepolia.drpc.org"
# Per-voter wallet funding in Sepolia mode: one fixed small amount of test
# ETH that must cover one commit + one reveal transaction, plus margin.
# This is the ONLY place the amount is defined (Admin app + wallet service
# both read it from here).
VOTER_FUNDING_WEI = 10 ** 16  # 0.01 SepoliaETH

# Canonical election modes: new elections are always 'sepolia'. The
# 'local' value remains recognized ONLY so legacy rows created before
# the local engine was removed still canonicalize when read. The
# stored value is ALWAYS the lowercase canonical form, so the two
# modes can never split by case (e.g. 'Sepolia' vs 'sepolia').
ELECTION_MODES = ("local", "sepolia")


def normalize_mode(mode) -> str:
    """Canonicalize an election mode from any UI casing.

    'Sepolia', ' sepolia ', 'SEPOLIA' -> 'sepolia'; 'Local' -> 'local'
    (legacy rows only - creation is Sepolia-only).
    Returns '' for values that are not a valid mode, so callers can reject
    them instead of silently coercing. Every mode read/write path uses
    this, so the two modes can never diverge by case again.
    """
    m = (mode or "").strip().lower()
    return m if m in ELECTION_MODES else ""


# --- Constituency (halqa) rules --------------------------------------
# ONE implementation used everywhere (audit-5 fix 16/17): the NADRA
# record validation, wallet ballot eligibility and the website's
# halqa-for-ballot lookup must never disagree about what a valid
# halqa looks like or which prefixes are provincial.
#   National   : NA-<number>            (e.g. NA-254)
#   Provincial : PB-/PP-/PS-/PK-/PA-<number>
# PB = Balochistan, PP = Punjab, PS = Sindh (legacy), PK = Khyber
# Pakhtunkhwa (legacy), PA = generic provincial assembly. Legacy
# PS-/PK- records stay eligible everywhere, consistently.
import re as _re

_NATIONAL_RE = _re.compile(r"^NA-\d+$")
_PROVINCIAL_RE = _re.compile(r"^(PB|PP|PS|PK|PA)-\d+$")
PROVINCIAL_PREFIXES = ("PB-", "PP-", "PS-", "PK-", "PA-")


def normalize_national_constituency(value):
    """'na-254' / ' NA-254 ' -> 'NA-254'; anything else -> None."""
    v = (value or "").strip().upper()
    return v if _NATIONAL_RE.match(v) else None


def normalize_provincial_constituency(value):
    """'pb-13' -> 'PB-13'; '' stays '' (no provincial halqa);
    anything else -> None."""
    v = (value or "").strip().upper()
    if not v:
        return ""
    return v if _PROVINCIAL_RE.match(v) else None


def is_provincial_constituency(value) -> bool:
    v = (value or "").strip().upper()
    return bool(_PROVINCIAL_RE.match(v))


def normalize_candidate_constituency(value, ballot_type):
    """Normalise a candidate's constituency for its ballot type:
    NA ballot -> NA-<num>; PA ballot -> a provincial prefix.
    Returns the normalised value, or None when invalid."""
    if (ballot_type or "").strip().upper() == "NA":
        return normalize_national_constituency(value)
    return normalize_provincial_constituency(value) or None

"""Central configuration for the Blockchain Voting Prototype.

All tunable settings live here so future features (SMS OTP, blockchain
networking, etc.) can be added without touching application code.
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

# --- Desktop app logins ---
# Both desktop apps (NADRA and Admin) are face-only; there
# are no password credentials anywhere in the system.

# --- Voting rules ---
MIN_VOTER_AGE = 18
BALLOT_TYPES = ("NA", "PA")  # National Assembly / Provincial Assembly

# --- Blockchain demo settings (local demo ledger) ---
LEDGER_DIFFICULTY = 2  # number of leading zeros required in proof-of-work hash

# --- Sepolia Mode (V2) ---
# The application runs in exactly one of two modes (selected in the Admin
# app): 'local' (V1 offline ledger, always works) or 'sepolia' (real Smart
# Contract on Ethereum Sepolia). Modes are never mixed.
DEFAULT_MODE = "local"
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

# Canonical election modes. The Admin UI offers "Local"/"Sepolia" but the
# stored value is ALWAYS the lowercase canonical form, so the two modes
# can never split by case (e.g. 'Sepolia' vs 'sepolia').
ELECTION_MODES = ("local", "sepolia")


def normalize_mode(mode) -> str:
    """Canonicalize an election mode from any UI casing.

    'Sepolia', ' sepolia ', 'SEPOLIA' -> 'sepolia'; 'Local' -> 'local'.
    Returns '' for values that are not a valid mode, so callers can reject
    them instead of silently coercing. Every mode read/write path uses
    this, so the two modes can never diverge by case again.
    """
    m = (mode or "").strip().lower()
    return m if m in ELECTION_MODES else ""

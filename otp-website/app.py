"""Phone Number Verification - standalone OTP demo website.

Part of Fahad's Blockchain-based Voting System project.

Flow (and nothing else):
    1. User enters a phone number.
    2. A 6-digit code is sent to THAT number by SMS.
    3. User enters the code -> number verified.

SMS is sent through textbee.dev (an Android phone running the textbee
app acts as the SMS gateway). Put TEXTBEE_API_KEY and TEXTBEE_DEVICE_ID
in a .env file next to this file (see .env.example).

If those two values are NOT configured, the site runs in DEMO MODE:
the whole flow still works end to end, but instead of a physical SMS
the code is shown on screen in a clearly labeled demo box. In the real
(final) project this same flow will use the number registered in the
NADRA record; this demo version deliberately has no NADRA check.

Rules: 6-digit code, 5-minute expiry, max 3 attempts, one active code
per number (a new request replaces the old code).
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.request

from flask import Flask, render_template_string, request, session

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "otp.db")

CODE_TTL_SECONDS = 5 * 60  # code expires in 5 minutes
MAX_ATTEMPTS = 3           # after 3 wrong tries the code is dead

DEFAULT_TEXTBEE_API_BASE = "https://api.textbee.dev"


def load_env_file():
    """Load KEY=VALUE pairs from a .env file next to this file.

    Values already present in the real environment win.
    """
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(),
                                  value.strip().strip('"').strip("'"))


load_env_file()

app = Flask(__name__)
# Dev-only fallback secret key; set OTP_SITE_SECRET in the environment
# for anything beyond a local demo.
app.secret_key = os.environ.get("OTP_SITE_SECRET", "dev-only-change-me")


# ---------------------------------------------------------------- SMS

def textbee_config():
    """Return (api_key, device_id) from the environment / .env file."""
    return (os.environ.get("TEXTBEE_API_KEY", "").strip(),
            os.environ.get("TEXTBEE_DEVICE_ID", "").strip())


def textbee_api_base():
    return os.environ.get("TEXTBEE_API_BASE",
                          DEFAULT_TEXTBEE_API_BASE).rstrip("/")


def send_sms_textbee(phone, code):
    """Send the code by SMS via textbee. Returns (ok, error_text)."""
    api_key, device_id = textbee_config()
    url = (f"{textbee_api_base()}/api/v1/gateway/devices/"
           f"{device_id}/send-sms")
    payload = {
        "recipients": [phone],
        "message": (f"Your verification code is {code}. "
                    f"It expires in 5 minutes."),
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "x-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return 200 <= resp.status < 300, ""
    except urllib.error.HTTPError as exc:
        return False, f"the SMS gateway returned HTTP {exc.code}"
    except Exception as exc:  # network down, phone offline, bad URL...
        return False, str(exc)


# ------------------------------------------------------------- storage

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS otps (
               phone      TEXT PRIMARY KEY,
               code_hash  TEXT NOT NULL,
               created_at REAL NOT NULL,
               expires_at REAL NOT NULL,
               attempts   INTEGER NOT NULL DEFAULT 0
           )"""
    )
    return conn


def hash_code(phone, code):
    return hashlib.sha256(f"{phone}:{code}".encode("utf-8")).hexdigest()


def store_code(phone, code):
    now = time.time()
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO otps"
            " (phone, code_hash, created_at, expires_at, attempts)"
            " VALUES (?,?,?,?,0)",
            (phone, hash_code(phone, code), now, now + CODE_TTL_SECONDS),
        )


def delete_code(phone):
    with get_db() as conn:
        conn.execute("DELETE FROM otps WHERE phone=?", (phone,))


def get_code_row(phone):
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM otps WHERE phone=?", (phone,)).fetchone()


# -------------------------------------------------------------- helpers

def normalize_number(raw):
    """Normalize a Pakistani mobile to +92XXXXXXXXXX, or None.

    Accepts 03XXXXXXXXX, 923XXXXXXXXX and +923XXXXXXXXX (spaces and
    dashes are ignored). Anything else is rejected.
    """
    if not raw:
        return None
    digits = re.sub(r"[\s\-()]", "", raw.strip())
    if digits.startswith("+"):
        digits = digits[1:]
    if not digits.isdigit():
        return None
    if digits.startswith("92") and len(digits) == 12:
        national = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        national = digits[1:]
    else:
        return None
    if len(national) == 10 and national.startswith("3"):
        return "+92" + national
    return None


def issue_code(phone):
    """Create a fresh code for the number and send it.

    Returns (demo_code, error):
      - demo mode (textbee not configured): demo_code is the code to
        display on screen, error is None.
      - real mode, SMS sent: (None, None).
      - real mode, SMS failed: (None, error text); the stored code is
        removed and the code is NEVER shown to the user.
    """
    code = f"{secrets.randbelow(1000000):06d}"
    store_code(phone, code)
    api_key, device_id = textbee_config()
    if not api_key or not device_id:
        return code, None  # DEMO MODE
    ok, err = send_sms_textbee(phone, code)
    if not ok:
        delete_code(phone)
        return None, err
    return None, None


# --------------------------------------------------------------- pages

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Phone Number Verification</title>
<style>
  body { font-family: system-ui, Arial, sans-serif; background:#f2f4f7;
         margin:0; padding:24px; }
  .card { max-width:420px; margin:40px auto; background:#fff;
          border-radius:12px; padding:28px;
          box-shadow:0 2px 12px rgba(0,0,0,.08); }
  h1 { font-size:20px; margin:0 0 6px; }
  p.sub { color:#555; margin:0 0 18px; font-size:14px; }
  label { display:block; font-size:14px; margin:14px 0 6px; }
  input { width:100%; box-sizing:border-box; padding:11px;
          font-size:16px; border:1px solid #c9ced6; border-radius:8px; }
  button { width:100%; margin-top:18px; padding:12px; font-size:16px;
           border:0; border-radius:8px; background:#1565d8; color:#fff;
           cursor:pointer; }
  button.secondary { background:#e8ecf1; color:#222; }
  .error { background:#fdecec; color:#8f1d1d; border:1px solid #f3c2c2;
           padding:10px 12px; border-radius:8px; font-size:14px;
           margin-bottom:14px; }
  .info { background:#eaf3fe; color:#144a86; border:1px solid #c3dbfa;
          padding:10px 12px; border-radius:8px; font-size:14px;
          margin-bottom:14px; }
  .demo { background:#fff6db; color:#6b5410; border:1px dashed #d9b83c;
          padding:12px; border-radius:8px; font-size:14px;
          margin:16px 0; text-align:center; }
  .demo strong { font-size:22px; letter-spacing:3px; }
  .ok { text-align:center; }
  .ok .tick { font-size:52px; color:#1d9d54; }
  .num { font-size:18px; font-weight:600; }
  a { color:#1565d8; }
</style>
</head>
<body>
<div class="card">
{% if step == 1 %}
  <h1>Phone Number Verification</h1>
  <p class="sub">Enter your mobile number. We will SMS a 6-digit code
     to that number.</p>
  {% if error %}<div class="error">{{ error }}</div>{% endif %}
  {% if info %}<div class="info">{{ info }}</div>{% endif %}
  <form method="post" action="/send">
    <label for="phone">Mobile number</label>
    <input id="phone" name="phone" type="tel" inputmode="tel"
           placeholder="0300 1234567" required autofocus>
    <button type="submit">Send Code</button>
  </form>
{% elif step == 2 %}
  <h1>Enter the Code</h1>
  <p class="sub">We sent a 6-digit code to <span class="num">{{ phone
     }}</span>. It expires in 5 minutes.</p>
  {% if error %}<div class="error">{{ error }}</div>{% endif %}
  {% if info %}<div class="info">{{ info }}</div>{% endif %}
  {% if demo_code %}
  <div class="demo">DEMO MODE: textbee set nahi hai &mdash; asal setup
     me ye code sirf SMS par jayega.<br>
     Your code: <strong id="demo-code">{{ demo_code }}</strong></div>
  {% endif %}
  <form method="post" action="/verify">
    <input type="hidden" name="phone" value="{{ phone }}">
    <label for="code">6-digit code</label>
    <input id="code" name="code" type="text" inputmode="numeric"
           autocomplete="one-time-code" maxlength="6"
           placeholder="------" required autofocus>
    <button type="submit">Verify</button>
  </form>
  <form method="post" action="/resend">
    <input type="hidden" name="phone" value="{{ phone }}">
    <button type="submit" class="secondary">Resend Code</button>
  </form>
{% else %}
  <div class="ok">
    <div class="tick">&#10003;</div>
    <h1>Number verified &#10003;</h1>
    <p class="sub">The mobile number<br>
       <span class="num">{{ phone }}</span><br>
       has been verified successfully.</p>
    <p><a href="/">Verify another number</a></p>
  </div>
{% endif %}
</div>
</body>
</html>
"""


def render(step, **ctx):
    return render_template_string(PAGE, step=step, **ctx)


# --------------------------------------------------------------- routes

@app.route("/", methods=["GET"])
def index():
    return render(1)


@app.route("/send", methods=["POST"])
def send():
    phone = normalize_number(request.form.get("phone", ""))
    if phone is None:
        return render(1, error="Please enter a valid Pakistani mobile "
                               "number (e.g. 03001234567).")
    demo_code, err = issue_code(phone)
    if err is not None:
        return render(1, error="SMS could not be sent "
                               f"({err}). Please try again.")
    session["phone"] = phone
    info = ("Demo mode: no SMS was sent, use the code shown below."
            if demo_code else
            f"A 6-digit code has been sent by SMS to {phone}.")
    return render(2, phone=phone, demo_code=demo_code, info=info)


@app.route("/resend", methods=["POST"])
def resend():
    phone = normalize_number(request.form.get("phone", "")) or \
        session.get("phone")
    if phone is None:
        return render(1, error="Please enter your mobile number first.")
    demo_code, err = issue_code(phone)
    if err is not None:
        return render(1, error="SMS could not be sent "
                               f"({err}). Please try again.")
    session["phone"] = phone
    info = ("A new code has been created. The old code no longer works."
            if not demo_code else
            "A new code has been created (demo mode, shown below). "
            "The old code no longer works.")
    return render(2, phone=phone, demo_code=demo_code, info=info)


@app.route("/verify", methods=["POST"])
def verify():
    phone = normalize_number(request.form.get("phone", "")) or \
        session.get("phone")
    code = request.form.get("code", "").strip()
    if phone is None:
        return render(1, error="Please enter your mobile number first.")
    row = get_code_row(phone)
    if row is None:
        return render(1, error="No active code for this number. "
                               "Please request a new code.")
    if time.time() > row["expires_at"]:
        delete_code(phone)
        session.pop("phone", None)
        return render(1, error="Your code has expired. "
                               "Please request a new code.")
    if not re.fullmatch(r"\d{6}", code):
        return render(2, phone=phone,
                      error="Please enter the 6-digit code.")
    if hmac.compare_digest(row["code_hash"], hash_code(phone, code)):
        delete_code(phone)
        session.pop("phone", None)
        return render(3, phone=phone)
    attempts = row["attempts"] + 1
    if attempts >= MAX_ATTEMPTS:
        delete_code(phone)
        session.pop("phone", None)
        return render(1, error="Wrong code. Too many wrong attempts, "
                               "so the code has been cancelled. "
                               "Please request a new code.")
    with get_db() as conn:
        conn.execute("UPDATE otps SET attempts=? WHERE phone=?",
                     (attempts, phone))
    remaining = MAX_ATTEMPTS - attempts
    word = "attempt" if remaining == 1 else "attempts"
    return render(2, phone=phone,
                  error=f"Wrong code. {remaining} {word} remaining.")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5001"))
    app.run(host="127.0.0.1", port=port)

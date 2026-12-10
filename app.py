"""Voter Website - Flask backend (voter-facing pages ONLY).

Voters never connect to the databases directly; every database access
goes through the service layer. NADRA access is read-only.
"""
# --- Automatic library installation -------------------------------------
# If a required library is missing, it is installed with pip and the
# application restarts itself once, so this file can be run directly
# on a fresh computer. Python itself must be installed beforehand.
def _ensure_libraries(required):
    import importlib.util
    import os
    import subprocess
    import sys

    missing = [pkg for module, pkg in required
               if importlib.util.find_spec(module) is None]
    if not missing:
        return
    if os.environ.get("_VOTING_LIBS_OK") == "1":
        print("The following required libraries are still missing: "
              + ", ".join(missing))
        print("Please install them manually:")
        print("    python -m pip install " + " ".join(missing))
        raise SystemExit(1)
    print("Installing the required libraries: " + ", ".join(missing))
    print("This one-time download may take several minutes...")
    try:
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", *missing])
    except Exception:
        print("The automatic installation failed. Please check the")
        print("internet connection and install manually:")
        print("    python -m pip install " + " ".join(missing))
        raise SystemExit(1)
    os.environ["_VOTING_LIBS_OK"] = "1"
    # Audit-5 fix 22: restart via a subprocess instead of os.execv -
    # on Windows execv misbehaves when the interpreter path contains
    # spaces; a subprocess re-run works everywhere.
    raise SystemExit(subprocess.call([sys.executable] + sys.argv))


# Audit-5 fix 22: the bootstrap runs only when this file is executed
# directly - importing app (tests, tools, WSGI servers) must never
# trigger a pip install.
if __name__ == "__main__":
    _ensure_libraries([
        ("flask", "Flask"),
        ("web3", "web3"),
        ("cv2", "opencv-python"),
        ("PIL", "Pillow"),
        ("deepface", "deepface"),
        ("numpy", "numpy"),
        ("cryptography", "cryptography")
    ])
import io
import os
import secrets
from datetime import timedelta

from flask import (abort, flash, Flask, redirect, render_template,
                   request, send_file, session, url_for)

import config
from database import init_db
from services import results_service, voter_service

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config.update(
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # login photos: max 5 MB
    # Audit-5 hygiene: an authenticated session expires after
    # 30 minutes.
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(config.WEB_SECURE_COOKIES),
)
if config.WEB_BEHIND_PROXY:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1,
                            x_host=1)

# Audit-5 fix 21: initialise the databases at import time too
# (idempotent), so serving via flask run / waitress / gunicorn -
# which never execute the __main__ block - starts with ready DBs.
try:
    init_db.init_all()
except Exception:
    pass


@app.errorhandler(404)
def _error_404(_err):
    return render_template(
        "error.html", code=404,
        message="The page you requested could not be found."), 404


@app.errorhandler(413)
def _error_413(_err):
    return render_template(
        "error.html", code=413,
        message="The submitted data is too large. Photographs are "
                "limited to 5 MB."), 413


@app.errorhandler(500)
def _error_500(_err):
    return render_template(
        "error.html", code=500,
        message="Something went wrong on the server. Please try "
                "again."), 500


@app.after_request
def _security_headers(response):
    """Basic hardening headers on every response (audit fix L8)."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


def _current_voter():
    vid = session.get("voter_id")
    if not vid:
        return None
    from database import voting_db
    return voting_db.get_connection().execute(
        "SELECT * FROM voters WHERE id=?", (vid,)).fetchone()


@app.context_processor
def inject_globals():
    return {"BALLOT_TYPES": config.BALLOT_TYPES,
            "csrf_token": _csrf_token()}


def _csrf_token():
    """Per-session CSRF token, created on first use."""
    tok = session.get("_csrf")
    if not tok:
        tok = secrets.token_hex(16)
        session["_csrf"] = tok
    return tok


def _csrf_valid():
    sent = request.form.get("csrf_token", "")
    return bool(sent) and secrets.compare_digest(
        sent, session.get("_csrf", ""))


@app.route("/")
def index():
    voter = _current_voter()
    return render_template("index.html", voter=voter)


def _client_ip() -> str:
    """The client address for rate limiting / lockout scoping. The
    proxy's forwarded address is trusted only when the site is
    configured to run behind a proxy."""
    if config.WEB_BEHIND_PROXY and request.access_route:
        return request.access_route[0]
    return request.remote_addr or ""


# Per-IP login rate limit (audit-5 fix 3): at most 10 login attempts
# per 10 minutes from one address. In-process on purpose - the
# website runs as a single local process.
_LOGIN_ATTEMPTS: dict = {}
_LOGIN_RATE_MAX = 10
_LOGIN_RATE_WINDOW = 600  # seconds


def _login_rate_limited(ip: str) -> bool:
    import time
    now = time.time()
    hits = [t for t in _LOGIN_ATTEMPTS.get(ip, [])
            if now - t < _LOGIN_RATE_WINDOW]
    _LOGIN_ATTEMPTS[ip] = hits
    return len(hits) >= _LOGIN_RATE_MAX


def _login_attempt_record(ip: str) -> None:
    import time
    _LOGIN_ATTEMPTS.setdefault(ip, []).append(time.time())


def _live_photo_bytes():
    """The voter's LIVE photo as bytes: only the webcam capture (the
    base64 data URL the login page's script puts in the hidden field).
    File uploads are not accepted - login is live-camera only. None
    when no capture came in."""
    data = (request.form.get("live_photo_data") or "").strip()
    if data:
        import base64
        _header, _, payload = data.partition(",")
        if payload and "base64" in _header:
            try:
                raw = base64.b64decode(payload)
            except Exception:
                return None
            # Server-side sanity (audit-5 fix 3): the capture must
            # be a real JPEG (the login page captures image/jpeg)
            # within the 5 MB cap - anything else is not a camera
            # photograph and is treated as no capture.
            if len(raw) > 5 * 1024 * 1024 or \
                    not raw.startswith(b"\xff\xd8"):
                return None
            return raw
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    # Website login is CNIC + face match against the NADRA record
    # photo (voter_service.login_with_face). There is no password.
    if request.method == "POST":
        if not _csrf_valid():
            # Audit-3 fix 4: EVERY login attempt belongs in the
            # Security & Log - including one rejected for a bad CSRF
            # token, which returns before login_with_face can log
            # it. Only the keyed CNIC HASH is recorded, never the
            # raw CNIC. Logging must never break the response.
            try:
                from database import nadra_db
                from services import security_log
                _cnic = (request.form.get("cnic") or "").strip()
                security_log.log(
                    "Website", "login_csrf_rejected",
                    "Login request rejected: invalid or missing "
                    "CSRF token.", status="warn",
                    cnic_hash=nadra_db.hash_cnic(_cnic)
                    if _cnic else "")
            except Exception:
                pass
            flash("Session expired. Please try again.", "error")
            return redirect(url_for("login"))
        client_ip = _client_ip()
        if _login_rate_limited(client_ip):
            try:
                from database import nadra_db
                from services import security_log
                _cnic = (request.form.get("cnic") or "").strip()
                security_log.log(
                    "Website", "login_rate_limited",
                    "Login refused: too many attempts from this "
                    "connection (rate limit).", status="warn",
                    cnic_hash=nadra_db.hash_cnic(_cnic)
                    if _cnic else "")
            except Exception:
                pass
            flash("Too many login attempts from this connection. "
                  "Please wait a few minutes and try again.", "error")
            return redirect(url_for("login"))
        _login_attempt_record(client_ip)
        photo = _live_photo_bytes()
        voter, error = voter_service.login_with_face(
            request.form.get("cnic", ""), photo, client_ip=client_ip)
        if error:
            flash(error, "error")
        else:
            # Rotate the session id at login (L8): drop everything
            # the anonymous session carried, then start the voter's
            # authenticated session fresh.
            session.clear()
            session.permanent = True
            session["voter_id"] = voter["id"]
            session["constituency"] = voter["constituency"]
            return redirect(url_for("ballots"))
    return render_template("login.html")



@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/ballots")
def ballots():
    voter = _current_voter()
    if not voter:
        return redirect(url_for("login"))
    from database import voting_db
    elections = [e for e in voting_db.get_elections()
                 if (config.normalize_mode(e["mode"]) or "") == "sepolia"]
    my_votes = {row["election_id"]: row["commitment"] for row in
                voting_db.get_pending_reveals()
                if row["voter_id"] == voter["id"]
                and row["status"] in ("committed", "revealed")}
    return render_template("ballot.html", voter=voter, elections=elections,
                           my_votes=my_votes, list_my_candidates=None)


@app.route("/ballot/<int:election_id>")
def ballot(election_id):
    voter = _current_voter()
    if not voter:
        return redirect(url_for("login"))
    from database import voting_db
    election = voting_db.get_election(election_id)
    if not election:
        flash("Election not found.", "error")
        return redirect(url_for("ballots"))
    if (config.normalize_mode(election["mode"]) or "") != "sepolia":
        flash("This election is not available.", "error")
        return redirect(url_for("ballots"))
    # Voters only ever see candidates for their OWN halqa - the
    # one matching THIS election's ballot (NA halqa for an NA
    # election, subai halqa for a PA election).
    halqa = voter_service.halqa_for_ballot(
        voter["constituency"], voter_service._provincial_of(voter),
        election["ballot_type"])
    candidates = voting_db.get_candidates(election_id, halqa)
    already = results_service.votes_recorded(election_id, voter["id"])
    # Audit-3 fix 7: the ballot page heading and the no-candidates
    # message must name THIS ballot's own halqa (the PA ballot shows
    # the provincial halqa, not the session's NA constituency).
    # Audit-5 fix 35: the internal sentinel NO-HALQA is never shown
    # to the voter - the template renders a plain "no constituency
    # assigned" message instead.
    return render_template("ballot.html", voter=voter, election=election,
                           candidates=candidates, already_voted=already,
                           ballot_constituency=(
                               None if halqa == "NO-HALQA" else halqa),
                           no_halqa=(halqa == "NO-HALQA"),
                           my_votes=None, list_my_candidates=None)


@app.route("/vote/<int:election_id>", methods=["POST"])
def vote(election_id):
    voter = _current_voter()
    if not voter:
        return redirect(url_for("login"))
    if not _csrf_valid():
        flash("Session expired. Please try again.", "error")
        return redirect(url_for("ballot", election_id=election_id))
    candidate_id = request.form.get("candidate_id", type=int)
    if candidate_id is None:
        flash("Please select a candidate.", "error")
        return redirect(url_for("ballot", election_id=election_id))
    from database import voting_db
    election = voting_db.get_election(election_id)
    if not election:
        flash("Election not found.", "error")
        return redirect(url_for("ballots"))
    if (config.normalize_mode(election["mode"]) or "") != "sepolia":
        flash("This election is not available.", "error")
        return redirect(url_for("ballots"))
    halqa = voter_service.halqa_for_ballot(
        voter["constituency"], voter_service._provincial_of(voter),
        election["ballot_type"])
    ok, msg, extra = voter_service.cast_vote(
        voter["id"], halqa, election_id, candidate_id)
    flash(msg, "success" if ok else "error")
    if ok:
        # Sepolia commitment receipt, keyed by the on-chain commitment.
        return redirect(url_for("receipt", r=extra["commitment"]))
    return redirect(url_for("ballot", election_id=election_id))


@app.route("/receipt")
def receipt():
    voter = _current_voter()
    if not voter:
        return redirect(url_for("login"))
    receipt_code = request.args.get("r", "")
    from database import voting_db
    # Sepolia pending receipt (keyed by the on-chain commitment)?
    for row in voting_db.get_pending_reveals():
        if row["commitment"] == receipt_code and \
                row["voter_id"] == voter["id"]:
            election = voting_db.get_election(row["election_id"])
            pending = row["status"] == "committed"
            # Audit-5 fix 19: the heading must tell the truth about
            # THIS row's status - previously every non-"committed"
            # row (including failed ones) was labelled "Revealed
            # and Counted".
            status_heading = {
                "revealed": "Vote Revealed and Counted on Sepolia",
                "committed": "Vote Committed on Sepolia",
                "sending": "Vote Submitted - Confirmation Pending",
                "sent_unconfirmed":
                    "Vote Submitted - Confirmation Pending",
                "reveal_failed":
                    "Vote Committed on Sepolia - Reveal Pending",
                "failed": "Vote Submission Failed",
            }.get(row["status"], "Vote Recorded on Sepolia")
            # The selection stays hidden until the Reveal phase - the
            # receipt never exposes the unrevealed choice.
            return render_template(
                "receipt.html",
                vote_status=row["status"],
                status_heading=status_heading,
                vote={"election_id": row["election_id"],
                      "receipt": "Commitment " + row["commitment"],
                      "created_at": row["created_at"],
                      "title": election["title"],
                      "ballot_type": row["ballot_type"],
                      "candidate": "Hidden until reveal phase",
                      "party": "Commit-reveal keeps the choice secret",
                      "block_index": None, "block_hash": "",
                      "previous_hash": ""},
                sepolia_tx=row["commit_tx_hash"],
                sepolia_pending=pending,
                etherscan=(f"{config.SEPOLIA_EXPLORER}/"
                           f"{row['commit_tx_hash']}"))
    # (The local-mode votes/ledger receipt lookup was removed with
    # local mode; every receipt is a Sepolia commitment, handled
    # above.)
    flash("Receipt not found.", "error")
    return redirect(url_for("ballots"))



@app.route("/badge/<int:election_id>")
def badge(election_id):
    """The voter's downloadable 'I Voted' badge for one election.

    Earned, never given: it exists only when this voter actually
    has a vote (cast or committed) in this election."""
    voter = _current_voter()
    if not voter:
        return redirect(url_for("login"))
    from database import nadra_db, voting_db
    from services import badge_service
    election = voting_db.get_election(election_id)
    if not election:
        abort(404)
    cast_on = None
    for pr in voting_db.get_pending_reveals():
        if pr["election_id"] == election_id and \
                pr["voter_id"] == voter["id"] and \
                pr["status"] in ("committed", "revealed"):
            cast_on = pr["created_at"]
            break
    if not cast_on:
        flash("You have not voted in this election yet.", "error")
        return redirect(url_for("ballots"))
    name = ""
    for c in nadra_db.get_all_citizens():
        if nadra_db.hash_cnic(c["cnic"]) == voter["cnic_hash"]:
            name = c["full_name"]
            break
    png = badge_service.make_badge(
        name or "Voter", election["title"], election["ballot_type"],
        str(cast_on)[:10])
    if png is None:
        flash("The badge is not available on this system.", "error")
        return redirect(url_for("ballots"))
    return send_file(io.BytesIO(png), mimetype="image/png",
                     as_attachment=True,
                     download_name=f"i-voted-badge-{election_id}.png")


_IMAGE_MIMES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".png": "image/png"}


@app.route("/candidate-photo/<int:candidate_id>")
def candidate_photo(candidate_id):
    """Serve a candidate's photo (stored by the Admin application).

    Only the file name recorded on the candidate row is served, from
    the candidate-photos folder - no arbitrary file access."""
    from database import voting_db
    with voting_db.get_connection() as conn:
        row = conn.execute(
            "SELECT photo_path FROM candidates WHERE id=?",
            (candidate_id,)).fetchone()
    if not row or not row["photo_path"]:
        abort(404)
    path = os.path.join(config.CANDIDATE_PHOTOS_DIR,
                        os.path.basename(row["photo_path"]))
    if not os.path.isfile(path):
        abort(404)
    # Only whitelisted image types are ever served (audit-5 hygiene).
    mime = _IMAGE_MIMES.get(os.path.splitext(path)[1].lower())
    if mime is None:
        abort(404)
    return send_file(path, mimetype=mime)


@app.route("/candidate-symbol/<int:candidate_id>")
def candidate_symbol(candidate_id):
    """Serve a candidate's party-symbol image (stored by the Admin
    application). Only the recorded file name is served."""
    from database import voting_db
    with voting_db.get_connection() as conn:
        row = conn.execute(
            "SELECT symbol_path FROM candidates WHERE id=?",
            (candidate_id,)).fetchone()
    if not row or not row["symbol_path"]:
        abort(404)
    path = os.path.join(config.CANDIDATE_PHOTOS_DIR,
                        os.path.basename(row["symbol_path"]))
    if not os.path.isfile(path):
        abort(404)
    mime = _IMAGE_MIMES.get(os.path.splitext(path)[1].lower())
    if mime is None:
        abort(404)
    return send_file(path, mimetype=mime)


_RESULTS_CACHE = {"at": 0.0, "data": None}


@app.route("/results")
def results():
    # Audit-5 hygiene: results reads hit the chain per election, so
    # a brief in-process cache (~15s) keeps a busy results page from
    # hammering the RPC endpoint. Errors are cached too, but only
    # for the same short window.
    import time
    now = time.time()
    if _RESULTS_CACHE["data"] is not None and \
            now - _RESULTS_CACHE["at"] < 15:
        return render_template("results.html",
                               data=_RESULTS_CACHE["data"])
    from database import voting_db
    elections = voting_db.get_elections()
    data = []
    for e in elections:
        # M11: visibility is decided BEFORE any chain query - an
        # unpublished election must not trigger a contract read.
        visible = results_service.results_visible(e["id"])
        if visible:
            ok, res = results_service.results_for_election(e["id"])
        else:
            ok, res = False, None
        data.append({"election": dict(e), "visible": visible,
                     "results": res if (ok and visible) else None,
                     "error": res if (visible and not ok) else None})
    _RESULTS_CACHE.update(at=now, data=data)
    return render_template("results.html", data=data)


if __name__ == "__main__":
    init_db.init_all()
    print(f"Voter website running at "
          f"http://{config.FLASK_HOST}:{config.FLASK_PORT}")
    app.run(host=config.FLASK_HOST, port=config.FLASK_PORT,
            debug=config.FLASK_DEBUG)

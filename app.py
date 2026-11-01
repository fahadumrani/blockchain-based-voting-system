"""Voter Website - Flask backend (voter-facing pages ONLY).

Voters never connect to the databases directly; every database access
goes through the service layer. NADRA access is read-only.
"""
import io
import os
import secrets

from flask import (abort, flash, Flask, redirect, render_template,
                   request, send_file, session, url_for)

import config
from database import init_db
from services import results_service, voter_service

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config.update(
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # login photos: max 5 MB
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(config.WEB_SECURE_COOKIES),
)
if config.WEB_BEHIND_PROXY:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1,
                            x_host=1)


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


def _live_photo_bytes():
    """The voter's live photo as bytes: the uploaded file if one was
    chosen, otherwise the webcam capture (base64 data URL the login
    page's script puts in the hidden field). None if neither came in."""
    upload = request.files.get("live_photo_file")
    if upload is not None and upload.filename:
        return upload.read()
    data = (request.form.get("live_photo_data") or "").strip()
    if data:
        import base64
        _header, _, payload = data.partition(",")
        if payload and "base64" in _header:
            try:
                return base64.b64decode(payload)
            except Exception:
                return None
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    # Website login is CNIC + face match against the NADRA record
    # photo (voter_service.login_with_face). There is no password.
    if request.method == "POST":
        if not _csrf_valid():
            flash("Session expired - please try again.", "error")
            return redirect(url_for("login"))
        photo = _live_photo_bytes()
        voter, error = voter_service.login_with_face(
            request.form.get("cnic", ""), photo)
        if error:
            flash(error, "error")
        else:
            session["voter_id"] = voter["id"]
            session["constituency"] = voter["constituency"]
            return redirect(url_for("ballots"))
    return render_template("login.html")



@app.route("/logout")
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
    with voting_db.get_connection() as conn:
        my_votes = {row["election_id"]: row["receipt"] for row in
                    conn.execute("SELECT election_id, receipt FROM votes"
                                 " WHERE voter_id=?", (voter["id"],))}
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
    return render_template("ballot.html", voter=voter, election=election,
                           candidates=candidates, already_voted=already,
                           my_votes=None, list_my_candidates=None)


@app.route("/vote/<int:election_id>", methods=["POST"])
def vote(election_id):
    voter = _current_voter()
    if not voter:
        return redirect(url_for("login"))
    if not _csrf_valid():
        flash("Session expired - please try again.", "error")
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
        if isinstance(extra, dict):        # Sepolia mode -> commitment receipt
            return redirect(url_for("receipt", r=extra["commitment"]))
        return redirect(url_for("receipt", r=extra))     # local receipt code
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
            # The selection stays hidden until the Reveal phase - the
            # receipt never exposes the unrevealed choice.
            return render_template(
                "receipt.html",
                vote={"election_id": row["election_id"],
                      "receipt": "Commitment " + row["commitment"][:14] + "...",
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
    with voting_db.get_connection() as conn:
        row = conn.execute(
            "SELECT v.election_id, v.receipt, v.created_at, e.title, e.ballot_type,"
            " c.name AS candidate, c.party, l.block_index, l.block_hash,"
            " l.previous_hash FROM votes v JOIN elections e"
            " ON e.id = v.election_id JOIN candidates c"
            " ON c.id = v.candidate_id JOIN ledger l ON l.receipt = v.receipt"
            " WHERE v.receipt=? AND v.voter_id=?",
            (receipt_code, voter["id"])).fetchone()
    if not row:
        flash("Receipt not found.", "error")
        return redirect(url_for("ballots"))
    return render_template("receipt.html", vote=row)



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
    with voting_db.get_connection() as conn:
        row = conn.execute(
            "SELECT created_at FROM votes WHERE election_id=?"
            " AND voter_id=?", (election_id, voter["id"])).fetchone()
    if row:
        cast_on = row["created_at"]
    else:
        for pr in voting_db.get_pending_reveals():
            if pr["election_id"] == election_id and \
                    pr["voter_id"] == voter["id"]:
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
    return send_file(path)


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
    return send_file(path)


@app.route("/results")
def results():
    from database import voting_db
    elections = voting_db.get_elections()
    data = []
    for e in elections:
        ok, res = results_service.results_for_election(e["id"])
        visible = results_service.results_visible(e["id"])
        data.append({"election": dict(e), "visible": visible,
                     "results": res if (ok and visible) else None,
                     "error": res if not ok else None})
    return render_template("results.html", data=data)


if __name__ == "__main__":
    init_db.init_all()
    print(f"Voter website running at "
          f"http://{config.FLASK_HOST}:{config.FLASK_PORT}")
    app.run(host=config.FLASK_HOST, port=config.FLASK_PORT,
            debug=config.FLASK_DEBUG)

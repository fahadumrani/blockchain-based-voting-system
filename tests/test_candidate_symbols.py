"""Tests for party-symbol images (2026-10-31).

The party symbol (nishan) is saved as a picture, exactly like the
candidate's photo: the Admin form stores it in
data/candidate_photos as symbol_<id>.<ext>, the database records it,
and the voter website shows the symbol image on the ballot in place
of the text symbol. A candidate without a symbol image keeps the
text/emoji symbol, unchanged.

Run from the project root:
    xvfb-run -a python tests/test_candidate_symbols.py
Uses temporary databases and folders so real data is never touched.
"""
import base64
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="cand_symbol_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")
config.CANDIDATE_PHOTOS_DIR = os.path.join(_tmp, "candidate_photos")

from database import init_db, voting_db  # noqa: E402

PASSED = []
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def main():
    print("Party-symbol image tests:")
    init_db.init_all()

    ok, _ = voting_db.create_election(
        "Symbol Election NA", "NA", mode="sepolia", onchain_id=89,
        contract_address="0x00000000000000000000000000000000000000CC")
    check("election created", ok)
    eid = voting_db.get_elections()[0]["id"]

    ok, _ = voting_db.add_candidate(
        eid, "Symbol Candidate", "Party A", "Bat", "NA-254",
        symbol_path="symbol_1.png")
    check("candidate with a symbol image is added", ok)
    ok, _ = voting_db.add_candidate(
        eid, "Text Candidate", "Party B", "Ball", "NA-254")
    check("candidate without a symbol image is added", ok)
    cands = {c["name"]: c for c in voting_db.get_candidates(eid)}
    cid_sym = cands["Symbol Candidate"]["id"]
    cid_txt = cands["Text Candidate"]["id"]
    check("the symbol file name is recorded on the row",
          cands["Symbol Candidate"]["symbol_path"] == "symbol_1.png")
    check("no symbol image means an empty symbol_path",
          (cands["Text Candidate"]["symbol_path"] or "") == "")

    ok, _ = voting_db.set_candidate_symbol(cid_txt, "late.png")
    check("set_candidate_symbol records an image later",
          any(c["symbol_path"] == "late.png"
              for c in voting_db.get_candidates(eid)))
    voting_db.set_candidate_symbol(cid_txt, "")

    # --- the website serves the symbol image ---
    os.makedirs(config.CANDIDATE_PHOTOS_DIR, exist_ok=True)
    with open(os.path.join(config.CANDIDATE_PHOTOS_DIR,
                           "symbol_1.png"), "wb") as fh:
        fh.write(PNG_BYTES)
    import app as webapp
    client = webapp.app.test_client()
    resp = client.get(f"/candidate-symbol/{cid_sym}")
    check("the symbol route serves the recorded file",
          resp.status_code == 200 and resp.data == PNG_BYTES)
    check("a candidate without a symbol image gets a 404",
          client.get(f"/candidate-symbol/{cid_txt}").status_code == 404)
    check("an unknown candidate gets a 404",
          client.get("/candidate-symbol/999999").status_code == 404)

    # --- the ballot shows the symbol image, text as fallback ---
    voting_db.set_election_status(eid, "active")
    with voting_db.get_connection() as conn:
        conn.execute(
            "INSERT INTO voters (cnic_hash, constituency,"
            " provincial_constituency) VALUES (?,?,?)",
            ("symbolhash", "NA-254", "PB-13"))
        conn.commit()
    voter_id = voting_db.get_all_voters()[0]["id"]
    with client.session_transaction() as sess:
        sess["voter_id"] = voter_id
    resp = client.get(f"/ballot/{eid}")
    html = resp.get_data(as_text=True)
    check("the ballot page renders", resp.status_code == 200)
    check("exactly one ballot card carries a symbol image",
          html.count('class="cand-symbol"') == 1)
    check("the symbol card points at the symbol route",
          f"/candidate-symbol/{cid_sym}" in html)
    check("the other card keeps the text symbol",
          html.count('class="symbol"') == 1 and "Ball" in html)

    # --- the Admin form stores a chosen symbol image ---
    import admin_desktop as ad

    class _AutoLogin:
        def __init__(self, master):
            self.master = master

        def run(self):
            return True

    ad.AdminLogin = _AutoLogin
    # Legacy local fixture row (raw insert - the storage API
    # refuses local elections since the audit fix pass).
    with voting_db.get_connection() as conn:
        conn.execute(
            "INSERT INTO elections (title, ballot_type, mode)"
            " VALUES (?, 'NA', 'local')", ("Admin Symbol Test",))
        conn.commit()
    eid2 = [e for e in voting_db.get_elections()
            if e["title"] == "Admin Symbol Test"][0]["id"]
    src = os.path.join(_tmp, "bat.png")
    with open(src, "wb") as fh:
        fh.write(PNG_BYTES)
    app = ad.AdminApp()
    app.withdraw()
    try:
        app._refresh_elections()
        app.c_election.set(f"{eid2} - Admin Symbol Test")
        app._refresh_candidates()
        app.c_name.insert(0, "Admin Candidate")
        app.c_party.insert(0, "Party C")
        app.c_symbol.insert(0, "Arrow")
        app.c_const.insert(0, "NA-254")
        app.c_symbol_img.insert(0, src)
        # Candidate photo is REQUIRED alongside the symbol (audit fix).
        _photo_src = os.path.join(_tmp, "photo.png")
        with open(_photo_src, "wb") as fh:
            fh.write(PNG_BYTES)
        app.c_photo.insert(0, _photo_src)
        app._add_candidate()
        rows = voting_db.get_candidates(eid2)
        check("Admin add stores the candidate", len(rows) == 1)
        cid2 = rows[0]["id"]
        check("...with the symbol recorded as symbol_<id>.png",
              rows[0]["symbol_path"] == f"symbol_{cid2}.png")
        check("...and the file copied into candidate_photos",
              os.path.isfile(os.path.join(
                  config.CANDIDATE_PHOTOS_DIR,
                  f"symbol_{cid2}.png")))
        # Update with a different symbol image
        src2 = os.path.join(_tmp, "arrow.jpg")
        with open(src2, "wb") as fh:
            fh.write(PNG_BYTES)
        app._refresh_candidates()
        app.c_tree.selection_set(app.c_tree.get_children()[0])
        app._on_candidate_select()
        check("selecting the candidate fills the symbol field",
              app.c_symbol_img.get() == f"symbol_{cid2}.png")
        app.c_symbol_img.delete(0, "end")
        app.c_symbol_img.insert(0, src2)
        app._update_candidate()
        rows = voting_db.get_candidates(eid2)
        check("Admin update replaces the symbol image",
              rows[0]["symbol_path"] == f"symbol_{cid2}.jpg")
        check("the old symbol file is cleaned up",
              not os.path.exists(os.path.join(
                  config.CANDIDATE_PHOTOS_DIR,
                  f"symbol_{cid2}.png")))
    finally:
        app.destroy()

    print(f"\nAll {len(PASSED)} symbol-image tests passed.")


if __name__ == "__main__":
    main()

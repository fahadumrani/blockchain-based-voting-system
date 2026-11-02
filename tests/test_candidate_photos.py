"""Tests for candidate photos (2026-10-31).

The candidate's photograph travels the whole path: the Admin form
stores it (copied into data/candidate_photos), the database records
it, its file name goes on-chain as photoRef at add time, and the
voter website serves it on the ballot card next to the name, party
and symbol. A candidate without a photo renders exactly as before.

Run from the project root:
    xvfb-run -a python tests/test_candidate_photos.py
Uses temporary databases and folders so real data is never touched.
"""
import base64
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="cand_photo_test_")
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
    print("Candidate photo tests:")
    init_db.init_all()

    ok, _ = voting_db.create_election(
        "Photo Election NA", "NA", mode="sepolia", onchain_id=88,
        contract_address="0x00000000000000000000000000000000000000BB")
    check("election created", ok)
    eid = voting_db.get_elections()[0]["id"]

    ok, _ = voting_db.add_candidate(
        eid, "Photo Candidate", "Party A", "Bat", "NA-254",
        photo_path="candidate_1.png")
    check("candidate with a photo is added", ok)
    ok, _ = voting_db.add_candidate(
        eid, "Plain Candidate", "Party B", "Ball", "NA-254")
    check("candidate without a photo is added", ok)
    cands = {c["name"]: c for c in voting_db.get_candidates(eid)}
    cid_photo = cands["Photo Candidate"]["id"]
    cid_plain = cands["Plain Candidate"]["id"]
    check("the photo file name is recorded on the row",
          cands["Photo Candidate"]["photo_path"] == "candidate_1.png")
    check("no photo means an empty photo_path",
          (cands["Plain Candidate"]["photo_path"] or "") == "")

    ok, _ = voting_db.set_candidate_photo(cid_plain, "later.jpg")
    check("set_candidate_photo records a photo later",
          voting_db.get_candidates(eid)[1]["photo_path"] == "later.jpg"
          or any(c["photo_path"] == "later.jpg"
                 for c in voting_db.get_candidates(eid)))
    voting_db.set_candidate_photo(cid_plain, "")

    # --- the website serves the photo, and only the recorded one ---
    os.makedirs(config.CANDIDATE_PHOTOS_DIR, exist_ok=True)
    with open(os.path.join(config.CANDIDATE_PHOTOS_DIR,
                           "candidate_1.png"), "wb") as fh:
        fh.write(PNG_BYTES)
    import app as webapp
    client = webapp.app.test_client()
    resp = client.get(f"/candidate-photo/{cid_photo}")
    check("the photo route serves the recorded file",
          resp.status_code == 200 and resp.data == PNG_BYTES)
    check("a candidate without a photo gets a 404",
          client.get(f"/candidate-photo/{cid_plain}").status_code == 404)
    check("an unknown candidate gets a 404",
          client.get("/candidate-photo/999999").status_code == 404)

    # --- the ballot card shows the photo ---
    voting_db.set_election_status(eid, "active")
    with voting_db.get_connection() as conn:
        conn.execute(
            "INSERT INTO voters (cnic_hash, constituency,"
            " provincial_constituency) VALUES (?,?,?)",
            ("testhash", "NA-254", "PB-13"))
        conn.commit()
    voter_id = voting_db.get_all_voters()[0]["id"]
    with client.session_transaction() as sess:
        sess["voter_id"] = voter_id
    resp = client.get(f"/ballot/{eid}")
    html = resp.get_data(as_text=True)
    check("the ballot page renders", resp.status_code == 200)
    check("exactly one ballot card carries a photo",
          html.count('class="cand-photo"') == 1)
    check("the photo card points at the photo route",
          f"/candidate-photo/{cid_photo}" in html)

    # --- the Admin form stores a chosen photo end to end ---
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
            " VALUES (?, 'NA', 'local')", ("Admin Photo Test",))
        conn.commit()
    eid2 = [e for e in voting_db.get_elections()
            if e["title"] == "Admin Photo Test"][0]["id"]
    src = os.path.join(_tmp, "myphoto.png")
    with open(src, "wb") as fh:
        fh.write(PNG_BYTES)
    app = ad.AdminApp()
    app.withdraw()
    try:
        app._refresh_elections()
        key = f"{eid2} - Admin Photo Test"
        app.c_election.set(key)
        app._refresh_candidates()
        app.c_name.insert(0, "Admin Candidate")
        app.c_party.insert(0, "Party C")
        app.c_symbol.insert(0, "Star")
        app.c_const.insert(0, "NA-254")
        app.c_photo.insert(0, src)
        # Symbol image is REQUIRED alongside the photo (audit fix).
        _sym_src = os.path.join(_tmp, "sym.png")
        with open(_sym_src, "wb") as fh:
            fh.write(PNG_BYTES)
        app.c_symbol_img.insert(0, _sym_src)
        app._add_candidate()
        rows = voting_db.get_candidates(eid2)
        check("Admin add stores the candidate", len(rows) == 1)
        cid2 = rows[0]["id"]
        stored = rows[0]["photo_path"]
        check("...with the photo recorded as candidate_<id>.png",
              stored == f"candidate_{cid2}.png")
        check("...and the file copied into candidate_photos",
              os.path.isfile(os.path.join(
                  config.CANDIDATE_PHOTOS_DIR, stored)))
        # Update with a different photo (different extension)
        src2 = os.path.join(_tmp, "other.jpg")
        with open(src2, "wb") as fh:
            fh.write(PNG_BYTES)
        app._refresh_candidates()
        app.c_tree.selection_set(app.c_tree.get_children()[0])
        app._on_candidate_select()
        app.c_photo.delete(0, "end")
        app.c_photo.insert(0, src2)
        app._update_candidate()
        rows = voting_db.get_candidates(eid2)
        check("Admin update replaces the photo",
              rows[0]["photo_path"] == f"candidate_{cid2}.jpg")
        check("the old photo file is cleaned up",
              not os.path.exists(os.path.join(
                  config.CANDIDATE_PHOTOS_DIR,
                  f"candidate_{cid2}.png")))
    finally:
        app.destroy()

    print(f"\nAll {len(PASSED)} candidate-photo tests passed.")


if __name__ == "__main__":
    main()

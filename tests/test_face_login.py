"""Flow tests for the website CNIC + face login (no password).

Run from the project root:  python tests/test_face_login.py
Uses temporary databases and a stubbed face engine - the real
DeepFace engine is NOT installed in this environment and is verified
separately. The stub is controlled per-case via STUB["result"].
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="face_login_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import face_service, security_log  # noqa: E402
from services import voter_service as vs  # noqa: E402

import app as webapp  # noqa: E402

PASSED = []

import re as _re


def _csrf(client, url="/login"):
    """Fetch a page and extract its CSRF token for the next POST."""
    html = client.get(url).get_data(as_text=True)
    m = _re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
    return m.group(1) if m else ""


# Deterministic stand-in for the real engine; each case sets the result.
STUB = {"result": (True, "match:distance=0.1000"),
        "seen_paths": []}


def _stub_verify(nadra_photo_path, live_image_bytes):
    STUB["seen_paths"].append(nadra_photo_path)
    return STUB["result"]


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def _log_events():
    return {e["event"] for e in security_log.get_entries(500)}


def _attach_dummy_photo(cnic):
    src = os.path.join(_tmp, f"src_{cnic}.jpg")
    with open(src, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")  # content irrelevant: stubbed
    citizen = nadra_db.get_citizen(cnic)
    ok, _msg = nadra_db.attach_photo(citizen["id"], src)
    assert ok
    return citizen["id"]


def engine_tests():
    print("== Face engine failure reasons (real function) ==")
    ok, detail = face_service.verify_against_nadra_photo(
        os.path.join(_tmp, "missing_photo.jpg"), b"whatever")
    check("a missing record photo is its own reason (no_photo)",
          not ok and detail.startswith("no_photo"))
    try:
        import io
        from PIL import Image  # noqa: F401
        from deepface import DeepFace  # noqa: F401
        ready = True
    except ImportError:
        ready = False
    if not ready:
        print("  [SKIP] too-dark engine checks (need Pillow + DeepFace)")
        return
    dummy = os.path.join(_tmp, "dummy_nadra.jpg")
    with open(dummy, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    buf = io.BytesIO()
    Image.new("L", (320, 240), 8).save(buf, format="JPEG")
    ok, detail = face_service.verify_against_nadra_photo(
        dummy, buf.getvalue())
    check("a near-black live photo is reported too_dark, not a guess",
          not ok and detail.startswith("too_dark"))
    buf = io.BytesIO()
    Image.new("L", (320, 240), 210).save(buf, format="JPEG")
    ok, detail = face_service.verify_against_nadra_photo(
        dummy, buf.getvalue())
    check("a bright photo is NOT blamed on darkness",
          not detail.startswith("too_dark"))


def run_tests():
    engine_tests()
    init_db.init_all()
    face_service.verify_against_nadra_photo = _stub_verify
    client = webapp.app.test_client()

    print("== NADRA photo storage ==")
    cols = [r[1] for r in nadra_db.get_connection().execute(
        "PRAGMA table_info(citizens)")]
    check("citizens table has photo_path column", "photo_path" in cols)
    _attach_dummy_photo("35202-0000011-1")   # adult, NA-254 (has photo)
    _attach_dummy_photo("35202-0000020-3")   # adult, NA-254 (has photo)
    cit = nadra_db.get_citizen("35202-0000011-1")
    check("photo_path recorded on the citizen", bool(cit["photo_path"]))
    check("photo file copied into data/nadra_photos",
          os.path.isfile(nadra_db.photo_abspath(cit["photo_path"])))

    print("== Voter record not yet synced ==")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000020-3",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("login blocked before NADRA sync",
          r.status_code == 200 and b"has not been prepared yet" in r.data)
    check("no session after blocked login",
          client.get("/ballots").status_code == 302)

    created, _skipped, _existing = vs.sync_voters_from_nadra()
    check("voter accounts synced from NADRA", created >= 1)

    print("== Unknown CNIC ==")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000044-9",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("unknown CNIC gets the NADRA-office message",
          b"was not found in the NADRA record" in r.data)
    check("unknown CNIC logged", "invalid_cnic" in _log_events())

    # The underage citizen is created by this suite itself: the
    # init_db demo seed no longer ships an underage citizen
    # (audit-5 hygiene), so the scenario provides its own.
    nadra_db.add_citizen("35202-0000031-1", "Ahmed Jan",
                         "2012-06-20", "0300-0000028", "NA-262", "")

    print("== Under-18 citizen ==")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000031-1",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("under-18 blocked as ineligible", b"Ineligible" in r.data)
    check("under-18 logged", "underage" in _log_events())

    print("== Citizen without a NADRA photo ==")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000016-2",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("no-photo citizen gets the NADRA-office message",
          b"No photograph is available" in r.data)
    check("no-photo attempt logged",
          "face_login_no_photo" in _log_events())

    print("== No face in the live photo ==")
    STUB["result"] = (False, "no_face:live")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000011-1",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("no-face live photo gets the friendly chehra message",
          b"No face could be detected in the live" in r.data)
    check("no session after no-face failure",
          client.get("/ballots").status_code == 302)

    print("== Face does not match ==")
    STUB["result"] = (False, "no_match:distance=0.9000")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000011-1",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("no-match denied with the match message",
          b"did not match" in r.data)
    check("no session after no-match",
          client.get("/ballots").status_code == 302)
    check("no-match logged", "face_login_no_match" in _log_events())

    print("== Live photo too dark ==")
    STUB["result"] = (False, "too_dark:brightness=12")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000011-1",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("too-dark live photo gets the roshni message",
          b"The photograph is too dark" in r.data)
    check("too-dark attempt logged",
          "face_login_too_dark" in _log_events())
    check("no session after too-dark failure",
          client.get("/ballots").status_code == 302)

    print("== Face matches -> session -> ballot page ==")
    STUB["result"] = (True, "match:distance=0.1234")
    r = client.post("/login", data={"csrf_token": _csrf(client), 
        "cnic": "35202-0000011-1",
        "live_photo_data": "data:image/jpeg;base64,/9j/2Q=="})
    check("match redirects to ballots", r.status_code == 302)
    check("ballot page reachable with the session",
          client.get("/ballots").status_code == 200)
    check("engine was given the NADRA photo path",
          STUB["seen_paths"] and
          STUB["seen_paths"][-1].endswith("35202-0000011-1.jpg"))

    print(f"\nAll {len(PASSED)} face-login checks passed.")


if __name__ == "__main__":
    try:
        run_tests()
    finally:
        for path in (config.NADRA_DB_PATH, config.VOTING_DB_PATH):
            try:
                os.remove(path)
            except OSError:
                pass

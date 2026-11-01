"""Tests for the Publish Results control (2026-10-31).

The rule: results appear on the voter website only after the
election is CLOSED *and* the admin has officially published them -
the announcement step, mirroring a real election commission.
Covers the visibility lifecycle, the Election Guide's new final
step, and the Admin app's Publish Results action end to end.

Run from the project root:
    xvfb-run -a python tests/test_publish_results.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="publish_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "photos")

from database import init_db, voting_db  # noqa: E402
from services import results_service  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def main():
    print("Publish Results control tests:")
    init_db.init_all()

    ok, res = voting_db.create_election(
        "Publish Test NA", "NA", mode="sepolia", onchain_id=77,
        contract_address="0x00000000000000000000000000000000000000AA")
    check("sepolia election created", ok)
    eid = voting_db.get_elections()[0]["id"]  # newest first

    check("a new election's results are not visible",
          results_service.results_visible(eid) is False)

    ok, _ = voting_db.set_election_status(eid, "active")
    check("status can move to active", ok)
    check("an active election's results are not visible",
          results_service.results_visible(eid) is False)

    ok, _ = voting_db.set_election_status(eid, "closed")
    check("status can move to closed", ok)
    check("CLOSED alone no longer publishes results - the "
          "announcement step is still required",
          results_service.results_visible(eid) is False)

    ok, msg = voting_db.set_results_published(eid)
    check("publish succeeds", ok)
    check("closed + published = results visible on the website",
          results_service.results_visible(eid) is True)

    ok, _ = voting_db.set_results_published(eid, False)
    check("unpublish hides the results again",
          ok and results_service.results_visible(eid) is False)
    voting_db.set_results_published(eid, True)

    ok, msg = voting_db.set_results_published(999999)
    check("publishing a missing election fails cleanly", not ok)

    # --- the Election Guide gains Publish as its final step ---
    import admin_desktop as ad
    row = voting_db.get_election(eid)
    steps = {s["key"]: s for s in ad.guide_steps(row, 2, 3, 3, 0)}
    check("guide: a published election's Publish step is done",
          steps["publish"]["state"] == "done")
    check("guide: every step done for a published election",
          all(s["state"] == "done" for s in steps.values()))

    voting_db.set_results_published(eid, False)
    row = voting_db.get_election(eid)
    steps_list = ad.guide_steps(row, 2, 3, 3, 0)
    steps = {s["key"]: s for s in steps_list}
    check("guide: closed but unpublished -> Publish is the "
          "current step",
          steps["publish"]["state"] == "current")
    check("guide: exactly one current step",
          sum(1 for s in steps_list if s["state"] == "current") == 1)
    check("guide: Publish points at Blockchain Controls",
          steps["publish"]["tab"] == "bc")

    # --- the Admin button action, end to end ---
    import tkinter.messagebox as mb
    ad.msg.showwarning = lambda *a, **k: None
    ad.msg.showinfo = lambda *a, **k: None
    ad.msg.showerror = lambda *a, **k: None
    app = ad.AdminApp()
    app.withdraw()
    try:
        app._refresh_elections()
        key = f"{eid} - Publish Test NA [sepolia]"
        check("the election is in the Blockchain Controls dropdown",
              key in app._emap_bc)
        app.bc_sel.set(key)
        app._publish_results()
        row = voting_db.get_election(eid)
        check("Admin Publish Results sets the flag",
              bool(row["results_published"]))
        check("...and the website now shows the results",
              results_service.results_visible(eid) is True)
        app._publish_results()  # second press: already published
        check("a second Publish press is a harmless no-op",
              results_service.results_visible(eid) is True)
    finally:
        app.destroy()

    print(f"\nAll {len(PASSED)} publish-results tests passed.")


if __name__ == "__main__":
    main()

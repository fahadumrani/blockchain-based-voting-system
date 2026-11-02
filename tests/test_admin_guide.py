"""Tests for the Admin app's Election Guide (step-by-step panel).

The guide gives the admin a single ordered map of the election
flow. Local elections were removed on 2026-10-31 (Sepolia only):
the engine reports a legacy local election as unsupported, the
create form offers no mode choice, and these checks pin both
behaviours plus the full Sepolia step sequence.

Run from the project root:  python tests/test_admin_guide.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="guide_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "photos")

import admin_desktop as ad  # noqa: E402
from database import voting_db  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(condition)
    assert condition, name


def states(steps):
    return {s["key"]: s["state"] for s in steps}


def current(steps):
    cur = [s for s in steps if s["state"] == "current"]
    assert len(cur) <= 1, "at most one current step"
    return cur[0] if cur else None


def fake(mode="sepolia", status="pending", onchain=7, published=0):
    return {"mode": mode, "status": status, "onchain_id": onchain,
            "results_published": published}


def main():
    print("Election Guide checks:")
    # --- engine: no election ---
    steps = ad.guide_steps(None)
    check("no election: Create is the current step",
          current(steps)["key"] == "create")

    # --- engine: local elections are removed ---
    steps = ad.guide_steps(fake("local"), cand_count=2)
    check("legacy local election: a single unsupported step",
          len(steps) == 1 and steps[0]["key"] == "unsupported"
          and steps[0]["state"] == "current"
          and "removed" in steps[0]["hint"])

    # --- engine: Sepolia flow ---
    steps = ad.guide_steps(fake(onchain=None), cand_count=1)
    check("sepolia without Onchain ID: Create is current again",
          current(steps)["key"] == "create")
    steps = ad.guide_steps(fake(), cand_count=0)
    check("sepolia, no candidates: Candidates is current",
          current(steps)["key"] == "candidates")
    steps = ad.guide_steps(fake(), cand_count=3,
                           voters_total=0, wallets_ready=0)
    check("sepolia, voters not provisioned: Provision is current",
          current(steps)["key"] == "provision")
    steps = ad.guide_steps(fake(), cand_count=3,
                           voters_total=5, wallets_ready=2)
    check("sepolia, provision partial (2/5): Provision stays current "
          "and the hint names the counts",
          current(steps)["key"] == "provision"
          and "2 of 5" in current(steps)["hint"])
    steps = ad.guide_steps(fake(), cand_count=3,
                           voters_total=5, wallets_ready=5)
    check("sepolia, all provisioned: Start is current",
          current(steps)["key"] == "start")
    steps = ad.guide_steps(fake(status="active"), cand_count=3,
                           voters_total=5, wallets_ready=5)
    check("sepolia, voting open: Stop & Reveal is current",
          current(steps)["key"] == "stop_reveal")
    steps = ad.guide_steps(fake(status="closed"), cand_count=3,
                           voters_total=5, wallets_ready=5)
    check("sepolia, closed but unpublished: Publish Results "
          "is current",
          current(steps)["key"] == "publish")
    steps = ad.guide_steps(fake(status="closed", published=1),
                           cand_count=3, voters_total=5,
                           wallets_ready=5)
    check("sepolia, closed + published: every step done, "
          "none current",
          all(s["state"] == "done" for s in steps)
          and current(steps) is None)

    # --- GUI: Sepolia flow through the guide + legacy local ---
    voting_db.init_db()
    # A legacy local row is pre-removal data: insert it directly,
    # since no API can create a local election any more.
    with voting_db.get_connection() as conn:
        conn.execute(
            "INSERT INTO elections (title, ballot_type, mode)"
            " VALUES ('Legacy Local Election', 'NA', 'local')")
        conn.commit()
    voting_db.create_election("Guide Sepolia Election", "NA",
                              mode="sepolia", onchain_id=7,
                              contract_address="0x1e8B3c2BaF0776A02196704B8c3f802C05001648")
    elections = voting_db.get_elections()
    local_e = next(e for e in elections if e["mode"] == "local")
    sepolia_e = next(e for e in elections if e["mode"] == "sepolia")
    app = ad.AdminApp()
    app.withdraw()
    try:
        check("create form has no mode selector any more "
              "(Sepolia only)",
              not hasattr(app, "e_mode"))
        check("guide follows the newest (Sepolia) election",
              app._guide_election()["id"] == sepolia_e["id"])
        check("guide says Candidates is next",
              app._g_current["key"] == "candidates")
        voting_db.add_candidate(sepolia_e["id"], "Cand One", "Party A",
                                "Sher", "NA-254")
        app._refresh_guide()
        check("after a candidate, guide says Provision is next",
              app._g_current["key"] == "provision")
        app._guide_go()
        check("guide navigation lands on the Blockchain tab",
              app.nb.index(app.nb.select()) == 3)
        for k, e in app._gmap.items():
            if e["id"] == local_e["id"]:
                app.g_sel.set(k)
                break
        app._refresh_guide()
        check("selecting the legacy local election shows it as "
              "removed / unsupported",
              app._g_current["key"] == "unsupported"
              and "removed" in app._g_current["hint"])
    finally:
        app.destroy()

    print(f"\nAll {len(PASSED)} admin-guide checks passed.")


if __name__ == "__main__":
    main()

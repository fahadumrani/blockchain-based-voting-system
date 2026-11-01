"""Tests for the Admin System Health Check (feature 5, 2026-10-31).

Unit checks for services/health_service.py (databases, RPC,
contract, wallet, face engine) with a fake blockchain service, and
a GUI pass: the dialog renders live results and a failure summary.

Run from the project root:
    xvfb-run -a python tests/test_health.py
Uses temporary databases so real data is never touched.
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="health_test_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.SECURITY_LOG_PATH = os.path.join(_tmp, "test_security.log")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "photos")

from database import init_db  # noqa: E402
from services import election_service, health_service  # noqa: E402

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


class FakeContract:
    def __init__(self):
        self.functions = self

    def isRegistered(self, _addr):
        return self

    def call(self):
        return False


class FakeEth:
    chain_id = 11155111

    def get_balance(self, _addr):
        return 2 * 10 ** 16


class FakeW3:
    def __init__(self):
        self.eth = FakeEth()


class FakeSvc:
    def __init__(self, err=None):
        self.w3 = FakeW3()
        self._err = err

    def connect_or_none(self):
        return self._err

    def get_contract(self, _addr):
        return FakeContract()


def main():
    print("System Health Check tests:")
    init_db.init_all()

    # --- databases ---
    name, ok, detail = health_service.check_databases()
    check("databases check passes on healthy databases",
          ok and "citizens" in detail)

    # --- face engine: consistent with this interpreter ---
    try:
        import deepface  # noqa: F401
        engine_here = True
    except Exception:
        engine_here = False
    name, ok, detail = health_service.check_face_engine()
    check("face engine check matches this Python's reality",
          ok == engine_here)

    # --- blockchain checks with a fake service ---
    election_service._owner_address = lambda svc: "0xOwner"
    results = list(health_service.run_all(
        contract_address="0xContract", svc=FakeSvc()))
    by_name = {n: (o, d) for n, o, d in results}
    check("RPC check passes on the fake Sepolia service",
          by_name["Blockchain connection (RPC)"][0])
    check("contract check passes (contract responds)",
          by_name["Voting contract"][0])
    check("wallet check passes and shows the balance",
          by_name["Admin wallet"][0]
          and "0.0200" in by_name["Admin wallet"][1])

    results = list(health_service.run_all(
        contract_address="0xContract", svc=FakeSvc(err="no route")))
    by_name = {n: (o, d) for n, o, d in results}
    check("RPC failure is reported plainly",
          not by_name["Blockchain connection (RPC)"][0]
          and "no route" in by_name["Blockchain connection (RPC)"][1])
    check("contract and wallet are skipped (not faked) when "
          "the RPC is down",
          "Skipped" in by_name["Voting contract"][1]
          and "Skipped" in by_name["Admin wallet"][1])

    results = list(health_service.run_all(
        contract_address=None, svc=FakeSvc()))
    by_name = {n: (o, d) for n, o, d in results}
    check("a missing contract address is a clear failure",
          not by_name["Voting contract"][0]
          and "No contract address" in by_name["Voting contract"][1])

    # --- GUI: the dialog renders results and the summary ---
    import admin_desktop as ad
    fake_results = [("Databases", True, "All good."),
                    ("Voting contract", False, "Boom - fix me."),
                    ("Admin wallet", True, "0.0200 SepoliaETH.")]
    orig_run_all = health_service.run_all
    health_service.run_all = lambda **kw: iter(fake_results)
    app = ad.AdminApp()
    app.withdraw()
    try:
        app._open_health()
        win = app._health_win
        deadline = time.time() + 5
        while time.time() < deadline and "failed" not in \
                app._health_summary.cget("text"):
            win.update()
            time.sleep(0.05)
        check("dialog renders one row per check",
              len(app._health_list.winfo_children()) == 3)
        check("summary names the failure count and the failed check",
              "1 of 3 checks failed" in app._health_summary.cget("text")
              and "Voting contract" in app._health_summary.cget("text"))
        win.destroy()
    finally:
        health_service.run_all = orig_run_all
        app.destroy()

    print(f"\nAll {len(PASSED)} health-check tests passed.")


if __name__ == "__main__":
    main()

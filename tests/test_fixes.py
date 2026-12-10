"""Regression tests for the 2026-10-30 code review fixes (Fix-Prompt #6).

Covers what the older suites did not:
  - add_candidate_onchain returns a 3-tuple the Admin handler can unpack,
    and admin_desktop.py actually unpacks 3 values (Part A).
  - The Admin app no longer has a Clear Log path; Security & Log is
    append-only for the admin (Part C).
  - Wallet provisioning end-to-end on an in-memory chain: funded happy
    path with a stored funding tx + real balance, idempotent re-run, and
    the low-admin-balance stop BEFORE any transfer (Part B).
  - Duplicate (contract, onchain_id) Sepolia elections are refused
    locally (Part D).
  - init_db no longer seeds local test elections (Part E).

Run from the project root:  python tests/test_fixes.py
Uses temporary databases and a temp voter-key file; real data untouched.
"""
import hashlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Test-only keys, set BEFORE importing config so a local .env can never
# override them (real environment variables win in config._load_dotenv).
# VOTING_ADMIN_KEY is the eth-tester account-0 key (address 0x7E5F...95Bdf).
os.environ["VOTING_KEY"] = "test-fixes-secret-0123456789abcde"
os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="voting_fixes_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")

from database import init_db, voting_db  # noqa: E402
from services import election_service as es  # noqa: E402
from services import wallet_service  # noqa: E402

wallet_service.KEYS_PATH = os.path.join(_tmp, "voter_keys.enc")

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(condition)
    assert condition, name


def _h(cnic):
    return hashlib.sha256(cnic.encode()).hexdigest()


def run_tests():
    print("== Seeding (Part E) ==")
    init_db.init_all()
    check("no local test elections are seeded anymore",
          voting_db.get_elections() == [])

    print("== Return-shape contract (Part A) ==")
    res = es.add_candidate_onchain(
        None, {"contract_address": "0x0", "onchain_id": 1},
        "n", "p", "s", "NA-1", "NA")
    check("add_candidate_onchain returns 3 values", len(res) == 3)
    ok_u, msg_u, tx_u = res  # the exact unpack the Admin handler performs
    check("3-value unpack works (no ValueError)", ok_u is False and tx_u == "")
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "admin_desktop.py"),
        encoding="utf-8").read()
    check("admin_desktop unpacks ok2,msg2,cand_tx",
          "ok2,msg2,cand_tx=es.add_candidate_onchain(" in src)

    print("== Security & Log is append-only (Part C) ==")
    check("no Clear Log button in Admin app", "Clear Log" not in src)
    check("no _clear_log handler in Admin app", "_clear_log" not in src)

    print("== Funding transfer gas (live-Sepolia lesson) ==")
    wsrc = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "web3_service.py"),
        encoding="utf-8").read()
    seg = wsrc[wsrc.index("def send_value"):]
    check("send_value estimates gas live (no fixed 21000 limit)",
          "estimate_gas" in seg and '"gas": 21000' not in seg)

    print("== Funding constant (Part B) ==")
    check("FUNDING_WEI defined once via config",
          wallet_service.FUNDING_WEI == config.VOTER_FUNDING_WEI
          and wallet_service.FUNDING_WEI > 0)

    print("== Provisioning on in-memory chain (Part B) ==")
    from web3.providers.eth_tester import EthereumTesterProvider
    from web3_service import Web3Service
    svc = Web3Service(provider=EthereumTesterProvider())
    w3 = svc.w3
    owner = w3.eth.accounts[0]
    address, _ = svc.deploy(owner)
    es.set_web3_service(svc)
    ok, msg = es.create_election("Fix Test NA", "NA", "sepolia", 1, address)
    check("sepolia election created via service", ok)
    election = voting_db.get_elections("sepolia")[0]

    print("== Duplicate on-chain election guard (Part D) ==")
    ok_d, msg_d = es.create_election("Dup NA", "NA", "sepolia", 1, address)
    check("same contract + onchain_id refused locally",
          (not ok_d) and "already used" in msg_d)

    print("== Candidate add via the app path (Part A / contract ABI) ==")
    voting_db.add_candidate(election["id"], "Cand One", "Party A",
                            "Star", "NA-101")
    cid = voting_db.get_candidates(election["id"])[0]["id"]
    ok_c, msg_c, tx_c = es.add_candidate_onchain(
        svc, election, "Cand One", "Party A", "Star", "NA-101", "NA",
        candidate_id=cid, photo_ref="")
    check("service add_candidate_onchain lands on-chain",
          ok_c and bool(tx_c))
    check("on-chain candidate count is 1",
          es.get_onchain_candidate_count(svc, election) == 1)

    voting_db.create_voter(_h("111"), "NA-101")
    voting_db.create_voter(_h("222"), "NA-101")
    v1 = voting_db.get_voter_by_cnic_hash(_h("111"))
    v2 = voting_db.get_voter_by_cnic_hash(_h("222"))

    ok_p, res_p = wallet_service.provision_wallet(svc, election, v1["id"])
    check("provision happy path returns ok", ok_p)
    w = voting_db.get_wallet(v1["id"])
    check("wallet status is registered (funded AND registered)",
          w["status"] == "registered")
    check("funding tx hash stored", bool(w["funding_tx_hash"]))
    check("voter wallet balance equals the funding amount",
          w3.eth.get_balance(w["address"]) == config.VOTER_FUNDING_WEI)
    key = wallet_service.get_voter_key(w["address"])
    check("stored key decrypts to the wallet address",
          w3.eth.account.from_key(key).address == w["address"])
    contract = svc.get_contract(election["contract_address"])
    check("voter registered on-chain during Setup (register path)",
          contract.functions.isRegistered(w["address"]).call())

    ok_i, res_i = wallet_service.provision_wallet(svc, election, v1["id"])
    check("re-provision is idempotent (same wallet, no new transfer)",
          ok_i and res_i["address"] == w["address"]
          and w3.eth.get_balance(w["address"]) == config.VOTER_FUNDING_WEI)

    # Registration must retry past a one-off RPC failure (live bug:
    # Voter 1 funded but a single failed registration locked the
    # voter out forever once voting started).
    voting_db.create_voter(_h("333"), "NA-101")
    v3 = voting_db.get_voter_by_cnic_hash(_h("333"))
    orig_send = svc.send_transaction
    flaky_state = {"failed": False}
    def _flaky_send(fn, from_account, private_key=None, **kw):
        if getattr(fn, "fn_name", "") == "registerVoter" \
                and not flaky_state["failed"]:
            flaky_state["failed"] = True
            raise RuntimeError("nonce too low (simulated RPC lag)")
        return orig_send(fn, from_account, private_key, **kw)
    svc.send_transaction = _flaky_send
    try:
        ok_f, res_f = wallet_service.provision_wallet(svc, election,
                                                      v3["id"])
    finally:
        svc.send_transaction = orig_send
    w3rd = voting_db.get_wallet(v3["id"])
    check("registration retries past a one-off RPC failure",
          ok_f and flaky_state["failed"]
          and contract.functions.isRegistered(w3rd["address"]).call())

    # Low admin balance stops provisioning BEFORE any transfer.
    # This scenario runs while the election is still in Setup:
    # since the audit-5 phase guard, provisioning outside Setup is
    # refused before the balance is ever checked. v4's halqa has
    # no candidates, so the unregistered v4 cannot block Start.
    from eth_account import Account
    voting_db.create_voter(_h("444"), "NA-102")
    v4 = voting_db.get_voter_by_cnic_hash(_h("444"))
    os.environ["VOTING_ADMIN_KEY"] = Account.create().key.hex()
    try:
        ok_l, res_l = wallet_service.provision_wallet(svc, election, v4["id"])
    finally:
        os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"
    check("low admin balance stops provisioning", not ok_l)
    check("wallet marked funding_failed",
          voting_db.get_wallet(v4["id"])["status"] == "funding_failed")
    events = [r["event"] for r in voting_db.get_security_log(200)]
    check("low-balance stop is written to Security & Log",
          "wallet_balance_too_low" in events)

    # Start Voting now refuses while any eligible voter is
    # unregistered (audit fix), so provision v2 first.
    ok_p2, _res_p2 = wallet_service.provision_wallet(svc, election,
                                                     v2["id"])
    check("second voter provisioned before Start", ok_p2)

    print("== Website Sepolia vote (lazy service + on-chain commit) ==")
    ok_s, msg_s = es.start_election(election["id"])
    check("start_election moves Sepolia election to Voting", ok_s)
    import web3_service
    from services import voter_service
    es.set_web3_service(None)  # the website process starts with none
    orig_w3s = web3_service.Web3Service
    web3_service.Web3Service = lambda: svc
    try:
        got = es.get_web3_service()
    finally:
        web3_service.Web3Service = orig_w3s
    check("website lazily builds its Sepolia service", got is svc)
    ok_v, msg_v, extra_v = voter_service.cast_vote(
        v1["id"], "NA-101", election["id"], cid)
    check("website cast_vote commits on-chain", ok_v)
    contract = svc.get_contract(election["contract_address"])
    check("commitment recorded on-chain",
          contract.functions.hasCommitted(
              election["onchain_id"], w["address"], 0).call())

    # Missing admin key + a real RPC (which returns no accounts) must
    # produce a plain ".env" explanation, never "list index out of range".
    saved_key = os.environ.pop("VOTING_ADMIN_KEY", None)
    try:
        class _NoAccounts:
            class w3:
                class eth:
                    accounts = []
        try:
            es._owner_address(_NoAccounts())
            msg_oa = ""
        except RuntimeError as exc:
            msg_oa = str(exc)
    finally:
        if saved_key is not None:
            os.environ["VOTING_ADMIN_KEY"] = saved_key
    check("missing admin key explains the .env fix plainly",
          ".env" in msg_oa)
    # Funding balance check must tolerate a lagging RPC node: reads of
    # 0, 0, then a positive balance must end positive, not failed.
    class _LaggyEth:
        def __init__(self): self.calls = 0
        def get_balance(self, _addr):
            self.calls += 1
            return 0 if self.calls < 3 else 10**16
    class _LaggySvc:
        class w3:
            eth = _LaggyEth()
    check("lagging RPC balance read still finds the funding",
          wallet_service._balance_eventually(_LaggySvc(), "0x0",
                                             attempts=5, delay_s=0)
          == 10**16)
    # Create read-back must come from the tx event, not a lagging
    # counter: a stale lastElectionId (3) must not overwrite the id
    # the contract actually created (42).
    address2, _ = svc.deploy(svc.w3.eth.accounts[0])
    real_contract = svc.get_contract(address2)
    class _StaleFunctions:
        def __getattr__(self, name):
            if name == "lastElectionId":
                class _Stale:
                    def call(self): return 3
                return _Stale()
            return getattr(real_contract.functions, name)
    class _StaleContract:
        functions = _StaleFunctions()
        def __getattr__(self, name):
            return getattr(real_contract, name)
    class _StaleSvc:
        def __getattr__(self, name):
            if name == "get_contract":
                return lambda _addr: _StaleContract()
            return getattr(svc, name)
    ok_c, _msg_c, assigned_c, _tx_c = (
        es.create_sepolia_election_onchain(
            _StaleSvc(), "Stale Counter Test", 42, address2))
    check("create read-back uses the ElectionCreated event",
          ok_c and assigned_c == 42)
    # Creating while the previous election is still open must be a
    # plain refusal, not a wasted reverting transaction.
    ok_g, msg_g, _a, _t = es.create_sepolia_election_onchain(
        svc, "Blocked Create", 43, address2)
    check("create while previous open is refused plainly",
          not ok_g and "still open" in msg_g)
    info = es.chain_current_election(svc, address2)
    check("chain status reads the running election from the chain",
          info["exists"] and info["onchain_id"] == 42 and info["running"]
          and info["phase_name"] == "Setup")
    address3, _ = svc.deploy(svc.w3.eth.accounts[0])
    info_none = es.chain_current_election(svc, address3)
    check("chain status on a fresh contract shows no election",
          not info_none["exists"] and not info_none["running"])
    print(f"\nAll {len(PASSED)} fix checks passed.")


if __name__ == "__main__":
    run_tests()

"""Audit-5 (fifth audit) fix checks.

Written for the 2026-11-08 fix pass. Each section maps to one fix:

  A. Fix 1 - send_raw_transaction failures are CLASSIFIED:
     definite rejections (insufficient funds, nonce, rate limit,
     revert) raise DefiniteRejectionError and a vote commit that is
     definitively rejected lands as a plain "failed" row with the
     plain-language reason - never "sent_unconfirmed" with a
     phantom hash; the voter can then retry successfully.
  B. Fix 5 - a NADRA CNIC change MIGRATES the voter row (wallet +
     pending reveals preserved); a citizen deletion RETIRES the
     voter instead of deleting anything.
  C. Fixes 16/17 - one halqa implementation everywhere:
     'na-254' normalises to 'NA-254', 'Lahore' is rejected, PP-9 is
     a valid provincial halqa, PS-5/PK-5 behave identically in
     eligibility and halqa lookup, and candidate constituencies
     are validated against the ballot type.
  D. Fix 6 - provision_wallet refuses outside the Setup phase and
     moves no funds.
  E. Fixes 7+8 - Start Voting checks BOTH ballots of the shared
     on-chain election and FAILS CLOSED when the pre-check itself
     errors.
  F. Fix 9b - Reveal & Count refuses outside the Reveal phase and
     touches no rows.
  G. Fix 14 - PA turnout counts voters by their PROVINCIAL
     constituency.
  H. Fix 45 - strict DOB: impossible dates raise / are rejected,
     future DOBs are rejected, storage is zero-padded.
  I. Hygiene - NADRA search escapes LIKE wildcards; the login
     failure counter is per (CNIC, IP) and trips atomically; the
     wallet key store carries an encrypted check value so a wrong
     VOTING_KEY fails loudly.
  J. Fixes 10/11 - a 'pending' wallet is repaired in place and a
     'funding_failed' wallet keeps its address (top-up only).
  K. Fix 9a - a NADRA sync never changes the halqa of a voter who
     is already registered on-chain; the skip is logged.

Run from the project root:  python tests/test_audit5_fixes.py
Uses temporary databases and an in-memory EthereumTester chain.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VOTING_KEY"] = "audit5-fixes-test-secret-00000001"
os.environ["VOTING_ADMIN_KEY"] = "0x" + "00" * 31 + "01"
os.environ.pop("CNIC_HASH_KEY", None)

import config  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="audit5_fixes_")
config.NADRA_DB_PATH = os.path.join(_tmp, "test_nadra.db")
config.VOTING_DB_PATH = os.path.join(_tmp, "test_voting.db")
config.NADRA_PHOTOS_DIR = os.path.join(_tmp, "nadra_photos")
config.CNIC_HASH_KEY_PATH = os.path.join(_tmp, ".hash_key")

from database import init_db, nadra_db, voting_db  # noqa: E402
from services import election_service as es  # noqa: E402
from services import reveal_service, security_log  # noqa: E402
from services import voter_service as vs  # noqa: E402
from services import wallet_service  # noqa: E402
from web3_service import (DefiniteRejectionError, Web3Service,  # noqa: E402
                          classify_send_error)

wallet_service.KEYS_PATH = os.path.join(_tmp, "voter_keys.enc")

PASSED = []


def check(name, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}")
    PASSED.append(bool(condition))
    assert condition, name


def _election_by_title(title):
    return next(e for e in voting_db.get_elections()
                if e["title"] == title)


def _log_rows(event):
    return [r for r in security_log.get_entries(1000)
            if r["event"] == event]


def _voter_of(cnic):
    return voting_db.get_voter_by_cnic_hash(nadra_db.hash_cnic(cnic))


def _citizen_of(cnic):
    return nadra_db.get_citizen(cnic)


def _add_onchain(svc, election, name, party, symbol, const):
    ok_a, _m = voting_db.add_candidate(election["id"], name, party,
                                       symbol, const)
    assert ok_a, _m
    cid = voting_db.get_candidates(election["id"])[-1]["id"]
    ok_c, _m2, _t = es.add_candidate_onchain(
        svc, election, name, party, symbol, const,
        election["ballot_type"], candidate_id=cid, photo_ref="")
    assert ok_c, _m2
    return cid


FAHAD = "35202-0000023-5"
GHULAM = "35202-0000024-1"
SAKINA = "35202-0000025-2"
ISMAIL = "35202-0000027-3"
NOOR = "35202-0000028-4"
AYESHA = "35202-0000030-1"   # PA-only eligible (NA-262 + PB-13)


def section_a_classification():
    print("== A. Transaction error classification (fix 1) ==")
    check("insufficient funds is a definite rejection",
          classify_send_error(Exception(
              "insufficient funds for gas * price + value")) == "definite")
    check("nonce too low is a definite rejection",
          classify_send_error(Exception("nonce too low")) == "definite")
    check("replacement underpriced is a definite rejection",
          classify_send_error(Exception(
              "replacement transaction underpriced")) == "definite")
    check("RPC 429 rate limit is a definite rejection",
          classify_send_error(Exception(
              "429 Too Many Requests")) == "definite")
    check("execution reverted is a definite rejection",
          classify_send_error(Exception(
              "execution reverted: not voting phase")) == "definite")
    check("'already known' counts as broadcast",
          classify_send_error(Exception(
              "already known")) == "known")
    check("a read timeout is genuinely uncertain",
          classify_send_error(TimeoutError(
              "The read operation timed out")) == "uncertain")
    check("an unknown error stays uncertain (safe side)",
          classify_send_error(Exception(
              "something entirely unexpected")) == "uncertain")


def section_c_halqa_rules(na_e, pa_e):
    print("== C. Halqa rules, one implementation (fixes 16/17) ==")
    # NADRA-side validation + normalisation
    ok, _m = nadra_db.add_citizen(
        "35202-0000012-1", "Lower Case", "1990-01-01", "0300-0000002",
        "na-262", "pb-9")
    check("lowercase halqas are accepted by NADRA validation", ok)
    cit = _citizen_of("35202-0000012-1")
    check("'na-262' is stored normalised as 'NA-262'",
          cit["constituency"] == "NA-262")
    check("'pb-9' is stored normalised as 'PB-9'",
          cit["provincial_constituency"] == "PB-9")
    ok, _m = nadra_db.add_citizen(
        "35202-0000013-2", "Bad Halqa", "1990-01-01", "0300-0000003",
        "Lahore", "")
    check("'Lahore' as a national constituency is rejected", not ok)
    ok, _m = nadra_db.add_citizen(
        "35202-0000014-3", "Punjab Halqa", "1990-01-01",
        "0300-0000004", "NA-100", "pp-9")
    check("a PP-9 provincial halqa is accepted", ok)
    check("'pp-9' is stored normalised as 'PP-9'",
          _citizen_of("35202-0000014-3")["provincial_constituency"]
          == "PP-9")
    ok, _m = nadra_db.add_citizen(
        "35202-0000015-4", "Bad Prov", "1990-01-01", "0300-0000005",
        "NA-100", "XX-1")
    check("an unknown provincial prefix is rejected", not ok)

    # Eligibility and halqa lookup agree, incl. legacy prefixes
    class _Row(dict):
        def keys(self):
            return super().keys()
    for prov, expect in (("PP-9", True), ("PS-5", True),
                         ("PK-5", True), ("PB-13", True)):
        row = _Row(constituency="NA-100", provincial_constituency=prov)
        na_ok, pa_ok = wallet_service.ballot_eligibility(row)
        halqa = vs.halqa_for_ballot("NA-100", prov, "PA")
        check(f"{prov}: eligible for PA and halqa lookup agrees",
              pa_ok and halqa == prov and na_ok)
    check("no provincial halqa: not PA-eligible, NO-HALQA lookup",
          wallet_service.ballot_eligibility(
              _Row(constituency="NA-100",
                   provincial_constituency="")) == (True, False)
          and vs.halqa_for_ballot("NA-100", "", "PA") == "NO-HALQA")

    # Candidate constituency validated against the ballot type
    ok, _m = voting_db.add_candidate(pa_e["id"], "Wrong Ballot", "P",
                                     "Star", "NA-254")
    check("an NA halqa on a PA-ballot candidate is rejected", not ok)
    ok, _m = voting_db.add_candidate(na_e["id"], "Wrong Ballot", "P",
                                     "Star", "PB-13")
    check("a provincial halqa on an NA-ballot candidate is rejected",
          not ok)
    ok, _m = voting_db.add_candidate(pa_e["id"], "Case Test", "P",
                                     "Moon", "pb-13")
    check("a lowercase candidate halqa is accepted for its ballot", ok)
    cand = [c for c in voting_db.get_candidates(pa_e["id"])
            if c["name"] == "Case Test"][0]
    check("the candidate halqa is stored normalised",
          cand["constituency"] == "PB-13")
    # remove the probe candidate again (still in Setup, no chain add)
    voting_db.delete_candidate(cand["id"])


def section_h_dob():
    print("== H. Strict date-of-birth validation (fix 45) ==")
    ok, _m = nadra_db.add_citizen(
        "35202-0000017-1", "Bad Month", "2000-13-01", "0300-0000006",
        "NA-262", "")
    check("DOB 2000-13-01 is rejected by NADRA validation", not ok)
    ok, _m = nadra_db.add_citizen(
        "35202-0000018-2", "Future Born", "2999-01-01",
        "0300-0000007", "NA-262", "")
    check("a future DOB is rejected", not ok)
    ok, _m = nadra_db.add_citizen(
        "35202-0000019-3", "Unpadded", "2000-1-5", "0300-0000008",
        "NA-262", "")
    check("an unpadded DOB is accepted", ok)
    check("the DOB is stored zero-padded (YYYY-MM-DD)",
          _citizen_of("35202-0000019-3")["date_of_birth"]
          == "2000-01-05")
    raised = False
    try:
        vs._age_from_dob("2000-13-01")
    except ValueError:
        raised = True
    check("_age_from_dob raises on an impossible date", raised)


def section_i_hygiene(svc):
    print("== I. LIKE escaping, lockout accounting, key-store check ==")
    nadra_db.add_citizen("35202-0000021-1", "Percent % Sign",
                         "1990-01-01", "0300-0000009", "NA-262", "")
    nadra_db.add_citizen("35202-0000022-2", "Under_score Name",
                         "1990-01-01", "0300-0000010", "NA-262", "")
    hits = nadra_db.get_all_citizens("%")
    check("searching '%' finds only the literal-% citizen",
          len(hits) == 1 and hits[0]["full_name"] == "Percent % Sign")
    hits = nadra_db.get_all_citizens("_")
    check("searching '_' finds only the literal-_ citizen",
          len(hits) == 1
          and hits[0]["full_name"] == "Under_score Name")

    h = nadra_db.hash_cnic(FAHAD)
    voting_db.clear_login_failures(h)
    voting_db.clear_login_failures(h, scope="10.0.0.1")
    voting_db.clear_login_failures(h, scope="10.0.0.2")
    tripped = False
    for _ in range(4):
        tripped = voting_db.record_login_failure(h, scope="10.0.0.1")
    check("4 failures from one IP do not trip the lockout",
          not tripped
          and voting_db.login_lock_seconds(h, scope="10.0.0.1") == 0)
    tripped = voting_db.record_login_failure(h, scope="10.0.0.1")
    check("the 5th failure from the same IP trips the lockout",
          tripped
          and voting_db.login_lock_seconds(h, scope="10.0.0.1") > 0)
    check("a different IP is NOT locked by the first IP's failures",
          voting_db.login_lock_seconds(h, scope="10.0.0.2") == 0)
    check("the unscoped counter is untouched by scoped failures",
          voting_db.login_lock_seconds(h) == 0)
    voting_db.clear_login_failures(h, scope="10.0.0.1")
    check("clearing one (CNIC, IP) pair leaves the lockout gone",
          voting_db.login_lock_seconds(h, scope="10.0.0.1") == 0)

    wallet_service.store_voter_key(
        "0x0000000000000000000000000000000000000001", "0x" + "11" * 32)
    store = wallet_service._load_store()
    check("the key store carries the encrypted check value",
          wallet_service._STORE_CHECK_KEY in store)
    saved = os.environ["VOTING_KEY"]
    os.environ["VOTING_KEY"] = "a-different-long-passphrase-00000002"
    raised = False
    try:
        wallet_service._load_store()
    except RuntimeError:
        raised = True
    finally:
        os.environ["VOTING_KEY"] = saved
    check("a wrong VOTING_KEY fails loudly at store load", raised)


def section_j_wallet_repair(svc, na_e):
    print("== J. Pending / funding_failed wallet repair (fixes 10/11) ==")
    # Noor: simulate a crash mid-provision - wallet row 'pending'
    # with the key stored but no funding yet.
    noor = _voter_of(NOOR)
    account = svc.w3.eth.account.create()
    voting_db.upsert_wallet(noor["id"], account.address,
                            status="pending")
    wallet_service.store_voter_key(account.address, account.key.hex())
    ok, res = wallet_service.provision_wallet(svc, na_e, noor["id"])
    check("a 'pending' wallet is repaired, not skipped forever", ok)
    row = voting_db.get_wallet(noor["id"])
    check("the repaired wallet keeps its original address",
          row["address"] == account.address
          and row["status"] == "registered")

    # Ghulam: funding_failed must keep the same wallet (top-up only)
    ghulam = _voter_of(GHULAM)
    before = voting_db.get_wallet(ghulam["id"])["address"]
    voting_db.set_wallet_status(ghulam["id"], "funding_failed")
    ok, res = wallet_service.provision_wallet(svc, na_e, ghulam["id"])
    row = voting_db.get_wallet(ghulam["id"])
    check("a 'funding_failed' wallet is repaired in place",
          ok and row["address"] == before
          and row["status"] == "registered")


def section_e_start_guards(svc, na_e):
    print("== E. Start guards: both ballots + fail closed (7/8) ==")
    # Ayesha is eligible for the PA ballot only and unregistered:
    # starting via the NA record must still be blocked (fix 7).
    ok, msg = es.start_election(na_e["id"])
    check("Start is blocked by an unregistered PA-ballot voter",
          not ok and "not registered" in msg)
    check("the election stayed in Setup after the block",
          voting_db.get_election(na_e["id"])["status"] == "pending")

    ayesha = _voter_of(AYESHA)
    ok_p, res_p = wallet_service.provision_wallet(svc, na_e,
                                                  ayesha["id"])
    check("the PA-only voter provisions and registers", ok_p)

    # Fail closed: a pre-check exception aborts the start (fix 8).
    orig = es._unregistered_eligible_voters

    def _boom(_svc, _election):
        raise RuntimeError("simulated pre-check failure")

    es._unregistered_eligible_voters = _boom
    try:
        ok, msg = es.start_election(na_e["id"])
    finally:
        es._unregistered_eligible_voters = orig
    check("a pre-check failure aborts the start (fail closed)",
          not ok and "pre-check could not be completed" in msg)
    check("nothing was started by the failed pre-check",
          voting_db.get_election(na_e["id"])["status"] == "pending")

    ok, msg = es.start_election(na_e["id"])
    check("Start Voting succeeds once every ballot is registered", ok)


def section_a2_definite_rejection(svc, na_e, na_c):
    print("== A2. Definite rejection -> failed row, retry works ==")
    ghulam = _voter_of(GHULAM)
    orig_send = svc.send_transaction

    def rejecting_send(fn, from_addr, private_key=None):
        raise DefiniteRejectionError(
            "Transaction rejected by the node: insufficient funds "
            "for gas * price + value")

    svc.send_transaction = rejecting_send
    try:
        ok, msg, _x = vs.cast_vote(ghulam["id"], "NA-254",
                                   na_e["id"], na_c)
    finally:
        svc.send_transaction = orig_send
    check("a definitively rejected commit reports failure",
          not ok and "lacks Sepolia test ETH" in msg)
    row = voting_db.get_pending_reveal_row(na_e["id"], ghulam["id"],
                                           "NA")
    check("the row is 'failed', never 'sent_unconfirmed'",
          row["status"] == "failed")
    check("no phantom transaction hash was stored",
          not row["commit_tx_hash"])
    ok, msg, _x = vs.cast_vote(ghulam["id"], "NA-254", na_e["id"],
                               na_c)
    check("the voter can retry after a definite rejection", ok)
    row = voting_db.get_pending_reveal_row(na_e["id"], ghulam["id"],
                                           "NA")
    check("the retry committed with a real hash",
          row["status"] == "committed"
          and row["commit_tx_hash"].startswith("0x"))


def section_d_phase_guard(svc, na_e):
    print("== D. Provision phase guard (fix 6) ==")
    # The election is now in the Voting phase: provisioning a brand
    # new voter must be refused before any funds move.
    nadra_db.add_citizen("35202-0000032-1", "Late Voter",
                         "1990-01-01", "0300-0000011", "NA-254",
                         "")
    vs.sync_voters_from_nadra()
    late = _voter_of("35202-0000032-1")
    owner = svc.w3.eth.accounts[0]
    bal_before = svc.w3.eth.get_balance(owner)
    ok, res = wallet_service.provision_wallet(svc, na_e, late["id"])
    check("provisioning outside Setup is refused", not ok
          and "no longer in its Setup phase" in str(res))
    check("no wallet was created for the refused voter",
          voting_db.get_wallet(late["id"]) is None)
    check("no funds moved for the refused voter",
          svc.w3.eth.get_balance(owner) == bal_before)


def section_f_reveal_guard(svc, na_e, pa_e):
    print("== F. Reveal phase guard (fix 9b) ==")
    row = voting_db.get_pending_reveal_row(na_e["id"],
                                           _voter_of(GHULAM)["id"],
                                           "NA")
    summary = reveal_service.reveal_all(na_e["id"])
    check("Reveal & Count outside the Reveal phase is refused",
          "error" in summary and "Reveal phase" in summary["error"])
    row_after = voting_db.get_pending_reveal_row(
        na_e["id"], _voter_of(GHULAM)["id"], "NA")
    check("the refused reveal touched no rows",
          row_after["status"] == row["status"] == "committed")

    ok, _m = es.stop_election(na_e["id"])
    check("Stop succeeds (Reveal phase)", ok)
    summary = reveal_service.reveal_all(na_e["id"])
    check("Reveal & Count now reveals the committed NA vote",
          summary.get("revealed", 0) >= 1)
    summary = reveal_service.reveal_all(pa_e["id"])
    check("Reveal & Count reveals the committed PA vote",
          summary.get("revealed", 0) >= 1)


def section_g_pa_turnout(pa_e):
    print("== G. PA turnout counts the provincial halqa (fix 14) ==")
    stats = es.election_stats(pa_e["id"])
    # PB-13 voters: all twenty seed citizens (every one holds
    # PB-13 since the owner's 2026-11-08 order) + Ayesha
    # (NA-262/PB-13). Counting by the NA field instead (the old
    # bug) would find 0 - nobody's national halqa is PB-13.
    check("PA eligible counts voters by provincial constituency",
          stats["eligible"] == 21)
    check("PA total votes counts the revealed PA vote",
          stats["total_votes"] == 1)


def section_k_halqa_sync_guard():
    print("== K. Sync never rewrites a registered voter's halqa (9a) ==")
    ghulam_citizen = _citizen_of(GHULAM)
    ok, _m = nadra_db.update_citizen(
        ghulam_citizen["id"], GHULAM, ghulam_citizen["full_name"],
        ghulam_citizen["date_of_birth"],
        ghulam_citizen["mobile_number"], "NA-262", "PB-13")
    check("the NADRA halqa correction itself is accepted", ok)
    vs.sync_voters_from_nadra()
    row = _voter_of(GHULAM)
    check("the registered voter's halqa was NOT changed by sync",
          row["constituency"] == "NA-254")
    check("the skipped halqa change was security-logged",
          len(_log_rows("voter_sync_halqa_kept")) >= 1)


def section_b_cnic_migration(svc, pa_e, pa_c):
    print("== B. CNIC change migrates; deletion retires (fix 5) ==")
    sakina = _voter_of(SAKINA)
    wallet_before = voting_db.get_wallet(sakina["id"])
    reveal_before = voting_db.get_pending_reveal_row(
        pa_e["id"], sakina["id"], "PA")
    check("setup: Sakina holds a revealed PA vote",
          reveal_before is not None
          and reveal_before["status"] == "revealed")

    citizen = _citizen_of(SAKINA)
    new_cnic = "35202-0000026-9"
    ok, _m = nadra_db.update_citizen(
        citizen["id"], new_cnic, citizen["full_name"],
        citizen["date_of_birth"], citizen["mobile_number"],
        citizen["constituency"], citizen["provincial_constituency"])
    check("the CNIC change is accepted", ok)
    migrated = _voter_of(new_cnic)
    check("the voter row was re-keyed to the new CNIC (same row)",
          migrated is not None and migrated["id"] == sakina["id"])
    check("the old CNIC hash no longer resolves to a voter",
          _voter_of(SAKINA) is None)
    wallet_after = voting_db.get_wallet(sakina["id"])
    check("the wallet survived the CNIC change",
          wallet_after is not None
          and wallet_after["address"] == wallet_before["address"])
    reveal_after = voting_db.get_pending_reveal_row(
        pa_e["id"], sakina["id"], "PA")
    check("the pending_reveals history survived the CNIC change",
          reveal_after is not None
          and reveal_after["status"] == "revealed")

    # Deletion retires, never deletes
    ismail = _voter_of(ISMAIL)
    ismail_citizen = _citizen_of(ISMAIL)
    wallet_before = voting_db.get_wallet(ismail["id"])
    ok, _m = nadra_db.delete_citizen(ismail_citizen["id"])
    check("the citizen deletion is accepted", ok)
    row = voting_db.get_voter(ismail["id"])
    check("the voter row still exists after the citizen deletion",
          row is not None)
    check("the voter is marked retired",
          "retired" in row.keys() and row["retired"] == 1)
    check("the retired voter's wallet is preserved",
          voting_db.get_wallet(ismail["id"])["address"]
          == wallet_before["address"])
    check("retired voters disappear from the active voter list",
          all(v["id"] != ismail["id"]
              for v in voting_db.get_all_voters()))


def main():
    init_db.init_all()

    from web3.providers.eth_tester import EthereumTesterProvider
    svc = Web3Service(provider=EthereumTesterProvider())
    es.set_web3_service(svc)
    owner = svc.w3.eth.accounts[0]
    address, _tx = svc.deploy(owner)
    check("deployment for the audit-5 chain succeeds", bool(address))

    ok, _m = es.create_election("Audit5 Election", "NA", "sepolia",
                                1, address)
    assert ok, _m
    ok, _m = es.create_election("Audit5 Election (PA)", "PA",
                                "sepolia", 1, address)
    assert ok, _m
    na_e = _election_by_title("Audit5 Election")
    pa_e = _election_by_title("Audit5 Election (PA)")
    na_c = _add_onchain(svc, na_e, "NA Candidate", "Party A",
                        "Star", "NA-254")
    pa_c = _add_onchain(svc, pa_e, "PA Candidate", "Party B",
                        "Moon", "PB-13")

    section_a_classification()
    section_c_halqa_rules(na_e, pa_e)
    section_h_dob()
    section_i_hygiene(svc)

    # Ayesha exists in NADRA before the sync so Start can be blocked
    # by her PA eligibility later; she is NOT provisioned yet.
    nadra_db.add_citizen(AYESHA, "Ayesha Khan", "1995-05-05",
                         "0300-0000024", "NA-262", "PB-13")
    vs.sync_voters_from_nadra()

    # Provision EVERY synced voter except Ayesha: all seed
    # citizens now hold NA-254 + PB-13 (owner's order,
    # 2026-11-08), so every one of them is eligible for both
    # ballots and the Start pre-check in section E can only pass
    # once all are registered. Ayesha stays unregistered on
    # purpose - section E's block case depends on exactly one
    # eligible-but-unregistered voter. (Ghulam and Noor are
    # registered here too; section J then re-runs them through
    # its wallet-repair scenarios.)
    ayesha_id = _voter_of(AYESHA)["id"]
    for v in voting_db.get_all_voters():
        if v["id"] == ayesha_id:
            continue
        ok_p, res_p = wallet_service.provision_wallet(svc, na_e,
                                                      v["id"])
        assert ok_p, res_p
    section_j_wallet_repair(svc, na_e)

    section_e_start_guards(svc, na_e)

    # Sakina casts the PA vote used by the turnout + migration checks
    sakina = _voter_of(SAKINA)
    ok, msg, _x = vs.cast_vote(sakina["id"], "PB-13", pa_e["id"],
                               pa_c)
    check("Sakina's PA vote commits", ok)

    section_a2_definite_rejection(svc, na_e, na_c)
    section_d_phase_guard(svc, na_e)
    section_f_reveal_guard(svc, na_e, pa_e)
    section_g_pa_turnout(pa_e)
    section_k_halqa_sync_guard()
    section_b_cnic_migration(svc, pa_e, pa_c)

    print(f"\n{sum(PASSED)}/{len(PASSED)} audit-5 checks passed.")
    assert all(PASSED)


if __name__ == "__main__":
    main()

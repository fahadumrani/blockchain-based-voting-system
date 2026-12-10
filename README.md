# Blockchain-Based Voting System

A final-year academic project: a Sepolia (Ethereum testnet) commit–reveal
voting system with three applications — a simulated NADRA registry desktop
app, an Admin desktop app, and a Flask voter website with live-camera face
verification login. Elections, ballots, and results are recorded on-chain;
the operative VotingContract on Sepolia is
`0x09eA7281f8e827CD66823797A312baF54BFbE7b0`.

> **Privacy and safety note:** The NADRA registry in this project is
> **simulated** for demonstration. This repository contains **no real
> citizen data and no secrets**: all demo citizens, CNIC numbers, and phone
> numbers in the seed data and tests are synthetic placeholders, databases
> and photos are excluded, and private keys are read only from a local
> `.env` file (see `.env.example`) that is never committed.

---

﻿# Blockchain-Based Voting System

A complete blockchain-based electronic voting
system for Pakistan-style NA/PA ballots. It is **blockchain-only**: every
election runs on the real Solidity `VotingContract` on Ethereum Sepolia
(chain `11155111`) via **commit–reveal**; receipts carry the real
transaction hash with an Etherscan link, and results are read from the
deployed contract and shown only after the admin publishes them.

(The earlier V1 offline "Local Demo Mode" was **removed on 2026-10-31**
from every user interface, and its code - the local ledger engine,
local vote paths and the password login helpers - was **deleted
entirely in the 2026-11-02 audit fix pass**. Elections are Sepolia-only
and there is no mode choice anywhere in the apps.)

## ⚠️ What this is (and is NOT) — read first

- **Commit–reveal hides the vote only during the commit phase.** After the
  reveal phase, the wallet address and the chosen candidate are **public**
  on Sepolia. This system does **not** provide permanent ballot secrecy.
- This is an **final-year academic project, not a production-grade election
  system**. Do not use it for a real national election without substantial
  independent security review.
- Custodial voter wallets live on **this** laptop. Anyone with direct
  access to this computer, the database files, or the `VOTING_KEY` /
  `VOTING_ADMIN_KEY` environment values can tamper with local data. The
  blockchain makes on-chain state tamper-evident, but nothing here can
  protect a compromised laptop.
- Free Sepolia test ETH has **no value**. All CNICs, names and phone
  numbers in the demo databases are **fake**. Never use real citizen data.
- There are **no passwords anywhere** in the system. CNICs are stored
  only as **keyed HMAC-SHA256 hashes** in `voting.db` (an unsalted hash
  of the small CNIC space could be brute-forced; a keyed one cannot),
  private keys are encrypted at rest, and every login - website and
  both desktop apps - is by **face recognition only**.

## The three applications (unchanged separation)

| App | How to start | Login (demo) | Responsibilities |
|---|---|---|---|
| **Voter Website** (Flask) | `RUN-PROJECT.bat` → http://127.0.0.1:5000 | CNIC + live face (no registration) | NA+PA ballots, receipts, published results |
| **Admin Desktop** (Tkinter, V2) | `START-ADMIN.bat` | officer face only | Elections, candidates, phases, **Blockchain Controls**, **Reveal & Count**, **Security & Log**, results |
| **NADRA Desktop** (Tkinter) | `START-NADRA.bat` | officer face only (enrollment happens here, once) | Citizen records only: add / view / search / edit / delete (incl. photo) |

Separation rules enforced by design:

- The **website never creates NADRA records**. A citizen must already
  exist in `nadra.db` (only the NADRA desktop app can add/edit citizens).
  The website performs **read-only** verification against `nadra.db`.
- The **Admin app has no NADRA screens** and **no way to edit, delete or
  override accepted votes** — on-chain commitments/reveals cannot be
  altered through the interface, and the authoritative tally comes from
  the contract, not from a local override.
- The **NADRA app has no election, candidate or voting controls** and
  cannot see votes or results.
- Voters never connect to the databases directly; everything goes through
  the Flask backend services.

## Requirements

- Windows 10/11 with **Python 3.10+** (tested on 3.13).
  Python is installed by the user; every application then
  installs its own missing libraries automatically on its
  first start, so a fresh computer needs no manual pip step.
  To install every library at once instead, run
  `install_libraries.bat`.
- `pip install -r requirements.txt` → Flask, Web3.py, py-solc-x,
  cryptography (all free/open-source)
- **Internet is required** (the blockchain is online), but **Rs. 0**:
  no paid services, no mainnet ETH, no paid hosting/APIs.
## Quick start

```text
0. Run "checking_system.bat" first: it verifies Python and
   every required library and reports whether this computer
   is ready to run the project. Python itself is installed
   by the user; each application installs its own missing
   libraries automatically when it starts.
1. pip install -r requirements.txt   (+ deepface opencv-python pillow
                                      for the face login)
2. Copy .env.example to .env and fill in your Sepolia settings.
3. Start the NADRA app -> sign in BY FACE; citizens are managed
   here. A fresh copy ships with an EMPTY NADRA database:
   the first launch is the one-time officer enrolment, and
   citizen records are added afterwards.
4. Start the Admin app  -> sign in BY FACE; run the voter sync
   (creates the voter accounts from the NADRA records), then
   Provision (creates and funds the custodial wallets and
   registers them on-chain), create the (Sepolia) election, add
   candidates, Start.

First-run order on ANY new machine or fresh copy - NADRA app ->
Admin voter sync -> Provision - is not optional: voter accounts
and wallets are always created under THIS installation's own keys
(the CNIC hash key in data/.hash_key and the VOTING_KEY), so the
delivered copy deliberately ships with the voters, wallets and
pending-reveal tables EMPTY. Sync + Provision is what populates
them, under your own keys, on your own machine.
5. Start the voter website (app.py) -> the voter enters their CNIC
   and logs in BY FACE; no registration, no password.
6. Admin: Stop -> Reveal & Count -> Finalize -> Publish Results.
```

## Sepolia Mode — full manual setup (Rs. 0)

These steps are **manual by necessity** (wallet keys and faucet clicks
cannot be automated safely):

### Step 1 — Install dependencies

```bat
pip install -r requirements.txt
```

The first contract compilation auto-downloads a solc compiler via
py-solc-x (one-time internet access).

### Step 2 — Create the Admin wallet and fund it with FREE test ETH

1. Generate a throwaway wallet (this is the **contract owner/Admin**):
   ```bat
   python -c "from web3 import Web3; a=Web3().eth.account.create(); print(a.address); print(a.key.hex())"
   ```
2. Fund it with **free Sepolia ETH** from a legitimate faucet:
   - https://sepolia-faucet.pk910.de/ (PoW faucet — works reliably)
   - https://www.alchemy.com/faucets/ethereum/sepolia
   - https://faucets.chain.link/sepolia
3. Record the private key. **Test ETH only — never real ETH.**

### Step 3 — Create the local `.env` file (never commit it)

```bat
copy .env.example .env
notepad .env
```

Fill in (see `.env.example` for placeholders and safety notes):

| Variable | Purpose |
|---|---|
| `SEPOLIA_RPC_URL` | Free RPC endpoint (default `https://sepolia.drpc.org`; alternatives: `https://rpc.sepolia.org`, `https://ethereum-sepolia.publicnode.com`) |
| `VOTING_ADMIN_KEY` | Admin wallet private key (`0x…`) — contract owner; funds voter wallets |
| `VOTING_KEY` | 32+ char secret used to **encrypt voter private keys and pending-reveal secrets at rest** (Fernet/AES via `cryptography`) |

Never put these values in source code, git, logs or browser JS. Real
environment variables always override `.env` values.

### Step 4 — Compile and deploy the contract

```bat
DEPLOY-CONTRACT.bat
:: or manually:
python scripts/compile_contract.py
python scripts/deploy_contract.py
```

The script validates chain id `11155111`, checks the Admin balance,
deploys, prints the **contract address** and an Etherscan link, and saves
`scripts/artifacts/deployment.json`.

### Step 5 — Run a Sepolia election (Admin app)

1. `START-ADMIN.bat` → log in with the officer's face.
2. **Blockchain Controls tab** → click **Connect** (validates chain id
   `11155111`).
3. Paste the deployed **Contract Addr** and an **Onchain ID** (e.g. `1`),
   then create the election from the **Elections** tab. To run the PA
   ballot, create a second record with the SAME Onchain ID and the PA
   ballot type: it **attaches** to the same on-chain election (the NA
   and PA records are two ballots of ONE election, not two elections).
4. **Provision Wallets for Voters** — for each registered voter the Admin
   confirms; the backend creates a custodial wallet, **estimates gas,
   checks the Admin balance, funds the voter wallet with free test ETH,
   verifies the funding tx**, and registers the wallet + constituency on
   the contract. Insufficient Admin balance ⇒ the wallet is **not** marked
   ready and the failure is written to **Security & Log**.
5. **Start Voting** → contract phase `Voting` (candidate list locked).
6. Voters vote on the website (see below). Each vote is a real commitment
   transaction from the voter's own wallet.
7. **Stop → Reveal** phase, then **Reveal & Count** tab → *Run Reveal &
   Count*: every pending commitment is revealed by the **voter's own
   wallet**; the contract re-verifies the commitment, candidate assembly
   type and constituency; valid reveals are counted **exactly once**
   (safe to re-run; failures are reported, never silently skipped).
8. **Finalize → Closed**, then read contract-backed results from
   **Results & Ledger** and publish them to the website.

## Demonstrating Sepolia Mode end-to-end (exhibition script)

```text
1. START-NADRA.bat  -> make sure demo citizens exist (e.g. 35202-0000004-1)
2. DEPLOY-CONTRACT.bat -> note the contract address
3. START-ADMIN.bat  -> Blockchain tab: Connect -> paste Contract Addr +
   Onchain ID -> Elections tab: create election (Mode=Sepolia)
   -> Candidates tab: add candidates -> Blockchain tab: Start Voting
4. RUN-PROJECT.bat -> website: login (CNIC + live face; there is no
   registration) -> ballot -> vote -> REAL transaction hash + receipt
5. Admin: Stop -> Reveal, then Reveal & Count -> Run Reveal & Count
6. Admin: Finalize -> Closed, then Show Results (contract-backed)
7. Show the Security & Log tab: Website + Blockchain events with tx hashes
```

## Manual steps that require YOUR action (checklist)

1. `pip install -r requirements.txt`
2. Create `.env` from `.env.example`; generate the Admin wallet
   (`VOTING_ADMIN_KEY`) and the 32+ char `VOTING_KEY`; set
   `SEPOLIA_RPC_URL` if the default free endpoint is rate-limited.
3. Obtain **free Sepolia test ETH** from a faucet for the Admin wallet.
4. Run `DEPLOY-CONTRACT.bat` (needs internet once for the compiler).
5. In the Admin **Blockchain** tab: **Connect**, paste the contract
   address + onchain id, create the Sepolia election.
6. Run `python scripts/compile_contract.py` after any `.sol` edit.

If the free RPC, the faucet, or test ETH are unavailable, Sepolia Mode
will clearly fail with a logged, plain-language error — the project never
pretends an unfunded wallet can transact. (A mobile hotspot is the
practical backup connection for the exhibition.)
## Testing — what was actually run (evidence, not claims)

| Suite | Command | Where it runs | Result at delivery |
|---|---|---|---|
| Full automated battery — 20 suites plus a pytest regression test covering the complete election cycle, the on-chain dual ballot, face login, NADRA features, the Admin guide, health check, publish gate, candidate photos/symbols, the hosting hardening and the audit-3 / audit-4 / audit-5 recovery checks | `python tests/test_*.py` | Local (temp DBs + in-memory chain) | **587/587 PASS** (2026-11-08) |
| **Contract tests on an in-memory EVM** (deployment, phases, candidate lock, commit/reveal rules, Python↔Solidity hash parity, duplicate/wrong-nonce/wrong-candidate/wrong-constituency rejection, count-once, results, close) | `python tests/test_sepolia.py` | **Mocked/local EVM** (EthereumTesterProvider + py-evm) | **25/25 PASS** |
| **Dual-ballot on-chain journey** (one election, NA+PA records attached, both ballots committed + revealed by one voter, per-ballot counts checked separately, wrong-halqa reveals revert, NA-only voter cannot commit PA, Finalize blocked while unrevealed) | `python tests/test_dual_ballot_onchain.py` | **Mocked/local EVM** through the real service layer | **38/38 PASS** |
| **Audit-3 recovery checks** (commit-timeout recovery with NO second transaction and no secret overwrite, failed-reveal retry counted exactly once, duplicate-reveal safety, CSRF rejection logged with hash only, constituency on-chain re-sync inside Setup + refusal after Start, failed deployment never reported as success, PA ballot heading shows the PA halqa, guarded officer photo recovery) | `python tests/test_audit3_fixes.py` | **Mocked/local EVM** + Flask test client + temp DBs | **63/63 PASS** |
| **Audit-4 final-pass checks** (commit hash known BEFORE broadcast - a lost broadcast response reconciles to committed with NO second transaction, 'reveal_failed' as its own status: reverted commits neither retried nor blocking Finalize, officer recovery code set at enrollment and required for recovery (legacy CNIC-only recovery works once, then a code must be set), halqa drift check fails CLOSED, shipped candidate records carry real photo/symbol images, hash-key rotation re-sync updates voters in place with NO duplicates) | `python tests/test_audit4_fixes.py` | **Mocked/local EVM** + Flask test client + temp DBs | **73/73 PASS** |
| Admin app headless boot + all tabs + callbacks | smoke script | local | PASS (all widgets present) |
| NADRA app boot | smoke script | local | PASS |
| Website journey via Flask test client (face login → ballot → vote → receipt → duplicate rejected → results after close) | `python tests/test_full_cycle.py` | local | PASS |

**Honest status vs. real Sepolia:** live Sepolia elections DID run on
2026-10-31 on the previous contract
(`0x1e8B3c2BaF0776A02196704B8c3f802C05001648`, elections 8 and 9 -
election 9 was counted end to end). That contract carried the
dual-ballot defect found by the 2026-11-02 audit (a PA reveal could
never succeed), so it was replaced: the fixed contract was deployed
on 2026-11-02 (see "Audit fix pass" below) and a complete live
dual-ballot election - both ballots committed, revealed and counted
separately - was executed on it the same day. The battery above runs
on a local EVM; the live run is the on-chain proof, and both are
reported as what they are.

The final shipped deployment is a fresh instance of the same
verified contract code, deployed on 2026-11-02 at
`0x09eA7281f8e827CD66823797A312baF54BFbE7b0`
(deploy tx `0x2424964e5f985d51c73b1d53d3875c4c764d64bebaadf5d663efb56f763e33dd`).
It starts empty: no elections and no registered voters. The shipped
databases are likewise empty, so the first run is a clean
installation: officer enrolment, citizen records, voter
provisioning, then the first election.

### Audit fix pass — live proof (2026-11-02)

Proof contract: `0x57c201976F8BCDa674d3d4290dC5A676F9940b8F`
(deploy tx `0x151a21a1d2e254fa000c4a80ccad5869e74ecd2972cae3e13708626181d3a0db`).
One live dual-ballot election (on-chain id 1) was run end to end on
it through the project's own services: create
(`0x6480358d35feb9a778a251e73a2c53fcbec7d35eabc2a348b9184c9abd48070a`),
PA record attached (no second create), candidates added on-chain
(NA `0xf463e5247cacf00f791241a7a85095c255c8b3e082211a5b7a754143becb951d`,
PA `0x74da20d266a3d49f56c2631268c7539d2f523c7d054339c723a15b065d81e427`),
five NA-254/PB-13 voters provisioned and registered (the contract
stores NA-254 for ballot 0 and PB-13 for ballot 1, plus the keyed
CNIC hash), Start Voting
(`0x671b7442de76f76bddee9ef4a3ebccbe9c766a251c33df54e45f5ef6329971a6`),
one voter committed BOTH ballots (NA
`0x8009c4adbd625852371b7324143f0400ce51fb736a38e77b1a0011db72a3c18f`,
PA `0x6a14dc72c495a823424562b328ccf5afee3a8a88845f854291c66cd89b3a8f07`),
Stop -> Reveal
(`0x392c261aa3d31a0b251d7df5c4be2d23c2062cea0ba84c97a9643008ff183725`),
both ballots revealed (NA
`0xb780276ac0928fb04a610387a546ff8f85f590ddb5db553426eba828b52376ee`,
PA `0x90a9eece497dc1263ab7d29cffebc3be956eddf36bed933e1b0a538cc5959bfc`),
Finalize -> Closed
(`0x7cb61fd524f54d7280ecc2522fb7ffd153f2bb406099c94fcefe4dad5ef5d31e`),
results published. On-chain counts read back separately: **NA = 1,
PA = 1** - the PA count that was impossible on the old contract.

Note on moving databases between machines: CNIC hashes are keyed by
the machine-local `data/.hash_key`. If `voting.db` is moved without
that file, run the Admin NADRA sync once on the new machine so voter
accounts are recreated under its key (the NADRA records themselves
are unaffected).

## Security & Log (V2)

Persistent `security_log` table (survives restarts), viewable in the
Admin **Security & Log** tab with a Website/Blockchain/Admin/NADRA
filter. The log is **append-only at the database level**: SQLite
triggers reject every UPDATE and DELETE. Every website login event
also records the voter's keyed CNIC hash (never the raw CNIC), so one
CNIC's attempts can be audited end to end:

- **Website events:** invalid-CNIC attempts, failed logins, underage
  attempts, closed-election vote attempts, duplicate-vote attempts,
  server errors.
- **Blockchain events:** connect failures, wrong chain/contract,
  transaction failures & contract reverts, duplicate-commit rejections,
  invalid reveals, RPC failures, insufficient Admin/voter test ETH,
  incomplete reveal/finalization attempts (each with tx hash when
  available).
- **Never logged:** private keys, passwords, OTP secrets, raw CNICs,
  nonces, unrevealed candidate selections.

## Accepted architectural limitations (be honest in viva)

These are properties of the chosen design, accepted deliberately -
not defects awaiting a patch. Stating them plainly is part of this
project's honesty standard.

1. **Custodial wallets.** Voter private keys and the encrypted
   reveal secrets are held on the Admin-side machine (the keys
   under the `VOTING_KEY` passphrase). The Admin interface NEVER
   displays a voter-to-choice mapping - but this design does not
   make such a mapping cryptographically impossible for someone
   who controls that machine. The operator is a trusted party in
   this model.
2. **A public blockchain is public.** The contract's `Revealed`
   event and its result getters can be read by anyone on Sepolia
   at any time; after the Reveal phase the wallet-to-candidate
   mapping is public on chain, so commit–reveal here is not
   permanent ballot secrecy. The website's Publish control governs
   what the WEBSITE shows - it cannot and does not hide on-chain
   data.
3. **The Finalize override is deliberate.** Finalize is blocked by
   default while committed votes remain unrevealed, and proceeds
   only after the Admin explicitly confirms past a warning naming
   those votes. Removing the override entirely would let a single
   voter who never reveals deadlock the election forever.
4. One wallet per voter per ballot is enforced, but **coercion during the
   voting window** and vote-selling after reveal are not solved here.
5. The owner (Admin key) can register voters, move phases and must fund
   wallets — centralization risks remain.
6. Free public RPCs can rate-limit or go down; the apps surface this as
   "unverified/unavailable" rather than inventing results.
7. The website's "live" photo arrives as a base64 image from the login
   page's camera script: **a server cannot cryptographically prove
   that a submitted base64 frame was captured by a live camera**
   rather than produced from a stored image. The page offers no file
   upload and the server accepts no file upload, but a determined
   attacker who can call the endpoint directly could submit a stored
   face image; the face MATCH is real, the liveness of the capture is
   not provable at this layer.
## Project structure (V2)

```text
block chain based voting project/
├── app.py                    # Flask voter website (routes; voter-facing only)
├── admin_desktop.py          # Admin Tkinter app V2 (6 tabs incl. blockchain)
├── nadra_desktop.py          # NADRA Chief Executive Tkinter app
├── config.py                 # settings + safe .env loader (no secrets committed)
├── web3_service.py           # reusable Web3.py integration (Sepolia)
├── requirements.txt
├── RUN-PROJECT.bat           # voter website
├── START-ADMIN.bat           # Admin desktop app
├── START-NADRA.bat           # NADRA desktop app
├── DEPLOY-CONTRACT.bat       # compile + deploy contract to Sepolia
├── .env.example              # placeholder-only config template
├── README.md
├── contracts/VotingContract.sol       # Solidity commit-reveal contract
├── scripts/compile_contract.py        # reproducible solc compilation
├── scripts/deploy_contract.py         # Sepolia deployment (signed raw tx)
├── scripts/artifacts/                 # compiled ABI + bytecode (+deployment.json)
├── database/  nadra_db.py, voting_db.py, init_db.py   # two separate DBs + safe migration
├── services/  voter_service.py, election_service.py, results_service.py,
│              wallet_service.py, reveal_service.py, security_log.py
├── templates/ + static/       # voter-facing website (theme unchanged)
├── data/                      # nadra.db, voting.db, voter_keys.enc (auto-created)
├── backups/                   # dated backups (never modified after creation)
└── tests/                     # 20 suites + 1 pytest test incl. test_sepolia.py + test_dual_ballot_onchain.py + test_audit5_fixes.py
```

## One-line file guide (for the viva)

- **app.py** — Flask voter website routes (face login/ballots/vote/receipt/results), voter-only.
- **admin_desktop.py** — Admin Tkinter app V2: Elections, Candidates, Results & Ledger, Blockchain Controls, Reveal & Count, Security & Log.
- **nadra_desktop.py** — NADRA Chief Executive app; citizen CRUD only, no election access.
- **config.py** — central settings (DB paths, logins, ports, RPC) + safe `.env` loader.
- **web3_service.py** — Web3.py integration: connection, chain-id validation, contract handle, commitment hashing (keccak256 typed encoding), signed transactions, receipts, funding, results.
- **contracts/VotingContract.sol** — Solidity contract: Setup→Voting→Reveal→Closed phases, candidate lock, voter eligibility, commit–reveal voting, authoritative on-chain tally.
- **scripts/compile_contract.py** — compiles the contract into `scripts/artifacts/VotingContract.json` (ABI + bytecode).
- **scripts/deploy_contract.py** — deploys to Sepolia with the Admin key and saves `deployment.json`.
- **database/nadra_db.py** — `nadra.db` schema/queries (citizens; website access is read-only).
- **database/voting_db.py** — `voting.db` schema (voters, elections, candidates, **security_log (append-only, trigger-enforced), wallets, pending_reveals** - the chosen candidate exists only inside the encrypted reveal blob) + safe migrations.
- **database/init_db.py** — repeatable, non-destructive DB initialization + fake demo seeds.
- **services/voter_service.py** — NADRA sync, CNIC + face login, constituency rules; casts on-chain commitments (the reveal secret is stored encrypted BEFORE the commit transaction is sent).
- **services/election_service.py** — election lifecycle (incl. the NA/PA attach model), Sepolia phase transitions for BOTH paired records, the Finalize unrevealed-votes guard, contract verification, stats.
- **services/results_service.py** — results read from the contract; visible on the website only after the election is closed AND the admin has published them.
- **services/wallet_service.py** — custodial voter wallets: Fernet-encrypted key store, gas estimation, Admin-funded provisioning, on-chain registration.
- **services/reveal_service.py** — Admin-side Reveal & Count orchestration (decrypts pending reveals server-side, voter wallet signs, safe re-runs).
- **services/security_log.py** — unified persistent Website/Blockchain event log (secrets never logged).
- **templates/**, **static/** — voter website UI (theme unchanged from V1).
- **tests/** — 20 suites plus a pytest regression test: voter service, contract/EVM, the on-chain dual-ballot journey, full cycle, face logins, Admin guide, fixes, hardening, health, publish gate, candidate photos/symbols, NADRA features, audit-3, audit-4 and audit-5 fix checks.
- **.env.example** — placeholder-only template for secrets (`.env` itself is never committed).
- **DEPLOY-CONTRACT.bat / RUN-PROJECT.bat / START-ADMIN.bat / START-NADRA.bat** — Windows launchers (deploy, website, admin, NADRA).
## Feature status table

| Feature | Status |
|---|---|
| Three separate apps (website / Admin / NADRA) | ✅ Done |
| Two separate SQLite DBs + safe migrations | ✅ Done |
| CNIC verification, age ≥ 18, NADRA read-only | ✅ Done |
| NA/PA ballots, constituency restriction, one vote per ballot type | ✅ Done |
| Local Demo Mode | ❌ Removed 2026-10-31 (Sepolia-only by design) |
| Solidity commit-reveal contract (source + compiled artifact) | ✅ Done |
| EVM-mocked contract test suite (25 checks) + dual-ballot on-chain journey (38 checks) | ✅ Done |
| Reproducible compile + deploy scripts (signed Sepolia tx) | ✅ Done (deployment itself needs your .env + faucet ETH) |
| Custodial voter wallets: encrypted keys, gas estimate, Admin funding, on-chain registration | ✅ Implemented (live run needs your .env + test ETH) |
| Real Sepolia commit/reveal txs, receipts, Etherscan links | ✅ Done — executed live |
| Reveal & Count (safe re-run, failure reporting) | ✅ Done — executed live |
| Contract-backed results + publishing | ✅ Implemented (reads live contract when configured) |
| Persistent Security & Log (Website + Blockchain) | ✅ Done |
| Sepolia-only elections (no local mode anywhere) | ✅ Done |
| Real Sepolia end-to-end run with live receipts | ✅ Done — a complete election was created, voted in, revealed, counted and closed live on Sepolia (2026-10-31) |
| SMS OTP, second OTP step, contract audits, multi-node, remote deployment | ⬜ Not implemented (SMS OTP dropped by the owner) |
| Per-ballot constituency in the contract (NA and PA halqas stored and checked separately) | ✅ Done — 2026-11-02 audit fix (the old contract could never count a PA vote) |
| NA+PA as two ballots of ONE on-chain election (attach model) | ✅ Done — 2026-11-02 |
| Append-only Security & Log (DB triggers), keyed HMAC CNIC hashes, candidate edit/remove on-chain sync, Finalize unrevealed-votes guard | ✅ Done — 2026-11-02 |

## Not implemented / simulated (explicit list)

- No SMS/OTP (the owner dropped it entirely), no second OTP step, no
  production smart-contract audits, no multi-node chain, no remote
  deployment, no production key management (HSM/KMS).
- Voter privacy after reveal is **not** guaranteed (see honesty note).
- Face verification, NOTA, QR slips, complaints and observer roles were
  explicitly out of scope and remain excluded.

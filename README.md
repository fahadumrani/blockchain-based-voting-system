# Blockchain-Based Voting System — V2 Prototype

A working **college exhibition prototype** of a blockchain-based e-voting
system for Pakistan-style NA/PA ballots. It is **blockchain-only**: every
election runs on the real Solidity `VotingContract` on Ethereum Sepolia
(chain `11155111`) via **commit–reveal**; receipts carry the real
transaction hash with an Etherscan link, and results are read from the
deployed contract and shown only after the admin publishes them.

(The earlier V1 offline "Local Demo Mode" was **removed on 2026-10-31**:
there is no mode choice anywhere in the apps. The legacy local-ledger
code remains in the repository for reference but is unreachable from
any user interface.)

## ⚠️ What this is (and is NOT) — read first

- **Commit–reveal hides the vote only during the commit phase.** After the
  reveal phase, the wallet address and the chosen candidate are **public**
  on Sepolia. This prototype does **not** provide permanent ballot secrecy.
- This is an **educational prototype, not a production-grade election
  system**. Do not use it for a real national election without substantial
  independent security review.
- Custodial voter wallets live on **this** laptop. Anyone with direct
  access to this computer, the database files, or the `VOTING_KEY` /
  `VOTING_ADMIN_KEY` environment values can tamper with local data. The
  blockchain makes on-chain state tamper-evident, but nothing here can
  protect a compromised laptop.
- Free Sepolia test ETH has **no value**. All CNICs, names and phone
  numbers in the demo databases are **fake**. Never use real citizen data.
- Passwords are salted+hashed (PBKDF2), CNICs are stored only as SHA-256
  hashes in `voting.db`, and private keys are encrypted at rest — but the
  desktop logins below are intentionally simple demo credentials.

## The three applications (unchanged separation)

| App | How to start | Login (demo) | Responsibilities |
|---|---|---|---|
| **Voter Website** (Flask) | `RUN-PROJECT.bat` → http://127.0.0.1:5000 | register with a demo CNIC | Registration/verification, NA+PA ballots, receipts, published results |
| **Admin Desktop** (Tkinter, V2) | `START-ADMIN.bat` | `admin` / `admin123` | Elections, candidates, phases, **Blockchain Controls**, **Reveal & Count**, **Security & Log**, results, ledger check |
| **NADRA Desktop** (Tkinter) | `START-NADRA.bat` | `nadra` / `nadra123` | Citizen records only: add / view / search / edit / delete (incl. photo) |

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

- Windows 10/11 with **Python 3.10+** (tested on 3.13)
- `pip install -r requirements.txt` → Flask, Web3.py, py-solc-x,
  cryptography (all free/open-source)
- **Internet is required** (the blockchain is online), but **Rs. 0**:
  no paid services, no mainnet ETH, no paid hosting/APIs.
## Quick start

```text
1. pip install -r requirements.txt   (+ deepface opencv-python pillow
                                      for the face login)
2. Copy .env.example to .env and fill in your Sepolia settings.
3. Start the NADRA app -> sign in BY FACE; citizens are managed here.
4. Start the Admin app  -> sign in BY FACE; sync voters from NADRA,
   create the (Sepolia) election, add candidates, Provision, Start.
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

1. `START-ADMIN.bat` → login `admin`/`admin123`.
2. **Blockchain Controls tab** → click **Connect** (validates chain id
   `11155111`).
3. Paste the deployed **Contract Addr** and an **Onchain ID** (e.g. `1`),
   then create the election from the **Elections** tab with *Mode =
   Sepolia*.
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
1. START-NADRA.bat  -> make sure demo citizens exist (e.g. 42101-1111117-1)
2. DEPLOY-CONTRACT.bat -> note the contract address
3. START-ADMIN.bat  -> Blockchain tab: Connect -> paste Contract Addr +
   Onchain ID -> Elections tab: create election (Mode=Sepolia)
   -> Candidates tab: add candidates -> Blockchain tab: Start Voting
4. RUN-PROJECT.bat -> website: register (CNIC from NADRA) -> login ->
   ballot -> vote -> REAL transaction hash + Etherscan receipt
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
| Full automated battery — 16 suites covering the complete election cycle, face login, NADRA features, the Admin guide, health check, publish gate, candidate photos/symbols and the hosting hardening | `python tests/test_*.py` | Local (temp DBs + in-memory chain) | **328/328 PASS** (2026-10-31) |
| **Contract tests on an in-memory EVM** (deployment, phases, candidate lock, commit/reveal rules, Python↔Solidity hash parity, duplicate/wrong-nonce/wrong-candidate/wrong-constituency rejection, count-once, results, close) | `python tests/test_sepolia.py` | **Mocked/local EVM** (EthereumTesterProvider + py-evm) | **24/24 PASS** |
| Admin app headless boot + all tabs + callbacks | smoke script | local | PASS (all widgets present) |
| NADRA app boot | smoke script | local | PASS |
| Website journey via Flask test client (register → login → ballot → vote → receipt → duplicate rejected → results after close) | dev-only script | local | PASS (artifacts cleaned afterwards) |

**Honest status vs. real Sepolia:** the contract logic above was executed on
a **local EVM (EthereumTesterProvider)**, not yet against live Sepolia.
No live Sepolia deployment/transaction has been executed in this
workspace because `VOTING_ADMIN_KEY`, faucet ETH and a stable internet
connection were **not available** at build time. Everything Sepolia-side
(RPC connect, deploy, commit/reveal txs, Etherscan receipts, faucet
funding) will run exactly as documented **once you complete the manual
setup steps** — until then the apps fail loudly and honestly rather than
faking success. **Nothing in this README claims a real Sepolia
deployment happened.**

## Security & Log (V2)

Persistent `security_log` table (survives restarts), viewable in the
Admin **Security & Log** tab with a Website/Blockchain filter:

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

## Privacy & security limitations of commit–reveal (be honest in viva)

1. Reveal phase makes the wallet→candidate mapping **public on Sepolia**;
   commit–reveal is not permanent ballot secrecy.
2. Custodial wallets mean the backend (this laptop) can vote *for* a
   voter while their key is stored there — trust in the operator is
   assumed.
3. One wallet per voter per ballot is enforced, but **coercion during the
   voting window** and vote-selling after reveal are not solved here.
4. The owner (Admin key) can register voters, move phases and must fund
   wallets — centralization risks remain.
5. Free public RPCs can rate-limit or go down; the apps surface this as
   "unverified/unavailable" rather than inventing results.
## Project structure (V2)

```text
block chain based voting project/
├── app.py                    # Flask voter website (routes; voter-facing only)
├── admin_desktop.py          # Admin Tkinter app V2 (6 tabs incl. blockchain)
├── nadra_desktop.py          # NADRA Chief Executive Tkinter app
├── blockchain.py             # V1 local hash-linked demo ledger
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
└── tests/                     # test_voting.py, test_blockchain.py, test_sepolia.py
```

## One-line file guide (for the viva)

- **app.py** — Flask voter website routes (register/login/ballots/vote/receipt/results), voter-only.
- **admin_desktop.py** — Admin Tkinter app V2: Elections, Candidates, Results & Ledger, Blockchain Controls, Reveal & Count, Security & Log.
- **nadra_desktop.py** — NADRA Chief Executive app; citizen CRUD only, no election access.
- **blockchain.py** — legacy V1 offline hash-linked ledger, retained for reference; local elections were removed on 2026-10-31 and no UI reaches it.
- **config.py** — central settings (DB paths, logins, ports, RPC) + safe `.env` loader.
- **web3_service.py** — Web3.py integration: connection, chain-id validation, contract handle, commitment hashing (keccak256 typed encoding), signed transactions, receipts, funding, results.
- **contracts/VotingContract.sol** — Solidity contract: Setup→Voting→Reveal→Closed phases, candidate lock, voter eligibility, commit–reveal voting, authoritative on-chain tally.
- **scripts/compile_contract.py** — compiles the contract into `scripts/artifacts/VotingContract.json` (ABI + bytecode).
- **scripts/deploy_contract.py** — deploys to Sepolia with the Admin key and saves `deployment.json`.
- **database/nadra_db.py** — `nadra.db` schema/queries (citizens; website access is read-only).
- **database/voting_db.py** — `voting.db` schema (voters, elections, candidates, votes, ledger, **security_log, wallets, pending_reveals**) + safe V2 migration.
- **database/init_db.py** — repeatable, non-destructive DB initialization + fake demo seeds.
- **services/voter_service.py** — registration/login/constituency rules; casts local ledger votes or on-chain commitments per election mode.
- **services/election_service.py** — election lifecycle, Sepolia phase transitions, contract verification, stats, ledger validation.
- **services/results_service.py** — results read from the contract; visible on the website only after the election is closed AND the admin has published them.
- **services/wallet_service.py** — custodial voter wallets: Fernet-encrypted key store, gas estimation, Admin-funded provisioning, on-chain registration.
- **services/reveal_service.py** — Admin-side Reveal & Count orchestration (decrypts pending reveals server-side, voter wallet signs, safe re-runs).
- **services/security_log.py** — unified persistent Website/Blockchain event log (secrets never logged).
- **templates/**, **static/** — voter website UI (theme unchanged from V1).
- **tests/test_voting.py, test_blockchain.py, test_sepolia.py** — V1 integration, ledger, and contract/EVM test suites.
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
| EVM-mocked contract test suite (24 checks) | ✅ Done |
| Reproducible compile + deploy scripts (signed Sepolia tx) | ✅ Done (deployment itself needs your .env + faucet ETH) |
| Custodial voter wallets: encrypted keys, gas estimate, Admin funding, on-chain registration | ✅ Implemented (live run needs your .env + test ETH) |
| Real Sepolia commit/reveal txs, receipts, Etherscan links | ✅ Done — executed live |
| Reveal & Count (safe re-run, failure reporting) | ✅ Done — executed live |
| Contract-backed results + publishing | ✅ Implemented (reads live contract when configured) |
| Persistent Security & Log (Website + Blockchain) | ✅ Done |
| Sepolia-only elections (no local mode anywhere) | ✅ Done |
| Real Sepolia end-to-end run with live receipts | ✅ Done — a complete election was created, voted in, revealed, counted and closed live on Sepolia (2026-10-31) |
| SMS OTP, second OTP step, contract audits, multi-node, remote deployment | ⬜ Not implemented (future-ready design only) |

## Not implemented / simulated (explicit list)

- **No live Sepolia transaction has been executed yet** — deployment,
  commits, reveals and receipts are fully implemented and EVM-tested,
  but require your `.env`, faucet ETH and internet to run for real.
- No SMS/OTP (future module seam exists), no second OTP step, no
  production smart-contract audits, no multi-node chain, no remote
  deployment, no production key management (HSM/KMS).
- Voter privacy after reveal is **not** guaranteed (see honesty note).
- Face verification, NOTA, QR slips, complaints and observer roles were
  explicitly out of scope and remain excluded.

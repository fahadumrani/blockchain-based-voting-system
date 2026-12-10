"""Dedicated reusable Web3.py integration for the Sepolia voting contract.

Responsibilities:
  - Load configuration from environment (never hardcode secrets).
  - Validate the Sepolia chain id (11155111).
  - Load the compiled contract artifact (ABI + bytecode).
  - Compute commit-reveal commitments on the Python side using the SAME
    typed encoding as the Solidity contract (keccak256(abi.encode(...))).
  - Send and wait for real transactions signed by local (custodial) wallets.
  - Read authoritative on-chain results and verify deployed bytecode.

The Admin private key is read ONLY from the VOTING_ADMIN_KEY environment
variable. This module never logs or prints keys, nonces or unrevealed
selections. For tests/mock runs it can use an in-memory EthereumTester.
"""
import json
import os

from eth_abi import encode as abi_encode
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider

from services import security_log

SEPOLIA_CHAIN_ID = 11155111
ARTIFACT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "scripts", "artifacts", "VotingContract.json")
DEFAULT_RPC = "https://sepolia.drpc.org"  # free public endpoint (drpc)

class BroadcastUncertainError(Exception):
    """A signed transaction was handed to the node, but the
    broadcast's response never came back (audit-4 fix 1).

    The transaction MAY already be on the chain - its hash is
    known locally before broadcast, because a transaction hash is
    simply keccak256 of the signed transaction - so this exception
    CARRIES that hash (``.tx_hash``) and the caller must treat the
    outcome as UNKNOWN (reconcile with the chain later), never as
    a plain send failure: marking it "failed" and resending could
    strand or double-submit a vote that actually landed.
    """

    def __init__(self, tx_hash: str, cause: Exception = None):
        self.tx_hash = tx_hash
        detail = f" caused by: {cause}" if cause is not None else ""
        super().__init__(
            f"Transaction {tx_hash} was broadcast but the node's "
            f"response was lost; its on-chain outcome is "
            f"unknown.{detail}")


class DefiniteRejectionError(Exception):
    """The node DEFINITIVELY rejected the transaction (audit-5 fix 1):
    insufficient funds, a nonce problem, an underpriced replacement,
    an RPC rate limit, or a revert detected before acceptance. The
    transaction was never broadcast and its hash will never appear
    on-chain, so the caller may safely mark the operation failed -
    unlike BroadcastUncertainError, where the outcome is unknown."""


# Node error text (matched case-insensitively) that proves the node
# REFUSED the transaction: it is not on the chain and never will be
# under the locally computed hash.
_DEFINITE_REJECTION_MARKERS = (
    "insufficient funds", "insufficient balance",
    "nonce too low", "nonce too high",
    "replacement transaction underpriced", "transaction underpriced",
    "max fee per gas less than block base fee",
    "intrinsic gas too low", "exceeds block gas limit",
    "invalid sender", "invalid signature",
    "rate limit", "too many requests", "429",
    "execution reverted", "vm exception", "revert",
)

# Node/transport error text that means the response was LOST: the
# transaction may or may not have been accepted.
_UNCERTAIN_MARKERS = (
    "timed out", "timeout", "read timed out", "connect timeout",
    "connection", "remote disconnected", "max retries exceeded",
    "temporarily unavailable", "bad gateway", "502", "503", "504",
    "service unavailable", "gateway",
)


def classify_send_error(exc: Exception) -> str:
    """Classify a send_raw_transaction failure (audit-5 fix 1):
      "known"     - the node already holds this exact transaction
                    ('already known'): treat the broadcast as done.
      "definite"  - the node refused it: it is NOT on the chain.
      "uncertain" - the response was lost: outcome unknown.
    Unknown errors default to "uncertain" - the safe side for a
    vote, because wrongly resubmitting a landed vote is worse than
    reconciling one that never landed."""
    msg = str(exc).lower()
    if "already known" in msg or "known transaction" in msg:
        return "known"
    try:
        from web3.exceptions import ContractLogicError
        if isinstance(exc, ContractLogicError):
            return "definite"
    except Exception:
        pass
    if any(marker in msg for marker in _DEFINITE_REJECTION_MARKERS):
        return "definite"
    if any(marker in msg for marker in _UNCERTAIN_MARKERS):
        return "uncertain"
    name = exc.__class__.__name__.lower()
    if "timeout" in name or "connection" in name:
        return "uncertain"
    return "uncertain"


GAS_MARGIN = 1.15   # 15% safety margin above estimate
# (FUNDING_MARGIN was removed in the audit-5 pass: nothing used it -
# the funding amount is config.VOTER_FUNDING_WEI.)
DEFAULT_TIMEOUT = 180  # seconds to wait for a Sepolia receipt


def admin_key() -> str:
    """Admin private key from the VOTING_ADMIN_KEY environment variable."""
    key = os.environ.get("VOTING_ADMIN_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "VOTING_ADMIN_KEY environment variable is not set. Set it to the "
            "Admin wallet's private key (0x-prefixed) before Sepolia use.")
    return key


# ---------------------------------------------------------------------------
# Commitment encoding (must match VotingContract.hashCommitment exactly).
# ---------------------------------------------------------------------------
def compute_commitment(election_id: int, ballot: int, candidate_id: int,
                       nonce_bytes32: bytes, voter_address: str) -> str:
    """Return the hex commitment string (0x-prefixed), identical to the
    Solidity hashCommitment result."""
    payload = abi_encode(
        ["uint256", "uint8", "uint256", "bytes32", "address"],
        [election_id, ballot, candidate_id, nonce_bytes32, voter_address],
    )
    return Web3.to_hex(Web3.keccak(payload))


# ---------------------------------------------------------------------------
# Main service class
# ---------------------------------------------------------------------------
class Web3Service:
    def __init__(self, rpc_url: str = None, provider=None,
                 timeout: int = DEFAULT_TIMEOUT):
        if provider is not None:
            self.w3 = Web3(provider)
        else:
            url = (rpc_url or os.environ.get("SEPOLIA_RPC_URL", "").strip()
                   or DEFAULT_RPC)
            self.w3 = Web3(Web3.HTTPProvider(
                url, request_kwargs={"timeout": 30}))
        self.timeout = timeout
        self.artifact = self._load_artifact()

    # ---------------- artifact & connection ----------------
    @staticmethod
    def _load_artifact() -> dict:
        with open(ARTIFACT_PATH, encoding="utf-8") as fh:
            return json.load(fh)

    def is_connected(self) -> bool:
        try:
            return bool(self.w3.is_connected())
        except Exception:
            return False

    def connect_or_none(self) -> str | None:
        """Try to connect. Returns None on success or an error message.

        Chain-ID is validated only for real HTTP (Sepolia) connections,
        not for injected EthereumTester / custom providers used in tests.
        """
        try:
            if not self.is_connected():
                return "Cannot reach the RPC endpoint."
            # Only enforce Sepolia chain-id for real HTTP(S) RPC providers.
            # Non-HTTP injected providers (EthereumTester, IPC, Websocket,
            # etc.) use arbitrary test-chain IDs and must not be rejected.
            # HTTPProvider always has endpoint_uri; tester has no such attr.
            try:
                uri = self.w3.provider.endpoint_uri or ""
            except AttributeError:
                uri = ""              # no endpoint_uri for tester/IPC providers
            if not uri or not uri.startswith("http"):
                return None          # injected / tester / IPC - skip chain-id
            chain = self.w3.eth.chain_id
            if chain != SEPOLIA_CHAIN_ID:
                return (f"Wrong chain id {chain}; expected Sepolia "
                        f"({SEPOLIA_CHAIN_ID}). Check SEPOLIA_RPC_URL.")
            return None
        except Exception as exc:  # RPC connection failures -> log
            security_log.log("Blockchain", "rpc_connect_failed",
                             f"RPC connection error: {exc}", status="error")
            return f"RPC connection error: {exc}"

    # ---------------- contract handle ----------------
    def get_contract(self, address: str):
        return self.w3.eth.contract(
            address=Web3.to_checksum_address(address),
            abi=self.artifact["abi"])

    def deploy(self, from_account, gas: int = None,
               private_key: str = None) -> tuple:
        """Deploy the voting contract. Returns (address, tx_hash).

        from_account may be an account object or a plain address string.
        With private_key (real Sepolia): build, sign and send a raw tx.
        Without (EthereumTesterProvider unlocked accounts): transact directly.
        """
        from_addr = getattr(from_account, "address", None) or from_account
        factory = self.w3.eth.contract(
            abi=self.artifact["abi"],
            bytecode=self.artifact["bytecode"])
        if private_key:
            base = {"from": from_addr,
                    "chainId": self.w3.eth.chain_id,
                    "nonce": self.w3.eth.get_transaction_count(from_addr, "pending")}
            try:
                est = self.w3.eth.estimate_gas(
                    {"from": from_addr, "data": factory.bytecode})
            except Exception:
                est = 3_000_000
            base["gas"] = gas or int(est * GAS_MARGIN) + 500_000
            try:
                base["maxFeePerGas"] = (self.w3.eth.max_priority_fee
                    + 2 * self.w3.eth.get_block("latest")["baseFeePerGas"])
                base["maxPriorityFeePerGas"] = self.w3.eth.max_priority_fee
            except Exception:
                base["gasPrice"] = self.w3.eth.gas_price
            built = factory.constructor().build_transaction(base)
            signed = self.w3.eth.account.sign_transaction(built, private_key)
            tx_hash = Web3.to_hex(self.w3.eth.send_raw_transaction(
                signed.raw_transaction))
        else:
            est = gas or (self.w3.eth.estimate_gas(
                {"from": from_addr, "data": factory.bytecode}) + 500_000)
            tx_hash = Web3.to_hex(factory.constructor().transact(
                {"from": from_addr, "gas": est}))
        receipt = self.wait_receipt(tx_hash)
        # Audit-3 fix 6: a mined deployment is not automatically a
        # SUCCESSFUL one - never report a failed/empty deployment
        # as a contract address.
        status = getattr(receipt, "status", None)
        address = getattr(receipt, "contractAddress", None)
        if status != 1 or not address:
            raise RuntimeError(
                f"Contract deployment transaction {tx_hash} failed "
                f"on chain (receipt status {status}); no contract "
                "was deployed.")
        try:
            code = self.w3.eth.get_code(
                Web3.to_checksum_address(address))
        except Exception as exc:
            raise RuntimeError(
                f"Deployment transaction {tx_hash} mined, but the "
                f"contract code at {address} could not be verified: "
                f"{exc}")
        if not code or len(code) <= 2:
            raise RuntimeError(
                f"Deployment transaction {tx_hash} mined, but no "
                f"contract code exists at {address}; treating the "
                "deployment as failed.")
        return address, tx_hash

    def code_exists(self, address: str) -> bool:
        if not self.is_connected():
            return False
        code = self.w3.eth.get_code(Web3.to_checksum_address(address))
        return bool(code and len(code) > 2)

    # ---------------- transaction helpers ----------------
    def estimate_gas(self, fn, from_addr: str) -> int:
        # Cap the estimate: some nodes/test chains return near
        # block-limit estimates (~30M) for ordinary calls, which would
        # price a small voter wallet out of its own transaction
        # ("cannot afford txn gas"). Every call in this system needs
        # well under 3M gas.
        try:
            est = int(fn.estimate_gas({"from": from_addr}) * GAS_MARGIN) + 50_000
        except Exception:
            # Estimation itself can fail (flaky node, test chain
            # quirks); a sane default beats losing the transaction.
            return 500_000
        return min(est, 3_000_000)

    def send_transaction(self, fn, from_addr: str,
                        private_key: str = None) -> str:
        """Submit a transaction and return its hash.

        With private_key (custodial Sepolia wallet): build, sign, send raw.
        Without (EthereumTesterProvider unlocked accounts): fn.transact.
        """
        if private_key:
            base = {"from": from_addr,
                    "chainId": self.w3.eth.chain_id,
                    "nonce": self.w3.eth.get_transaction_count(from_addr, "pending"),
                    "gas": self.estimate_gas(fn, from_addr)}
            try:
                base["maxFeePerGas"] = (self.w3.eth.max_priority_fee
                    + 2 * self.w3.eth.get_block("latest")["baseFeePerGas"])
                base["maxPriorityFeePerGas"] = self.w3.eth.max_priority_fee
            except Exception:
                base["gasPrice"] = self.w3.eth.gas_price
            built = fn.build_transaction(base)
            signed = self.w3.eth.account.sign_transaction(built, private_key)
            # Audit-4 fix 1: the transaction hash is FULLY determined
            # by the signed transaction (keccak256 of it), so compute
            # it BEFORE broadcasting. If the node's response is lost
            # after it accepted the transaction, the caller still gets
            # the real hash - via BroadcastUncertainError - and can
            # reconcile instead of stranding the vote.
            tx_hash = Web3.to_hex(self.w3.keccak(signed.raw_transaction))
            try:
                self.w3.eth.send_raw_transaction(signed.raw_transaction)
            except Exception as exc:
                # Audit-5 fix 1: NOT every send failure is uncertain.
                # A definite rejection (insufficient funds, nonce,
                # rate limit, revert...) means the transaction is
                # NOT on the chain - raising BroadcastUncertainError
                # for it stranded votes in 'sent_unconfirmed' with a
                # phantom hash. Only a genuinely lost response is
                # uncertain; 'already known' means the node holds
                # the transaction, so the broadcast succeeded.
                kind = classify_send_error(exc)
                if kind == "known":
                    return tx_hash
                if kind == "definite":
                    raise DefiniteRejectionError(
                        f"Transaction rejected by the node: {exc}"
                    ) from exc
                raise BroadcastUncertainError(tx_hash, exc) from exc
            return tx_hash
        return Web3.to_hex(fn.transact({"from": from_addr}))

    def wait_receipt(self, tx_hash: str, timeout: int = None):
        return self.w3.eth.wait_for_transaction_receipt(
            tx_hash, timeout=timeout or self.timeout)

    def get_receipt_by_hash(self, tx_hash: str):
        """The mined receipt for a transaction, or None.

        None means 'no receipt is available': the transaction is
        still pending, unknown to this node, or was dropped. It does
        NOT prove the transaction failed - that distinction is what
        commit-timeout recovery is built on (audit-3 fix 1).
        """
        try:
            return self.w3.eth.get_transaction_receipt(tx_hash)
        except Exception:
            return None

    def get_transaction_by_hash(self, tx_hash: str):
        """The transaction as this node knows it, or None when the
        node has never seen it. Used to reconcile an uncertain
        broadcast (audit-5 fix 1): a stored hash the node does not
        know AND that produced no on-chain effect is evidence the
        broadcast never landed."""
        try:
            return self.w3.eth.get_transaction(tx_hash)
        except Exception:
            return None

    def send_value(self, from_addr: str, to_addr: str, value_wei: int,
                   private_key: str = None) -> str:
        """Send a plain value transfer (used to fund voter wallets).

        Gas is estimated live: on current Sepolia a value transfer to a
        brand-new (empty) account costs ~204,600 gas, far above the old
        21,000 constant - a fixed 21,000 limit made every funding
        transfer run out of gas and revert.
        """
        try:
            est = self.w3.eth.estimate_gas(
                {"from": from_addr, "to": to_addr, "value": value_wei})
            gas = int(est * 1.2) + 10000
        except Exception:
            gas = 300000
        base = {"from": from_addr, "to": to_addr, "value": value_wei,
                "gas": gas}
        nonce = self.w3.eth.get_transaction_count(from_addr, "pending")
        if private_key:
            base["chainId"] = self.w3.eth.chain_id
            base["nonce"] = nonce
            try:
                base["maxFeePerGas"] = (self.w3.eth.max_priority_fee
                    + 2 * self.w3.eth.get_block("latest")["baseFeePerGas"])
                base["maxPriorityFeePerGas"] = self.w3.eth.max_priority_fee
            except Exception:
                base["gasPrice"] = self.w3.eth.gas_price
            signed = self.w3.eth.account.sign_transaction(base, private_key)
            # Same audit-5 fix 1 classification as send_transaction:
            # the funding caller must be able to tell a refused
            # transfer (safe to retry) from a lost response (check
            # the wallet balance on-chain before sending again).
            tx_hash = Web3.to_hex(self.w3.keccak(signed.raw_transaction))
            try:
                self.w3.eth.send_raw_transaction(signed.raw_transaction)
            except Exception as exc:
                kind = classify_send_error(exc)
                if kind == "known":
                    return tx_hash
                if kind == "definite":
                    raise DefiniteRejectionError(
                        f"Funding transfer rejected by the node: {exc}"
                    ) from exc
                raise BroadcastUncertainError(tx_hash, exc) from exc
            return tx_hash
        return Web3.to_hex(self.w3.eth.send_transaction(base))

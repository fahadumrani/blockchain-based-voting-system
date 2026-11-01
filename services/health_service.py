"""System health checks for the Admin application.

One place that answers, before a demo or an election: is everything
this system needs actually working? Each check returns
(name, ok, detail) with a plain-language detail, and run_all()
yields them in display order. Read-only throughout: nothing here
sends a transaction or changes any record.
"""
import os  # noqa: F401  (kept for symmetry with other services)


def check_databases():
    """Both databases open and answer simple counts."""
    from database import nadra_db, voting_db
    try:
        citizens = len(nadra_db.get_all_citizens())
    except Exception as exc:
        return ("NADRA database", False,
                f"Cannot open the NADRA database: {exc}")
    try:
        elections = len(voting_db.get_elections())
        voters = len(voting_db.get_all_voters())
    except Exception as exc:
        return ("Voting database", False,
                f"Cannot open the voting database: {exc}")
    return ("Databases", True,
            f"NADRA: {citizens} citizens. Voting: {elections} "
            f"elections, {voters} voters.")


def check_face_engine():
    """DeepFace + OpenCV importable in THIS Python interpreter."""
    try:
        import cv2  # noqa: F401
        import deepface  # noqa: F401
    except Exception as exc:
        return ("Face recognition engine", False,
                "DeepFace/OpenCV is not available in this Python "
                f"interpreter ({exc}). Launch the applications with "
                "the Python in which DeepFace is installed.")
    return ("Face recognition engine", True,
            "DeepFace and OpenCV are available for face login and "
            "verification.")


def _make_service(rpc_url=None):
    from web3_service import Web3Service
    return Web3Service(rpc_url=rpc_url)


def check_rpc(svc):
    err = svc.connect_or_none()
    if err:
        return ("Blockchain connection (RPC)", False,
                f"Cannot reach the Sepolia RPC: {err}")
    chain = svc.w3.eth.chain_id
    if chain != 11155111:
        return ("Blockchain connection (RPC)", False,
                f"Wrong chain: {chain}. Expected Sepolia (11155111).")
    return ("Blockchain connection (RPC)", True,
            "Sepolia RPC is reachable. Chain ID 11155111 validated.")


def check_contract(svc, address, probe_address=None):
    if not address:
        return ("Voting contract", False,
                "No contract address is known yet. Set it in "
                "Blockchain Controls.")
    try:
        contract = svc.get_contract(address)
        contract.functions.isRegistered(
            probe_address or "0x0000000000000000000000000000000000000000"
        ).call()
    except Exception as exc:
        return ("Voting contract", False,
                f"Cannot read the contract at {address}: {exc}")
    return ("Voting contract", True,
            f"The contract responds at {address}.")


def check_admin_wallet(svc):
    from services import election_service
    try:
        address = election_service._owner_address(svc)
    except Exception as exc:
        return ("Admin wallet", False,
                f"The admin key could not be read: {exc}")
    if not address:
        return ("Admin wallet", False,
                "VOTING_ADMIN_KEY is not set in the .env file, so no "
                "admin wallet is available.")
    try:
        balance = svc.w3.eth.get_balance(address)
    except Exception as exc:
        return ("Admin wallet", False,
                f"Cannot read the admin wallet balance: {exc}")
    if balance <= 0:
        return ("Admin wallet", False,
                f"Admin wallet {address} holds 0 SepoliaETH. Top it "
                "up from a faucet before creating elections or "
                "provisioning voters.")
    return ("Admin wallet", True,
            f"Admin wallet {address} holds {balance / 10 ** 18:.4f} "
            "SepoliaETH.")


def run_all(rpc_url=None, contract_address=None, svc=None):
    """Yield (name, ok, detail) for every check, in display order."""
    yield check_databases()
    yield check_face_engine()
    if svc is None:
        try:
            svc = _make_service(rpc_url)
        except Exception as exc:
            yield ("Blockchain connection (RPC)", False,
                   f"Cannot initialise the blockchain service: {exc}")
            yield ("Voting contract", False,
                   "Skipped - no blockchain connection.")
            yield ("Admin wallet", False,
                   "Skipped - no blockchain connection.")
            return
    rpc = check_rpc(svc)
    yield rpc
    if not rpc[1]:
        yield ("Voting contract", False,
               "Skipped - no blockchain connection.")
        yield ("Admin wallet", False,
               "Skipped - no blockchain connection.")
        return
    owner = None
    try:
        from services import election_service
        owner = election_service._owner_address(svc)
    except Exception:
        owner = None
    yield check_contract(svc, contract_address, owner)
    yield check_admin_wallet(svc)

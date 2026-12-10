@echo off
REM ============================================================
REM  V2: compile + deploy the VotingContract to Ethereum Sepolia
REM
REM  Requires (see .env.example, copy it to .env first):
REM    SEPOLIA_RPC_URL   - free RPC endpoint
REM    VOTING_ADMIN_KEY  - Admin wallet private key (0x-prefixed)
REM    VOTING_KEY        - encryption key (32+ chars)
REM  The Admin wallet must hold free Sepolia test ETH:
REM    https://sepolia-faucet.pk910.de/
REM    https://www.alchemy.com/faucets/ethereum/sepolia
REM
REM  After deploying, paste the printed contract address into the
REM  Admin app's Blockchain tab (Contract Addr + Onchain ID) and
REM  create the Sepolia election from the Elections tab.
REM ============================================================
title Blockchain-Based Voting System - Contract Deployment
cd /d "%~dp0"
echo ============================================
echo  Compiling and deploying VotingContract
echo ============================================
python scripts/deploy_contract.py
if errorlevel 1 (
    echo.
    echo DEPLOYMENT FAILED.
    echo - Check that SEPOLIA_RPC_URL / VOTING_ADMIN_KEY / VOTING_KEY are set
    echo   (copy .env.example to .env and fill it in).
    echo - Check the Admin wallet has free Sepolia test ETH (faucet above).
    echo - py-solc-x downloads a compiler on first run; an internet
    echo   connection is required once for that.
    pause
) else (
    echo.
    echo Deployment complete. Press any key to close this window...
    pause
)
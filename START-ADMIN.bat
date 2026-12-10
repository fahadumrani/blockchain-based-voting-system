@echo off
REM ============================================================
REM  V2 launcher - Admin desktop app (elections + blockchain)
REM  Sepolia mode additionally needs a local .env file with:
REM    VOTING_ADMIN_KEY (Admin wallet private key, 0x-prefixed)
REM    VOTING_KEY       (encryption key for voter wallet secrets)
REM  Copy .env.example to .env and fill it in. Elections are
REM  Sepolia-only - the .env file is required.
REM ============================================================
title Blockchain-Based Voting System - Admin Desktop App
cd /d "%~dp0"
echo Starting the Election Commission Admin desktop application (V2)...
python -m database.init_db
if errorlevel 1 (
    echo ERROR: Database initialization failed. Is Python installed?
    pause
    exit /b 1
)
python admin_desktop.py
if errorlevel 1 pause

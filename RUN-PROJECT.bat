@echo off
REM ============================================================
REM  Blockchain-Based Voting System - one-click launcher (Windows)
REM  1. Initializes both databases (safe to run repeatedly)
REM  2. Starts the Flask voter website
REM
REM  The two desktop apps are started separately:
REM    START-ADMIN.bat  (Election Commission Admin - V2 with
REM                      Blockchain Controls, Reveal & Count,
REM                      Security & Log)
REM    START-NADRA.bat  (NADRA Chief Executive)
REM
REM  Elections are Sepolia-only (the local demo mode was removed).
REM  Sepolia needs a local .env file (copy .env.example to .env)
REM  with the RPC URL, Admin wallet key and wallet encryption
REM  key, plus a deployed contract (DEPLOY-CONTRACT.bat).
REM ============================================================
title Blockchain-Based Voting System - Voter Website

echo ============================================
echo  Blockchain-Based Voting System - starting...
echo ============================================

cd /d "%~dp0"

echo [1/2] Initializing databases...
python -m database.init_db
if errorlevel 1 (
    echo ERROR: Database initialization failed.
    pause
    exit /b 1
)

echo [2/2] Starting the voter website...
echo.
echo   Voter website:  http://127.0.0.1:5000
echo   (Keep this window open. Press Ctrl+C to stop.)
echo.
python app.py

if errorlevel 1 (
    echo.
    echo ERROR: The website failed to start.
    echo - Is Python installed and on PATH?
    echo - Is port 5000 already in use? Close the other program or
    echo   change FLASK_PORT in config.py.
    echo - Install dependencies with:  pip install -r requirements.txt
    pause
)

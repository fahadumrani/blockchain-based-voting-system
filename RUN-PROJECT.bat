@echo off
REM ============================================================
REM  Blockchain Voting Prototype V2 - one-click launcher (Windows)
REM  1. Initializes both databases (safe to run repeatedly)
REM  2. Starts the Flask voter website
REM
REM  The two desktop apps are started separately:
REM    START-ADMIN.bat  (Election Commission Admin - V2 with
REM                      Blockchain Controls, Reveal & Count,
REM                      Security & Log)
REM    START-NADRA.bat  (NADRA Chief Executive)
REM
REM  Local Demo mode works fully offline. Sepolia mode needs a
REM  local .env file (copy .env.example to .env) with the RPC URL,
REM  Admin wallet key and wallet encryption key, plus a deployed
REM  contract (DEPLOY-CONTRACT.bat). Never mix the two modes.
REM ============================================================
title Blockchain Voting Prototype V2 - Voter Website

echo ============================================
echo  Blockchain Voting Prototype V2 - starting...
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

@echo off
title Blockchain-Based Voting System - NADRA Chief Executive
cd /d "%~dp0"
echo Starting the NADRA Chief Executive desktop application...
python -m database.init_db
if errorlevel 1 (
    echo ERROR: Database initialization failed. Is Python installed?
    pause
    exit /b 1
)
python nadra_desktop.py
if errorlevel 1 pause

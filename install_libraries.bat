@echo off
setlocal
title Blockchain-Based Voting System - Library Installation
cd /d "%~dp0"

echo ============================================================
echo   BLOCKCHAIN-BASED VOTING SYSTEM - LIBRARY INSTALLATION
echo ============================================================
echo.
echo This file downloads and installs every library the project
echo needs: Flask, Web3, py-solc-x, cryptography, DeepFace,
echo OpenCV, Pillow and NumPy.
echo.
echo Python must already be installed. Everything else is done
echo here, in one go.
echo.

set "PYEXE="
set "PYARGS="
where python >nul 2>nul
if not errorlevel 1 set "PYEXE=python"
if not defined PYEXE (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PYEXE=py"
        set "PYARGS=-3"
    )
)
if not defined PYEXE goto :no_python
%PYEXE% %PYARGS% --version >nul 2>nul
if errorlevel 1 set "PYEXE="
if not defined PYEXE goto :no_python

echo Installing the libraries. This is a one-time download and
echo may take several minutes. Please do not close this window.
echo.
%PYEXE% %PYARGS% -m pip install --upgrade pip
%PYEXE% %PYARGS% -m pip install -r requirements.txt
if errorlevel 1 goto :failed

echo.
echo ============================================================
echo   All libraries are installed. The project is ready to run.
echo ============================================================
echo.
pause
endlocal
exit /b 0

:no_python
echo Python is NOT installed on this computer.
echo Please install Python 3.10 or newer first:
echo   https://www.python.org/downloads/windows/
echo During setup, TICK the box "Add python.exe to PATH".
echo Then run this file again.
echo.
pause
endlocal
exit /b 1

:failed
echo.
echo The installation did not complete. Please check the
echo internet connection and run this file again.
echo.
pause
endlocal
exit /b 1

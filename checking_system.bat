@echo off
setlocal EnableDelayedExpansion
title Blockchain-Based Voting System - System Check
cd /d "%~dp0"

echo ============================================================
echo   BLOCKCHAIN-BASED VOTING SYSTEM - SYSTEM CHECK
echo ============================================================
echo.
echo This file checks whether this computer is ready to run the
echo project. It verifies Python, every required library, the
echo project files and the .env configuration file.
echo.
echo Python itself is installed by the user. Missing libraries
echo are installed automatically by each application when it
echo starts; this file simply reports the current state.
echo.

set "READY=1"
set "PY="

echo [Step 1 of 4] Checking Python...
where python >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY (
    where py >nul 2>nul
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY goto :python_missing
%PY% --version >nul 2>nul
if errorlevel 1 set "PY="
if not defined PY goto :python_missing
for /f "delims=" %%v in ('%PY% --version 2^>^&1') do set "PYVER=%%v"
echo   Found: !PYVER!
%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo   WARNING: Python 3.10 or newer is required. The face
    echo   verification libraries do not support older versions.
    set "READY=0"
)
goto :step2

:python_missing
echo.
echo   Python is NOT installed on this computer.
echo   The project cannot run without Python 3.10 or newer.
echo.
echo   Please install Python yourself:
echo     1. Open https://www.python.org/downloads/windows/
echo     2. Download Python 3.13 for Windows and run the installer.
echo     3. During setup, TICK the box "Add python.exe to PATH".
echo     4. Run this file again afterwards.
set "READY=0"
goto :summary

:step2
echo.
echo [Step 2 of 4] Checking the required libraries...
set "LIBTMP=%TEMP%\voting_libcheck.py"
set "LIBOUT=%TEMP%\voting_libcheck.txt"
> "%LIBTMP%" echo import importlib
>> "%LIBTMP%" echo mods = ["flask", "web3", "solcx", "cryptography", "deepface", "cv2", "PIL", "numpy"]
>> "%LIBTMP%" echo names = ["Flask", "Web3", "py-solc-x", "cryptography", "DeepFace", "OpenCV", "Pillow", "NumPy"]
>> "%LIBTMP%" echo missing = []
>> "%LIBTMP%" echo for m, n in zip(mods, names):
>> "%LIBTMP%" echo     try:
>> "%LIBTMP%" echo         importlib.import_module(m)
>> "%LIBTMP%" echo     except Exception:
>> "%LIBTMP%" echo         missing.append(n)
>> "%LIBTMP%" echo print("ALL_OK" if not missing else "MISSING: " + ", ".join(missing))
"%PY%" "%LIBTMP%" > "%LIBOUT%" 2>nul
set /p LIBRESULT=<"%LIBOUT%"
if "!LIBRESULT!"=="ALL_OK" goto :libs_ok
if "!LIBRESULT!"=="" goto :libs_broken
echo   !LIBRESULT!
echo   Note: each application installs its missing libraries
echo   automatically when it starts. To install everything at
echo   once instead, run the file install_libraries.bat
echo   in this folder.
set "READY=0"
goto :step3

:libs_broken
echo   The library check could not run (Python problem).
set "READY=0"
goto :step3

:libs_ok
echo   All required libraries are installed.

:step3
echo.
echo [Step 3 of 4] Checking the project files...
if not exist "app.py" goto :files_missing
if not exist "admin_desktop.py" goto :files_missing
if not exist "nadra_desktop.py" goto :files_missing
if not exist "requirements.txt" goto :files_missing
echo   All project files are present.
goto :step4

:files_missing
echo   Project files are missing from this folder. This file must
echo   be inside the project folder, next to app.py.
set "READY=0"

:step4
echo.
echo [Step 4 of 4] Checking the configuration file (.env)...
if exist ".env" goto :env_ok
echo   The .env file does not exist yet. The blockchain features
echo   need it (RPC address and wallet keys - see .env.example).
choice /C YN /M "  Do you want to create .env from the example file now?"
if errorlevel 2 goto :env_skip
copy /Y ".env.example" ".env" >nul
echo   .env created. Open it in Notepad and fill in your own
echo   VOTING_ADMIN_KEY and VOTING_KEY before using Sepolia mode.
goto :summary

:env_skip
echo   .env was not created. Copy .env.example to .env and fill in
echo   your settings before using the blockchain features.
goto :summary

:env_ok
echo   The .env file is present.

:summary
echo.
echo ============================================================
if "!READY!"=="1" (
    echo   RESULT: THIS COMPUTER IS READY TO RUN THE PROJECT.
) else (
    echo   RESULT: THIS COMPUTER IS NOT READY YET - see the notes
    echo   above, resolve them, then run this file again.
)
echo ============================================================
echo.
echo Note: the first face login downloads the face-recognition
echo model files automatically - one time only, internet required.
echo.
pause
endlocal
exit /b 0

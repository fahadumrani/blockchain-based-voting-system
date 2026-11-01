@echo off
rem Phone Number Verification - standalone OTP demo site
cd /d %~dp0
echo Starting Phone Number Verification site...
echo Open this address in your browser: http://127.0.0.1:5001
echo Press Ctrl+C to stop.
python app.py
if not errorlevel 9009 goto :eof
echo.
echo python was not found on PATH - trying the py launcher...
py -3 app.py
pause

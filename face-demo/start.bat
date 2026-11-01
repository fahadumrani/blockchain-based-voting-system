@echo off
rem Face Verification Demo - start the site
cd /d %~dp0
echo Face Verification Demo shuru ho raha hai...
echo Browser me ye address kholein:  http://127.0.0.1:5002
echo (Ye window KHULI rakhein - band ki to site band ho jayegi)
echo.
python app.py
if not errorlevel 9009 goto :end
echo.
echo python nahi mila - py launcher se koshish...
py -3 app.py
:end
echo.
echo Server band ho gaya hai. Koi error upar likha ho to us ka
echo screenshot bhej dein.
pause

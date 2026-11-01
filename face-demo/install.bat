@echo off
rem Face Verification Demo - ONE-TIME setup
rem Installs Flask and DeepFace (with its libraries) into your Python.
cd /d %~dp0
echo ============================================================
echo  Face Verification Demo - one-time setup
echo.
echo  WARNING: This download is LARGE - DeepFace and its
echo  libraries (OpenCV, ONNX runtime, and more) are a few
echo  hundred MB in total. It is a
echo  ONE-TIME install; after this, the demo runs offline.
echo  Keep your internet on and give it some time.
echo ============================================================
echo.
python -m pip install flask deepface pillow
if not errorlevel 9009 goto :done
echo.
echo python was not found on PATH - trying the py launcher...
py -3 -m pip install flask deepface pillow
:done
echo.
echo Setup finished. Now run start.bat to open the demo.
pause

@echo off
cd /d "%~dp0"
py -3 -c "import cryptography" >nul 2>&1
if errorlevel 1 (
  py -3 -m pip install -r requirements.txt
  if errorlevel 1 (echo Python 3.10+ and cryptography are required. & pause & exit /b 1)
)
py -3 demo.py
pause

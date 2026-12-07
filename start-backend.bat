@echo off
cd /d "%~dp0backend"
powershell -NoProfile -Command "try { Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
  echo Backend already running on port 8000.
  exit /b 0
)
start "" "%~dp0backend\.venv\Scripts\pythonw.exe" "%~dp0backend\background_launcher.py"
echo Started silent Insta2Tube background server.

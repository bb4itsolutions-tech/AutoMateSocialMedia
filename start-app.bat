@echo off
cd /d "%~dp0"
echo Stopping any running Insta2Tube backend...
taskkill /F /IM pythonw.exe >nul 2>&1
echo Starting Insta2Tube Backend & Frontend...
call "%~dp0start-backend.bat"
start "Insta2Tube Frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev"
timeout /t 4 /nobreak >nul
start "" "http://localhost:3000"

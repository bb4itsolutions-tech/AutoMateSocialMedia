@echo off
cd /d "%~dp0"
echo Stopping any running Insta2Tube backend and frontend...
taskkill /F /IM pythonw.exe >nul 2>&1
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":3000 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
ping -n 2 127.0.0.1 >nul
if exist "%~dp0frontend\.next" rmdir /s /q "%~dp0frontend\.next" >nul 2>&1
echo Starting Insta2Tube Backend and Frontend...
call "%~dp0start-backend.bat"
start "Insta2Tube Frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev"
ping -n 5 127.0.0.1 >nul
start "" "http://localhost:3000"

@echo off
set "PYW=%~dp0backend\.venv\Scripts\pythonw.exe"
set "LAUNCHER=%~dp0backend\background_launcher.py"
schtasks /create /tn "Insta2Tube AutoPilot" /tr "\"%PYW%\" \"%LAUNCHER%\"" /sc ONLOGON /rl LIMITED /f
if %errorlevel%==0 (
  echo Installed silent Windows Task Scheduler task: Insta2Tube AutoPilot
) else (
  echo Failed to register task. Try running as Administrator if needed.
)
pause

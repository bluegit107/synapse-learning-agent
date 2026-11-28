@echo off
REM Synapse desktop (WSL, no Docker) - stop. Data (DB, files) stays.
wsl.exe -d Ubuntu -e bash -lc "cd ~/Projects/synapse && bash deploy/desktop/stop.sh"
echo.
pause

@echo off
REM Synapse desktop (WSL, no Docker) - start. Double-click. Messages are ASCII: UTF-8 in .bat breaks old consoles.
REM Runs deploy/desktop/start.sh inside WSL (Ubuntu) and keeps this window open so you can read the public URL.
wsl.exe -d Ubuntu -e bash -lc "cd ~/Projects/synapse && bash deploy/desktop/start.sh --wait"
echo.
pause

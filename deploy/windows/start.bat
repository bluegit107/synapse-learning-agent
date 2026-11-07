@echo off
setlocal
REM Synapse one-click start for Windows Docker Desktop (section 10).
REM   start.bat        start the stack and open the browser
REM   start.bat seed   same, plus upload the sample documents (demo account)
REM Messages are ASCII on purpose: UTF-8 text in .bat files breaks on older Windows consoles.
cd /d "%~dp0"

docker info >nul 2>&1
if errorlevel 1 (
  echo [X] Docker Desktop is not running. Start Docker Desktop and try again.
  goto :fail
)

REM Load images when this release differs from the last loaded one (release.txt is written by export-images.sh).
set "RELEASE="
set "LOADED="
if exist release.txt set /p RELEASE=<release.txt
if exist .loaded-release set /p LOADED=<.loaded-release
if not "%RELEASE%"=="%LOADED%" goto :load
docker image inspect synapse-backend:local >nul 2>&1 || goto :load
docker image inspect synapse-frontend:local >nul 2>&1 || goto :load
goto :loaded
:load
if not exist synapse-images.tar (
  echo [X] synapse-images.tar not found next to start.bat.
  goto :fail
)
echo [*] Loading Docker images (release %RELEASE%) - first run takes a few minutes...
docker load -i synapse-images.tar
if errorlevel 1 goto :fail
>.loaded-release echo %RELEASE%
:loaded

REM First run: create deploy.env with a random JWT secret (never ship a shared secret).
if not exist deploy.env (
  copy /y deploy.env.example deploy.env >nul
  for /f "delims=" %%s in ('powershell -NoProfile -Command "[guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')"') do (
    powershell -NoProfile -Command "(Get-Content deploy.env) -replace '^JWT_SECRET=.*$', 'JWT_SECRET=%%s' | Set-Content -Encoding ascii deploy.env"
  )
  echo [*] Created deploy.env with a random JWT_SECRET.
)

echo [*] Starting Synapse (db, backend, frontend)...
docker compose -f docker-compose.yml --env-file deploy.env up -d --wait
if errorlevel 1 (
  echo [X] Startup failed. Logs: docker compose -f docker-compose.yml --env-file deploy.env logs backend
  goto :fail
)

if /i "%~1"=="seed" (
  echo [*] Uploading sample documents...
  docker compose -f docker-compose.yml --env-file deploy.env exec -T backend python devtools/seed_sample.py
)

start "" http://localhost:3001/graph
echo.
echo [OK] Synapse is running: http://localhost:3001
echo      Demo account (after seed): demo@synapse.dev / demo-pass-1234
echo      Stop: stop.bat
pause
exit /b 0

:fail
pause
exit /b 1

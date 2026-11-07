@echo off
cd /d "%~dp0"
docker compose -f docker-compose.yml --env-file deploy.env down
echo [OK] Stopped. Data is kept in Docker volumes.
echo      To wipe all data: docker compose -f docker-compose.yml --env-file deploy.env down -v
pause

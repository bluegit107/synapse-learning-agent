@echo off
REM (Developers only) run the frontend from source on Windows - needs Node.js 22+.
REM Usage: run-client-dev.bat [backend-url]   default http://localhost:8000
cd /d "%~dp0\..\..\frontend"
set "NEXT_PUBLIC_API_BASE=%~1"
if "%NEXT_PUBLIC_API_BASE%"=="" set "NEXT_PUBLIC_API_BASE=http://localhost:8000"
if not exist node_modules call npm ci
start "" http://localhost:3001/graph
npm run dev

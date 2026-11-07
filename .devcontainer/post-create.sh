#!/usr/bin/env bash
# 개발 컨테이너 첫 생성 후 1회 — 백엔드 가상환경(uv.lock)·프론트 의존성·Claude Code CLI.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd backend && uv sync --frozen)   # venv 위치는 devcontainer.json의 UV_PROJECT_ENVIRONMENT
(cd frontend && npm ci --no-audit --no-fund)
npm install -g @anthropic-ai/claude-code >/dev/null 2>&1 || echo "⚠ Claude Code CLI 설치 실패 — 수동: npm install -g @anthropic-ai/claude-code"
[ -f .env ] || { cp .env.example .env; echo "⚠ .env를 만들었다 — OPENROUTER_API_KEY·JWT_SECRET을 채울 것"; }
echo "✅ 준비 완료 — DB: docker compose up -d db (호스트 Docker), 실행: ./scripts/dev-up.sh lectures"

#!/usr/bin/env bash
# 한 줄로 DB + 백엔드(:8000) + 프론트(:3001) 올리기 — 데이터 묶음과 모델 경로를 고른다.
#
#   ./scripts/dev-up.sh <데이터 묶음> [모델 경로] [--reset] [--seed]
#
#   --reset  그 묶음의 DB와 올린 파일을 지우고 빈 상태로 시작(확인을 묻는다, real은 거부)
#   --seed   기동 뒤 예시 문서(devtools/sample_docs)를 데모 계정으로 올린다 — 보통 demo 묶음 + mock
#            (make mock = ./scripts/dev-up.sh demo mock --seed)
#   프론트만 다른 백엔드에 붙이기: cd frontend && NEXT_PUBLIC_API_BASE=http://<주소>:8000 npm run dev
#
#   데이터 묶음   DB
#     v3          빈 DB(기본) — 가입부터                   synapse_v3
#     demo        예시 md 4개 + 데모 계정(--seed)          synapse_mock
#     real        개인 사용 DB                             synapse
#
#   모델 경로(기본 onprem)
#     onprem  데스크탑 Ollama(로컬 모델) — 업로드 처리·카드·질문 전부 로컬, 과금 0. OpenRouter 키를 비운다
#             모델 ONPREM_MODEL(기본 qwen3.5:9b) · 사고 ONPREM_REASONING(기본 none) · 임베딩 bge-m3 · 재랭커 끔
#     mock    보기만(LLM 호출 0건). 새 문서를 올리면 가짜 처리 결과가 나온다
#     cloud   OpenRouter(.env의 키) — ⚠ 업로드 처리·카드 생성·질문에 과금
#
#   PUBLIC=1  공개 시연 — API를 같은 주소의 /api로, 회원가입 닫힘(cloud는 거부)
#
# Ctrl+C 한 번이면 백엔드·프론트가 같이 내려간다. DB 컨테이너는 남는다(내리려면: make down).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"   # 백엔드 파이썬은 uv가 관리한다(backend/uv.lock)
RUN="$ROOT/.run"
mkdir -p "$RUN"
RESET=0; SEED=0; POS=()
for a in "$@"; do
  case "$a" in
    --reset) RESET=1 ;;
    --seed) SEED=1 ;;
    --*) echo "알 수 없는 옵션: $a"; exit 2 ;;
    *) POS+=("$a") ;;
  esac
done
SET="${POS[0]:-v3}"
ENGINE="${POS[1]:-${SYNAPSE_ENGINE:-onprem}}"

case "$SET" in
  v3)       DB=synapse_v3;     STORE="$ROOT/storage/v3" ;;
  demo)     DB=synapse_mock;   STORE="$ROOT/storage/mock" ;;
  real)     DB=synapse;        STORE="$ROOT/storage" ;;
  *) echo "사용법: $0 [v3|demo|real] [onprem|mock|cloud] [--reset] [--seed]"; exit 2 ;;
esac
case "$ENGINE" in
  onprem|cloud) MOCK=0 ;;
  mock) MOCK=1 ;;
  *) echo "모델 경로는 onprem | mock | cloud 중 하나입니다(받은 값: $ENGINE)"; exit 2 ;;
esac

for port in 8000 3001; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    echo "❌ 포트 $port 가 이미 사용 중입니다 — 띄워 둔 서버를 먼저 내리세요:  fuser -k $port/tcp"; exit 1
  fi
done

[ -d "$ROOT/frontend/node_modules" ] || { echo "▶ 프론트 의존성 설치(최초 1회)"; (cd "$ROOT/frontend" && npm ci --no-audit --no-fund); }
echo "▶ DB(:5433)"
docker compose -f "$ROOT/docker-compose.yml" up -d db >/dev/null
for _ in $(seq 1 30); do docker compose -f "$ROOT/docker-compose.yml" exec -T db pg_isready -U synapse >/dev/null 2>&1 && break; sleep 1; done
# 컨테이너 이름(synapse-db-1)은 저장소 폴더 이름을 따른다 — 다른 이름으로 받은 노트북에서도 되게 compose로 부른다
PSQL="docker compose -f $ROOT/docker-compose.yml exec -T db psql -U synapse -d postgres"
if [ "$RESET" = 1 ]; then
  [ "$SET" = real ] && { echo "❌ 실사용 DB(real)는 --reset으로 지우지 않습니다"; exit 2; }
  read -r -p "$DB DB와 ${STORE#"$ROOT/"}를 지웁니다. 계속할까요? [y/N] " ok
  [ "$ok" = y ] || { echo "취소"; exit 1; }
  $PSQL -qc "DROP DATABASE IF EXISTS $DB WITH (FORCE)"
  rm -rf "$STORE"
fi
$PSQL -tAc "SELECT 1 FROM pg_database WHERE datname='$DB'" | grep -q 1 || $PSQL -qc "CREATE DATABASE $DB"
mkdir -p "$STORE"

export DATABASE_URL="postgresql+psycopg://synapse:synapse@${DB_HOST:-localhost}:5433/$DB"
export STORAGE_DIR="$STORE" CORS_ORIGINS="http://localhost:3001" NEXT_PUBLIC_API_BASE="http://localhost:8000"
export RESUME_JOBS_ON_STARTUP=0 MOCK_MODE="$MOCK"
if [ "${PUBLIC:-0}" = 1 ]; then
  # 공개 시연(임시 터널): 주소 하나로 — 프론트가 /api/* 를 백엔드로 넘긴다. 새 회원가입은 닫는다(있는 계정만 로그인)
  export NEXT_PUBLIC_API_BASE="/api" API_PROXY_TARGET="http://127.0.0.1:8000" REGISTRATION_OPEN=false PUBLIC_DEMO=true
  # 공개 주소로 과금 경로를 열지 않는다 — 주소를 아는 누구나 처리·질문을 돌릴 수 있다(코드 리뷰 2026-10-12)
  [ "$ENGINE" = cloud ] && { echo "❌ 공개 시연은 onprem 또는 mock만 — cloud(OpenRouter 과금)는 공개 주소로 열지 않습니다"; exit 2; }
  echo "▶ 공개 시연 모드 — API는 같은 주소의 /api, 회원가입 닫힘, API 문서 닫힘"
  echo "   ⚠ 시연 계정 비밀번호가 저장소 스크립트에 적힌 기본값이면 바꾸고 여세요"
fi
if [ "$ENGINE" = onprem ]; then
  # 온프레미스: 모든 LLM 역할·임베딩을 Windows 호스트의 Ollama로. 키를 비워 실수로도 OpenRouter 과금이 나지 않게 한다
  OLLAMA_V1="${OLLAMA_V1:-http://${OLLAMA_HOST_ADDR:-host.docker.internal}:11434/v1}"
  export LLM_PROVIDER=openrouter OPENROUTER_API_KEY="" LOCAL_API_KEY=ollama     LLM_BASE_URL_BULK="$OLLAMA_V1" LLM_BASE_URL_JUDGE="$OLLAMA_V1"     LLM_MODEL_BULK="${ONPREM_MODEL:-qwen3.5:9b}" LLM_MODEL_JUDGE="${ONPREM_MODEL_PRIMARY:-${ONPREM_MODEL:-qwen3.5:9b}}"     LOCAL_REASONING_EFFORT="${ONPREM_REASONING-none}"     EMBEDDING_PROVIDER=local EMBEDDING_BASE_URL="$OLLAMA_V1" EMBEDDING_MODEL=bge-m3 RERANK_PROVIDER=none
  curl -sf -m3 "${OLLAMA_V1%/v1}/api/version" >/dev/null || echo "⚠  Ollama(${OLLAMA_V1%/v1})에 닿지 않습니다 — Windows에서 Ollama가 켜져 있는지 확인하세요(보기는 되지만 처리·질문이 실패합니다)"
  echo "▶ 로컬 모델 — $LLM_MODEL_BULK (사고 ${LOCAL_REASONING_EFFORT:-설정 안 함}) · 임베딩 bge-m3 · 과금 0"
  # 사고 모드가 없는 모델(gemma 등)은 ONPREM_REASONING= (빈 값)으로 — 그러면 reasoning_effort를 보내지 않는다
elif [ "$ENGINE" = cloud ]; then
  # 미완료 문서를 기동하자마자 다시 처리하지 않는다(RESUME_JOBS_ON_STARTUP=0) — onprem으로 끊긴 묶음을 cloud로 띄우면 승인 없이
  # 과금이 시작됐다(코드 리뷰 2026-10-12). 이어서 처리하려면 그 문서를 다시 올리면 된다(끝난 청크는 건너뜀)
  export LLM_PROVIDER=openrouter EMBEDDING_PROVIDER=openrouter EMBEDDING_MODEL=bge-m3     RERANK_PROVIDER=openrouter RERANK_MODEL=cohere/rerank-v3.5 RESUME_JOBS_ON_STARTUP=0 WEB_SEARCH_PROVIDER="${WEB_SEARCH_PROVIDER:-openrouter}" \
    STT_PROVIDER="${STT_PROVIDER:-openrouter}"   # 녹음 전사도 같은 키(gpt-4o-mini-transcribe, 시간당 약 $0.005)
  echo "⚠  OpenRouter 모드 — 문서 처리·카드 생성·질문하기가 과금됩니다(.env의 키 사용). 미완료 문서는 자동으로 이어 처리하지 않습니다"
else
  echo "▶ mock — 보기만(LLM 호출 0건)"
fi
(cd "$ROOT/backend" && "$UV" run --frozen alembic upgrade head >/dev/null)

# set -u에서 PID가 정해지기 전에 끝나도(백엔드 대기 실패·Ctrl+C) 정리가 돌게 — 예전엔 unbound 오류로 백엔드가 고아로 남았다
cleanup() { for p in ${BACK_PID:-} ${FRONT_PID:-}; do kill -- -"$p" 2>/dev/null || { pkill -P "$p" 2>/dev/null; kill "$p" 2>/dev/null; } || true; done; }
trap cleanup EXIT INT TERM

# BIND_HOST: 기본 127.0.0.1. 포트를 게시한 일회용 컨테이너에서 띄울 때만 0.0.0.0(호스트 쪽은 127.0.0.1로만 게시 — LOCALRUN.md)
BIND="${BIND_HOST:-127.0.0.1}"
# setsid(프로세스 묶음 — Ctrl+C로 자식까지 내린다)는 macOS에 없다. 없으면 그냥 띄우고 정리는 PID로
SETSID="$(command -v setsid || true)"
echo "▶ 백엔드 :8000  (DB $DB, 로그 .run/backend.log)"
(cd "$ROOT/backend" && exec $SETSID "$UV" run --frozen uvicorn app.main:app --host "$BIND" --port 8000 >"$RUN/backend.log" 2>&1) &
BACK_PID=$!
for _ in $(seq 1 40); do curl -sf -o /dev/null localhost:8000/health && break; sleep 1; done
curl -sf -o /dev/null localhost:8000/health || { echo "❌ 백엔드 응답 없음 — .run/backend.log 확인"; exit 1; }

echo "▶ 프론트 :3001  (로그 .run/frontend.log)"
(cd "$ROOT/frontend" && exec $SETSID npm run dev -- -H "$BIND" >"$RUN/frontend.log" 2>&1) &
FRONT_PID=$!
for _ in $(seq 1 60); do curl -sf -o /dev/null localhost:3001/login && break; sleep 1; done
curl -sf -o /dev/null localhost:3001/login || { echo "❌ 프론트 응답 없음 — .run/frontend.log 확인"; exit 1; }

if [ "$SEED" = 1 ]; then
  echo "▶ 예시 문서 올리기(데모 계정 demo@synapse.dev)"
  (cd "$ROOT/backend" && "$UV" run --frozen python devtools/seed_sample.py) \
    || echo "⚠  시드 실패 — 서버는 계속 떠 있습니다. 다시: cd backend && uv run python devtools/seed_sample.py"
fi

echo "✅ http://localhost:3001  ($SET · $ENGINE )   Ctrl+C로 종료"
wait

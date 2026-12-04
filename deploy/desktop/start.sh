#!/usr/bin/env bash
# Synapse 데스크탑 운영 — 켜기. WSL에서: bash deploy/desktop/start.sh   (Windows에서는 start.bat 더블클릭)
#
# 1) desktop.env 준비(처음이면 예시를 복사하고 JWT_SECRET 생성) → 2) DB(synapse_prod) 만들기·마이그레이션
# 3) 프론트 빌드(코드나 설정이 바뀌었을 때만) → 4) 백엔드·프론트를 127.0.0.1에만 띄움 → 5) 터널을 열고 공개 주소를 보여 줌
# 로그: deploy/desktop/logs/. 끄기: stop.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ENV_FILE="$HERE/desktop.env"
LOGS="$HERE/logs"
mkdir -p "$LOGS"

say() { printf '\n== %s\n' "$*"; }
fail() { printf '\n!! %s\n' "$*" >&2; exit 1; }

# --- 1) 설정 -----------------------------------------------------------------------------------------------
if [ ! -f "$ENV_FILE" ]; then
  cp "$HERE/desktop.env.example" "$ENV_FILE"
  sed -i "s|^JWT_SECRET=.*|JWT_SECRET=$(openssl rand -hex 32)|" "$ENV_FILE"
  sed -i "s|__ROOT__|$ROOT|" "$ENV_FILE"   # 저장소 위치(원본 파일 폴더 절대경로)
  chmod 600 "$ENV_FILE"
  say "desktop.env를 만들었습니다. OPENROUTER_API_KEY를 넣은 뒤 다시 실행하세요: $ENV_FILE"
  exit 1
fi
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
[ -n "${OPENROUTER_API_KEY:-}" ] || fail "desktop.env에 OPENROUTER_API_KEY가 비어 있습니다"
[ "${#JWT_SECRET}" -ge 32 ] || fail "desktop.env의 JWT_SECRET이 32자보다 짧습니다"
TUNNEL="${TUNNEL:-cloudflared}"

# 이미 떠 있으면 두 번 띄우지 않는다(같은 포트·같은 DB에 백엔드 둘 = 백그라운드 처리가 두 번 돈다)
if curl -fs -o /dev/null http://127.0.0.1:8000/health || curl -fs -o /dev/null http://127.0.0.1:3001; then
  fail "이미 켜져 있습니다(8000 또는 3001 사용 중). 먼저 stop.sh — 개발 서버가 떠 있어도 이렇게 됩니다"
fi

# --- 2) DB -------------------------------------------------------------------------------------------------
say "DB 확인"
pg_isready -q -h localhost -p 5432 || fail "Postgres(:5432)가 꺼져 있습니다 — WSL에서: sudo service postgresql start"
DBNAME="${DATABASE_URL##*/}"
if ! PGPASSWORD=synapse psql -h localhost -U synapse -d postgres -tAc "select 1 from pg_database where datname='$DBNAME'" | grep -q 1; then
  PGPASSWORD=synapse createdb -h localhost -U synapse "$DBNAME"
  PGPASSWORD=synapse psql -q -h localhost -U synapse -d "$DBNAME" -c "create extension if not exists vector"
  echo "새 DB: $DBNAME"
fi
mkdir -p "$STORAGE_DIR"
# 스키마가 바뀌는 켜기면 마이그레이션 직전에 백업(되돌릴 곳 — 코드는 git, DB는 덤프)
if ! (cd "$ROOT/backend" && .venv/bin/alembic current 2>/dev/null | grep -q "(head)"); then
  say "마이그레이션 전 백업"
  bash "$HERE/backup.sh" pre-migrate || fail "백업 실패 — 마이그레이션을 하지 않고 멈춥니다"
fi
(cd "$ROOT/backend" && .venv/bin/alembic upgrade head >"$LOGS/migrate.log" 2>&1) || fail "마이그레이션 실패 — $LOGS/migrate.log"

# --- 3) 프론트 빌드 ---------------------------------------------------------------------------------------
# 같은 출처: 화면은 /api/* 로 부르고, next.config의 rewrites가 백엔드로 넘긴다. 둘 다 빌드 때 굳으므로 바뀌면 다시 빌드한다
# NEXT_PUBLIC_OPERATOR_CONTACT(desktop.env)도 빌드 때 굳는다 — 문의처만 바꿔도 다시 빌드되게 STAMP에 넣는다
export NEXT_PUBLIC_API_BASE=/api API_PROXY_TARGET=http://127.0.0.1:8000
STAMP="$(cd "$ROOT" && git rev-parse HEAD)-$(cd "$ROOT" && git status --porcelain frontend | md5sum | cut -c1-8)-$NEXT_PUBLIC_API_BASE-$API_PROXY_TARGET-${NEXT_PUBLIC_OPERATOR_CONTACT:-}"
if [ "$(cat "$HERE/.frontend-build" 2>/dev/null)" != "$STAMP" ] || [ ! -f "$ROOT/frontend/.next/BUILD_ID" ]; then
  say "프론트 빌드(수 분)"
  (cd "$ROOT/frontend" && npm run build >"$LOGS/frontend-build.log" 2>&1) || fail "프론트 빌드 실패 — $LOGS/frontend-build.log"
  # standalone 서버는 정적 파일을 옆에 두어야 한다(Next 문서: output standalone)
  rm -rf "$ROOT/frontend/.next/standalone/.next/static" "$ROOT/frontend/.next/standalone/public"
  cp -r "$ROOT/frontend/.next/static" "$ROOT/frontend/.next/standalone/.next/static"
  [ -d "$ROOT/frontend/public" ] && cp -r "$ROOT/frontend/public" "$ROOT/frontend/.next/standalone/public"
  echo "$STAMP" >"$HERE/.frontend-build"
fi

# --- 4) 백엔드·프론트 ---------------------------------------------------------------------------------------
# 지난번 로그는 .1로 한 세대만 남긴다 — '백엔드가 멈췄습니다' 뒤 다시 켜도 원인 로그가 남고, 파일이 끝없이 커지지 않는다
for f in backend frontend tunnel; do if [ -s "$LOGS/$f.log" ]; then mv -f "$LOGS/$f.log" "$LOGS/$f.log.1"; fi; done
# 백엔드는 프로세스 하나(--workers 1) — 문서 처리 스레드·실행 취소·사용량 집계가 한 프로세스 안에 있다고 가정한다
say "백엔드 켜기"
# exec setsid: 하위 셸이 곧 그 서버가 되어 pid 파일이 진짜 서버(새 프로세스 묶음의 대표)를 가리키고, 이 창의 출력을 붙잡지 않는다
(cd "$ROOT/backend" && exec setsid .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 \
  --timeout-graceful-shutdown 20 >"$LOGS/backend.log" 2>&1 </dev/null) &
echo $! >"$HERE/.backend.pid"
for _ in $(seq 1 40); do curl -fs -o /dev/null http://127.0.0.1:8000/health && break; sleep 1; done
curl -fs -o /dev/null http://127.0.0.1:8000/health || fail "백엔드가 뜨지 않았습니다 — $LOGS/backend.log"

say "프론트 켜기"
(cd "$ROOT/frontend/.next/standalone" && HOSTNAME=127.0.0.1 PORT=3001 exec setsid node server.js >"$LOGS/frontend.log" 2>&1 </dev/null) &
echo $! >"$HERE/.frontend.pid"
for _ in $(seq 1 40); do curl -fs -o /dev/null http://127.0.0.1:3001 && break; sleep 1; done
curl -fs -o /dev/null http://127.0.0.1:3001/api/health || fail "프론트 → 백엔드 연결 실패 — $LOGS/frontend.log"

# --- 5) 터널 -----------------------------------------------------------------------------------------------
URL=""
case "$TUNNEL" in
  cloudflared)
    command -v cloudflared >/dev/null || fail "cloudflared가 없습니다 — deploy/desktop/README.md '터널 설치' 참고"
    say "Cloudflare 임시 터널 열기"
    (exec setsid cloudflared tunnel --no-autoupdate --url http://127.0.0.1:3001 >"$LOGS/tunnel.log" 2>&1 </dev/null) &
    echo $! >"$HERE/.tunnel.pid"
    for _ in $(seq 1 30); do
      URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOGS/tunnel.log" | head -1 || true)"
      [ -n "$URL" ] && break; sleep 1
    done
    [ -n "$URL" ] || fail "터널 주소를 받지 못했습니다 — $LOGS/tunnel.log"
    ;;
  tailscale-serve|tailscale)
    # tailscale-serve = 내 tailnet 안에서만(태블릿에도 Tailscale 앱을 켜야 열린다 — 인터넷에는 안 보인다, 추천)
    # tailscale       = Funnel, 인터넷 누구나 주소로 열 수 있다(이용 코드·가입 상한이 막는다)
    command -v tailscale >/dev/null || fail "tailscale이 없습니다 — deploy/desktop/README.md '터널 설치' 참고"
    MODE=$([ "$TUNNEL" = tailscale ] && echo funnel || echo serve)
    say "Tailscale $MODE 열기"
    # tailnet에서 Serve·HTTPS가 꺼져 있으면 켜는 주소를 찍고 기다리며 멈춘다 — 20초만 기다리고 그 주소를 보여 준다
    timeout 20 tailscale "$MODE" --bg 3001 >"$LOGS/tunnel.log" 2>&1 || true
    if grep -q "not enabled" "$LOGS/tunnel.log"; then
      fail "Tailscale $MODE이(가) 이 계정에서 꺼져 있습니다. 아래 주소에서 켠 뒤 다시 실행하세요:
    $(grep -oE 'https://login\.tailscale\.com/[^ ]+' "$LOGS/tunnel.log" | head -1)"
    fi
    if grep -q "Access denied" "$LOGS/tunnel.log"; then
      fail "이 리눅스 사용자에게 Tailscale 설정 권한이 없습니다. 한 번만 실행한 뒤 다시 켜세요:
    sudo tailscale set --operator=\$USER"
    fi
    timeout 10 tailscale "$MODE" status 2>/dev/null | grep -q 3001 || fail "tailscale $MODE 실패 — $LOGS/tunnel.log"
    URL="$(grep -oE 'https://[a-zA-Z0-9.-]+\.ts\.net' "$LOGS/tunnel.log" | head -1 || true)"
    [ -n "$URL" ] || URL="https://$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
    ;;
  none) ;;
  *) fail "TUNNEL은 tailscale-serve|tailscale|cloudflared|none" ;;
esac

say "켜졌습니다"
echo "  이 PC:   http://localhost:3001"
[ -n "$URL" ] && echo "  태블릿:  $URL" && echo "$URL" >"$HERE/.public-url"
echo "  로그:    $LOGS"
echo "  끄기:    bash deploy/desktop/stop.sh"

# --wait(start.bat): 이 창을 붙잡고 있는다 — WSL은 붙은 창이 없으면 배경 프로세스째 꺼질 수 있다. Ctrl+C·창 닫기 = 끄기
if [ "${1:-}" = "--wait" ]; then
  trap 'bash "$HERE/stop.sh"; exit 0' INT TERM HUP
  echo
  echo "  이 창을 열어 두세요. Ctrl+C 또는 창 닫기 = 끄기"
  while kill -0 "$(cat "$HERE/.backend.pid")" 2>/dev/null; do sleep 5; done
  echo "!! 백엔드가 멈췄습니다 — $LOGS/backend.log"
  bash "$HERE/stop.sh"
fi

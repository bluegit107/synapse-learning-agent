#!/usr/bin/env bash
# Synapse 데스크탑 운영 — 끄기. 터널 → 프론트 → 백엔드 순서(바깥 입구부터 닫는다). DB·파일은 그대로 남는다.
# 백엔드는 SIGTERM으로 끝낸다 — 진행 중이던 문서 처리는 다음 start.sh 때 이어서 한다(RESUME_JOBS_ON_STARTUP).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

stop_pid() {   # 프로세스 묶음(setsid로 띄운 그룹)째 끝낸다 — npx·next-server 자식까지
  local f="$HERE/.$1.pid"
  [ -f "$f" ] || return 0
  local pid; pid="$(cat "$f")"
  if kill -0 "$pid" 2>/dev/null; then
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
    for _ in $(seq 1 25); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -0 "$pid" 2>/dev/null && kill -KILL -- "-$pid" 2>/dev/null
    echo "꺼짐: $1"
  fi
  rm -f "$f"
}

if command -v tailscale >/dev/null && grep -q '^TUNNEL=tailscale' "$HERE/desktop.env" 2>/dev/null; then
  tailscale funnel reset >/dev/null 2>&1
  tailscale serve reset >/dev/null 2>&1
  echo "꺼짐: tunnel(tailscale)"
fi
RAN=0; [ -f "$HERE/.backend.pid" ] && RAN=1   # 실제로 켜져 있던 것을 끌 때만 백업(두 번 눌러 백업이 쌓이지 않게)
stop_pid tunnel
stop_pid frontend
stop_pid backend
rm -f "$HERE/.public-url"
# 끈 뒤(쓰기가 멈춘 상태) 백업 — 최근 7개만. 실패해도 끄기는 끝난 것
if [ "$RAN" = 1 ]; then bash "$HERE/backup.sh" stop || echo "!! 백업 실패 — 직접: bash deploy/desktop/backup.sh"; fi

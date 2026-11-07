#!/usr/bin/env bash
# 배포 이미지 빌드 → tar로 묶어 dist/synapse-windows/ 에 원터치 실행 번들 생성
#
#   ./scripts/export-images.sh
#   → dist/synapse-windows/ 폴더를 Windows로 복사 → start.bat 더블클릭 (seed.bat = 예시 문서 포함)
#
# NEXT_PUBLIC_API_BASE는 프론트 번들에 빌드 시점에 박힌다. 기본 http://localhost:8000
# (브라우저와 Docker가 같은 Windows PC). 다른 PC에서 접속하려면:
#   NEXT_PUBLIC_API_BASE=http://192.168.0.10:8000 ./scripts/export-images.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/dist/synapse-windows"
cd "$ROOT"

echo "▶ 이미지 빌드 (backend, frontend)"
# JWT_SECRET은 실행 시점 값이다(start.bat이 생성). 빌드에는 쓰이지 않지만 compose 보간이 요구해서 자리값을 준다.
JWT_SECRET=build-time-unused NEXT_PUBLIC_API_BASE="${NEXT_PUBLIC_API_BASE:-http://localhost:8000}" \
  docker compose -f docker-compose.deploy.yml build

rm -rf "$OUT" && mkdir -p "$OUT"
echo "▶ 이미지 저장 (pgvector 포함 — Windows에서 인터넷 없이도 뜨게)"
docker pull -q pgvector/pgvector:pg16 >/dev/null || true
docker save -o "$OUT/synapse-images.tar" synapse-backend:local synapse-frontend:local pgvector/pgvector:pg16

# Windows 쪽에는 소스가 없으므로 build: 절을 뺀 compose를 둔다(이미지만으로 기동).
python3 - "$ROOT/docker-compose.deploy.yml" "$OUT/docker-compose.yml" <<'PY'
import re, sys
src = open(sys.argv[1], encoding="utf-8").read()
src = re.sub(r"\n    build:\n      context: [^\n]+\n      args:\n(        [^\n]+\n)+", "\n", src)
src = re.sub(r"\n    build: [^\n]+", "", src)
open(sys.argv[2], "w", encoding="utf-8").write(src)
PY
# CRLF 변환: 이미 CRLF인 줄(.gitattributes의 *.bat eol=crlf)에 \r을 또 붙이지 않는다.
for f in start.bat stop.bat seed.bat; do sed 's/\r*$/\r/' "deploy/windows/$f" > "$OUT/$f"; done
sed 's/\r*$/\r/' deploy/deploy.env.example > "$OUT/deploy.env.example"
sed 's/\r*$/\r/' deploy/windows/README.txt > "$OUT/README.txt"
# start.bat이 이 값이 바뀌었을 때만 docker load를 다시 한다(새 릴리스 반영).
RELEASE="$(date +%Y%m%d-%H%M)-$(git rev-parse --short HEAD 2>/dev/null || echo nogit)"
printf '%s\r\n' "$RELEASE" > "$OUT/release.txt"

du -sh "$OUT"/*
echo "릴리스: $RELEASE"
echo "✅ $OUT 를 Windows로 복사 → Docker Desktop 켜고 start.bat(또는 seed.bat) 더블클릭"

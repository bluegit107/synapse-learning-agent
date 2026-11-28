#!/usr/bin/env bash
# Synapse 데스크탑 운영 — 백업. DB(pg_dump 사용자 정의 형식) + 올린 파일(storage)을 backups/prod/에 남기고 최근 KEEP개만 둔다.
# start.sh가 마이그레이션 직전(스키마가 바뀔 때만)에, stop.sh가 끈 뒤에 부른다. 직접: bash deploy/desktop/backup.sh [이유]
# 되돌리기: pg_restore -h localhost -U synapse -d <빈 DB> --no-owner <파일.dump>  ·  파일은 tar -xzf <파일.tgz> -C <ROOT>
# 시험할 때는 BACKUP_DB·BACKUP_STORAGE·BACKUP_DIR로 개발 DB·임시 폴더를 가리킨다(운영 DB를 건드리지 않고).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
REASON="${1:-manual}"
KEEP="${BACKUP_KEEP:-7}"

env_val() { grep -E "^$1=" "$HERE/desktop.env" 2>/dev/null | tail -1 | cut -d= -f2- || true; }
DB="${BACKUP_DB:-$(env_val DATABASE_URL)}"
DB="${DB##*/}"
STORAGE="${BACKUP_STORAGE:-$(env_val STORAGE_DIR)}"
case "$STORAGE" in /*) ;; ?*) STORAGE="$ROOT/$STORAGE" ;; esac
OUT="${BACKUP_DIR:-$ROOT/backups/prod}"
[ -n "$DB" ] || { echo "!! 백업: DB 이름을 모릅니다(desktop.env DATABASE_URL)" >&2; exit 1; }
mkdir -p "$OUT"
chmod 700 "$OUT"
STAMP="$(date +%Y%m%d-%H%M%S)-$REASON"

# 쓰는 도중 꺼져도 반쪽 파일이 '최신 백업'으로 남지 않게 임시 이름으로 쓰고 끝나면 옮긴다
PGPASSWORD=synapse pg_dump -h localhost -U synapse -Fc -f "$OUT/.$DB-$STAMP.dump.part" "$DB"
mv "$OUT/.$DB-$STAMP.dump.part" "$OUT/$DB-$STAMP.dump"
if [ -n "$STORAGE" ] && [ -d "$STORAGE" ]; then
  tar -czf "$OUT/.storage-$STAMP.tgz.part" -C "$(dirname "$STORAGE")" "$(basename "$STORAGE")"
  mv "$OUT/.storage-$STAMP.tgz.part" "$OUT/storage-$STAMP.tgz"
fi
rm -f "$OUT"/.*.part

# 최근 KEEP개만(이름이 시각 순)
ls -1 "$OUT"/"$DB"-*.dump 2>/dev/null | sort | head -n -"$KEEP" | xargs -r rm -f
ls -1 "$OUT"/storage-*.tgz 2>/dev/null | sort | head -n -"$KEEP" | xargs -r rm -f
echo "백업: $OUT/$DB-$STAMP.dump ($(du -h "$OUT/$DB-$STAMP.dump" | cut -f1))"

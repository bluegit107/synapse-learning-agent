"""이용 코드 발급·조회·폐기(alembic 0030) — 사용자 피드백 명령. 관리자 화면은 없다(열지 않으면 뚫릴 일도 없다).

사용(저장소 루트에서, DATABASE_URL로 대상 DB를 고른다 — 배포 DB면 그 주소):
  cd backend
  uv run python devtools/access_codes.py create --note "11/18 수업 시연" [--count 3] [--uses 1] [--days 30] [--valid-days 14] [--plan beta]
  uv run python devtools/access_codes.py list
  uv run python devtools/access_codes.py revoke <끝 4자리 또는 id> [--with-grants]
  uv run python devtools/access_codes.py grant  --email me@example.com [--days 30]     # 코드 없이 직접 권한
  uv run python devtools/access_codes.py revoke-user --email someone@example.com       # 그 계정의 권한을 모두 끊는다
  uv run python devtools/access_codes.py users                                         # 계정·권한 현황

  --uses        코드 하나를 몇 계정이 쓸 수 있나(기본 1)
  --days        등록한 날부터 이용 기간(없으면 기한 없음)
  --valid-days  코드 자체의 유효 기간 — 이 뒤로는 등록할 수 없다(없으면 계속)

코드 원문은 만들 때 이 터미널에 **한 번만** 찍힌다(DB에는 해시만). 저장소·채팅에 남기지 않는다.
"""
from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.agents import access
from app.db import SessionLocal
from app.models import AccessGrant, User


def _when(t: datetime | None) -> str:
    return t.astimezone().strftime("%Y-%m-%d %H:%M") if t else "-"


def _state(c, now: datetime) -> str:
    if c.revoked_at:
        return "폐기"
    if c.expires_at and c.expires_at <= now:
        return "만료"
    return "소진" if c.used_count >= c.max_uses else "유효"


def main() -> int:
    ap = argparse.ArgumentParser(description="이용 코드 발급·조회·폐기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--count", type=int, default=1)
    c.add_argument("--uses", type=int, default=1)
    c.add_argument("--days", type=int, default=None)
    c.add_argument("--valid-days", type=int, default=None)
    c.add_argument("--plan", default="beta", choices=access.PLANS)
    c.add_argument("--note", default=None)
    sub.add_parser("list")
    r = sub.add_parser("revoke")
    r.add_argument("code")
    r.add_argument("--with-grants", action="store_true", help="그 코드로 얻은 권한도 끊는다")
    g = sub.add_parser("grant")
    g.add_argument("--email", required=True)
    g.add_argument("--days", type=int, default=None)
    g.add_argument("--plan", default="beta", choices=access.PLANS)
    ru = sub.add_parser("revoke-user")
    ru.add_argument("--email", required=True)
    sub.add_parser("users")
    args = ap.parse_args()
    now = datetime.now(UTC)

    with SessionLocal() as db:
        if args.cmd == "create":
            codes = access.create_codes(db, count=args.count, plan=args.plan, max_uses=args.uses, grant_days=args.days,
                                        valid_days=args.valid_days, note=args.note)
            db.commit()
            print(f"✅ 코드 {len(codes)}개 — 요금제 {args.plan} · 코드당 {args.uses}계정 · "
                  f"이용 {f'{args.days}일' if args.days else '기한 없음'} · "
                  f"등록 마감 {f'{args.valid_days}일 뒤' if args.valid_days else '없음'}")
            print("   원문(한 번만 표시):")
            for code in codes:
                print(f"   {code}")
        elif args.cmd == "list":
            rows = access.list_codes(db)
            print(f"{'끝자리':<6} {'상태':<4} {'사용':<7} {'요금제':<5} {'이용 기간':<8} {'등록 마감':<16} {'만든 때':<16} 메모")
            for c in rows:
                print(f"{c.hint:<8} {_state(c, now):<4} {c.used_count}/{c.max_uses:<5} {c.plan:<6} "
                      f"{(str(c.grant_days) + '일') if c.grant_days else '없음':<10} {_when(c.expires_at):<18} "
                      f"{_when(c.created_at):<18} {c.note or ''}")
            print(f"— 코드 {len(rows)}개 · id로 폐기하려면: {', '.join(f'{c.hint}={c.id}' for c in rows[:3])}{' …' if len(rows) > 3 else ''}")
        elif args.cmd == "revoke":
            try:
                n = access.revoke_code(db, args.code, with_grants=args.with_grants)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 2
            db.commit()
            print(f"{'✅' if n else '⚠'} 폐기한 코드 {n}개" + (" (권한도 끊음)" if n and args.with_grants else ""))
            return 0 if n else 1
        elif args.cmd == "grant":
            try:
                grant = access.grant_user(db, args.email, plan=args.plan, days=args.days)
            except LookupError:
                print(f"없는 계정: {args.email} — 먼저 가입(또는 devtools/create_account.py)", file=sys.stderr)
                return 1
            db.commit()
            print(f"✅ {args.email} — {grant.plan} · 만료 {_when(grant.expires_at)}")
        elif args.cmd == "revoke-user":
            try:
                n = access.revoke_user(db, args.email)
            except LookupError:
                print(f"없는 계정: {args.email}", file=sys.stderr)
                return 1
            db.commit()
            print(f"✅ {args.email} — 권한 {n}개를 끊었다(계정·데이터는 그대로, 기능만 잠긴다)")
        elif args.cmd == "users":
            users = db.scalars(select(User).order_by(User.created_at)).all()
            for u in users:
                grant = access.current_grant(db, u.id, now=now)
                total = len(db.scalars(select(AccessGrant.id).where(AccessGrant.user_id == u.id)).all())
                state = f"{grant.plan}({grant.source}) ~{_when(grant.expires_at)}" if grant else ("권한 끊김/만료" if total else "코드 없음")
                print(f"{u.email:<36} 가입 {_when(u.created_at)}  마지막 로그인 {_when(u.last_login_at)}  {state}")
            n = access.counts(db, now=now)
            print(f"— 계정 {n['users']}개 · 이용 중 {n['users_with_access']}개 · 코드 {n['codes']}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

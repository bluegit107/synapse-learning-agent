"""시연·테스트 계정 만들기(시연 준비, 2026-10-14) — 회원가입이 닫혀 있어도(REGISTRATION_OPEN=false) DB에 직접 만든다.

사용(저장소 루트, DATABASE_URL로 대상 DB를 고른다):
  DATABASE_URL=postgresql+psycopg://synapse:synapse@localhost:5433/synapse_w08 \\
    cd backend && uv run python devtools/create_account.py --email w08-demo@synapse.dev [--name "시연"]
비밀번호는 묻거나(--prompt) 새로 만들어 이 터미널에 **한 번만** 찍는다 — 저장소·채팅에 남기지 말고 로컬 메모(git 밖)에 적는다.
제3자 전송 동의는 여기서 대신 넣지 않는다 — 처음 로그인하면 동의 화면이 나온다(본인 동의).
이미 있는 이메일이면 아무것도 바꾸지 않는다(--reset-password로만 비밀번호를 바꾼다).
"""
from __future__ import annotations

import argparse
import getpass
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.security import hash_password
from app.db import SessionLocal
from app.models import User, UserSettings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--name", default=None)
    ap.add_argument("--prompt", action="store_true", help="비밀번호를 직접 입력")
    ap.add_argument("--reset-password", action="store_true", help="이미 있는 계정의 비밀번호만 바꾼다")
    args = ap.parse_args()
    email = args.email.strip().lower()
    password = getpass.getpass("비밀번호: ") if args.prompt else secrets.token_urlsafe(12)
    if len(password) < 8:
        print("비밀번호는 8자 이상", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user and not args.reset_password:
            print(f"이미 있는 계정: {email} — 바꾸지 않았다(비밀번호를 바꾸려면 --reset-password)")
            return 0
        if user:
            user.password_hash = hash_password(password)
        else:
            user = User(email=email, password_hash=hash_password(password), display_name=args.name)
            db.add(user)
            db.flush()
            db.add(UserSettings(user_id=user.id))  # 기본 desired_retention=0.90 — /auth/register와 같다
        db.commit()
    print(f"✅ {email} {'비밀번호 변경' if args.reset_password else '생성'}")
    if not args.prompt:
        print(f"   비밀번호(한 번만 표시): {password}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

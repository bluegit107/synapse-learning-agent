"""계정 직접 삭제(11-28 법·정책 검토 — 개인정보 보호법 제36조 삭제 요구를 사용자 피드백 없이 바로).

DB는 users 행 하나를 지우면 외래 키 CASCADE로 전부 지워진다(문서·원자문서·카드·복습·녹음·필기·질문 기록·동의·시간표…).
비용 기록(llm_calls)만 user_id가 비워진 채 남는다(SET NULL — 누구 것인지 알 수 없는 서비스 전체 비용 집계용).
파일: 올린 원본(내용 해시로 저장 — 다른 계정이 같은 파일을 쓰면 남긴다)과 개발용 녹음 오디오 폴더.
처리 중인 자료가 있으면 지우지 않는다(백그라운드 작업이 지운 행에 쓰려 한다) — 취소하거나 끝난 뒤에.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.pipeline import is_active
from app.config import get_settings
from app.models import Recording, SourceDocument, User


class Busy(Exception):
    pass


class WrongConfirm(ValueError):
    pass


def delete_account(db: Session, user_id: UUID, confirm_email: str) -> None:
    user = db.get(User, user_id)
    if user is None:
        raise LookupError("user")
    if confirm_email.strip().lower() != user.email.strip().lower():
        raise WrongConfirm("email does not match")
    docs = list(db.scalars(select(SourceDocument).where(SourceDocument.user_id == user_id)))
    if any(is_active(d.id) for d in docs):
        raise Busy("documents are being processed")
    paths = {d.storage_path for d in docs if d.storage_path}
    rec_ids = list(db.scalars(select(Recording.id).where(Recording.user_id == user_id)))
    db.delete(user)
    db.flush()
    shared = set(db.scalars(select(SourceDocument.storage_path).where(SourceDocument.storage_path.in_(paths)))) if paths else set()
    db.commit()
    for p in paths - shared:
        Path(p).unlink(missing_ok=True)
    root = Path(get_settings().storage_dir) / "recordings"
    for rid in rec_ids:
        shutil.rmtree(root / str(rid), ignore_errors=True)

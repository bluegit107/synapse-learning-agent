"""제3자 전송 동의 판정 — API 게이트와 백그라운드 처리 큐가 같은 규칙을 쓴다.

동의 = kind별 **가장 최근** 행이 granted=true이고 version이 현재 동의 문구 버전(CONSENT_VERSION)과 같다.
문구가 바뀌면 이전 동의는 효력이 없다 — 사용자는 새 문구를 보고 다시 동의해야 한다.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Consent

LLM_THIRD_PARTY = "llm_third_party"   # 사용자 문서를 외부 LLM·임베딩 API(OpenRouter 경유)로 보낸다


def latest(db: Session, user_id: UUID, kind: str = LLM_THIRD_PARTY) -> Consent | None:
    return db.scalar(
        select(Consent).where(Consent.user_id == user_id, Consent.kind == kind)
        .order_by(Consent.created_at.desc(), Consent.id.desc()).limit(1)
    )


def has_llm_consent(db: Session, user_id: UUID) -> bool:
    row = latest(db, user_id)
    return bool(row and row.granted and row.version == get_settings().effective_consent_version())


def record(db: Session, user_id: UUID, kind: str, granted: bool, version: str) -> Consent:
    # 현재 상태 = 가장 최근 행(created_at)이라, 시스템 시계가 한때 앞서 있었으면 그때 쓴 행이 '미래'로 남아 새 동의가 영영 묻힌다
    # (노트북 시계가 9시간 앞섰던 동안 철회 → 시계가 돌아온 뒤 동의가 반영되지 않음, 2026-10-15). 새 행은 항상 직전 행보다 뒤로 기록한다
    now = datetime.now(UTC)
    prev = latest(db, user_id, kind)
    if prev is not None and prev.created_at is not None and prev.created_at >= now:
        now = prev.created_at + timedelta(microseconds=1)
    row = Consent(user_id=user_id, kind=kind, granted=granted, version=version, created_at=now)
    db.add(row)
    return row

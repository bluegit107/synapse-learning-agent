"""수업 정보(alembic 0026) — 녹음 전사에서 과제·시험·공지·교수님 팁·일정 변경을 뽑아 노트북마다 따로 관리한다.

로비 도우미는 자료 원문 대신 이것을 본다("강화학습개론 저번 수업 과제 뭐였지?"). 녹음을 마치거나 전사를 가져오면 뒤에서 한 번 뽑는다
(COURSE_INFO_AUTO, bulk LLM 1~몇 회 — 1시간 강의 ≈ 1.5만 토큰). 같은 과제가 다시 언급되면 같은 항목을 고치고 history에 이전 내용을 남긴다.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import planning
from app.agents._shared import default_llm_provider, llm_call_row
from app.agents.consent import has_llm_consent
from app.agents.lecture import quote_in
from app.agents.usage import UsageLimitError, ensure_budget, next_utc_midnight, service_budget_exhausted
from app.config import get_settings
from app.core import course_info as rules
from app.core.dates import resolve as resolve_date
from app.core.llm import LLMProvider, StructuredOutputError
from app.db import SessionLocal
from app.models import Collection, CourseItem, Recording, TranscriptSegment
from app.schemas import CourseItemOut, CourseItemsOut, CourseMentionOut

log = logging.getLogger(__name__)
AGENT = "course_info"
_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="course-info")


def _out(it: CourseItem) -> CourseItemOut:
    past = [CourseMentionOut(recording_id=h.get("recording_id"), t_ms=h.get("t_ms"), page=h.get("page"),
                             said_on=h.get("said_on"), quote=h.get("quote") or "") for h in it.history or []]
    now = CourseMentionOut(recording_id=it.recording_id, t_ms=it.t_ms, page=it.page, said_on=it.said_on, quote=it.quote)
    return CourseItemOut(id=it.id, collection_id=it.collection_id, kind=it.kind, title=it.title, detail=it.detail,
                         due_text=it.due_text, due_date=it.due_date, quote=it.quote, origin=it.origin,
                         recording_id=it.recording_id, t_ms=it.t_ms, page=it.page, said_on=it.said_on,
                         updates=len(it.history or []), mentions=[*past, now])


def _said_on(r: Recording) -> date:
    """그 말을 한 날 — 사용자 시간대의 녹음 날짜('저번 수업'·'다음 주 화요일'의 기준)."""
    return r.started_at.astimezone(ZoneInfo(planning.DEFAULT_TZ)).date()


def extract_recording(db: Session, user_id: UUID, recording_id: UUID, *, llm: LLMProvider | None = None) -> list[CourseItemOut]:
    """녹음 하나 → 수업 정보 항목(새로 만들거나 고친 것). 다시 불러도 같은 항목을 고칠 뿐 겹치지 않는다(same_as·제목 대조)."""
    r = db.get(Recording, recording_id)
    if r is None or r.user_id != user_id or r.collection_id is None:
        raise LookupError("recording")
    col = db.get(Collection, r.collection_id)
    segs = [rules.Seg(s.seq, s.text) for s in db.scalars(select(TranscriptSegment).where(TranscriptSegment.recording_id == r.id)
                                                          .order_by(TranscriptSegment.seq)) if s.text.strip()]
    if not segs:
        return []
    by_seq = {s.seq: s for s in db.scalars(select(TranscriptSegment).where(TranscriptSegment.recording_id == r.id))}
    said_on = _said_on(r)
    llm = llm or default_llm_provider("bulk")
    touched: dict[UUID, CourseItem] = {}
    for window in rules.windows(segs):
        # 창마다 다시 본다 — 긴 녹음은 창이 여럿이라 시작 때 한 번만 보면 도중에 한도를 넘겨도 끝까지 부른다
        _check_budget(db, user_id)
        items = list(db.scalars(select(CourseItem).where(CourseItem.user_id == user_id, CourseItem.collection_id == r.collection_id)
                                .order_by(CourseItem.updated_at)))[-rules.MAX_EXISTING:]
        known = [rules.Known(f"C{i}", it.kind, it.title, it.detail) for i, it in enumerate(items, 1)]
        ref_map = {k.ref: it for k, it in zip(known, items, strict=True)}
        t0 = time.monotonic()
        try:
            res = llm.structured(CourseItemsOut, system=rules.SYSTEM_PROMPT,
                                 user=rules.build_prompt(col.name if col else "?", said_on.isoformat(), window, known),
                                 check=lambda o, w=window, k=known: rules.problem(o, w, k, quote_in))
        except StructuredOutputError as exc:
            db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="course_info", model=getattr(llm, "model", "?"),
                                latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
            continue
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="course_info", model=getattr(llm, "model", "?"), usage=res.usage,
                            latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
        for d in rules.keep(res.parsed, window, known, quote_in):
            seg = by_seq.get(d.seg)
            target = ref_map.get(d.same_as.strip("[] ")) if d.same_as else None
            if target is None:   # 모델이 same_as를 빠뜨려도 같은 종류·거의 같은 제목이면 같은 항목
                target = next((it for it in items if it.kind == d.kind and rules.similar(it.title, d.title)), None)
            due_text = d.due.strip() or None
            due = resolve_date(due_text, said_on) if due_text else None
            if target is not None:
                # 이전 언급을 그 녹음 위치째 남긴다 — 전에는 내용만 남아 링크가 늘 마지막 언급으로만 갔다(2026-11-17)
                target.history = [*(target.history or []), {"detail": target.detail, "due_text": target.due_text, "quote": target.quote,
                                                            "said_on": target.said_on.isoformat() if target.said_on else None,
                                                            "recording_id": str(target.recording_id) if target.recording_id else None,
                                                            "t_ms": target.t_ms, "page": target.page}]
                target.detail = rules.merge_detail(target.detail, d.detail)
                if due_text:
                    target.due_text, target.due_date = due_text, due
                target.quote, target.recording_id, target.said_on = rules.clip_quote(d.quote), r.id, said_on
                target.t_ms, target.page = (seg.t_start_ms, seg.page) if seg else (target.t_ms, target.page)
                target.updated_at = func.now()
                touched[target.id] = target
            else:
                it = CourseItem(user_id=user_id, collection_id=r.collection_id, kind=d.kind, title=d.title.strip()[:200],
                                detail=d.detail.strip(), due_text=due_text, due_date=due, quote=rules.clip_quote(d.quote), origin="recording",
                                recording_id=r.id, t_ms=seg.t_start_ms if seg else None, page=seg.page if seg else None,
                                said_on=said_on, history=[])
                db.add(it)
                db.flush()
                items.append(it)
                touched[it.id] = it
        db.commit()
    r.course_info_at = datetime.now(UTC)
    db.commit()
    return [_out(it) for it in touched.values()]


def _check_budget(db: Session, user_id: UUID) -> None:
    """사용자 한도와 서비스 하루 상한 — 뒤에서 도는 자동 추출은 consented_user를 거치지 않으니 여기서 같이 본다."""
    ensure_budget(db, user_id)
    if service_budget_exhausted(db):
        raise UsageLimitError(next_utc_midnight())


def list_items(db: Session, user_id: UUID, collection_id: UUID | None = None, kind: str | None = None) -> list[CourseItemOut]:
    q = select(CourseItem).where(CourseItem.user_id == user_id)
    if collection_id:
        q = q.where(CourseItem.collection_id == collection_id)
    if kind:
        q = q.where(CourseItem.kind == kind)
    return [_out(it) for it in db.scalars(q.order_by(CourseItem.said_on.desc().nulls_last(), CourseItem.updated_at.desc()))]


def delete_item(db: Session, user_id: UUID, item_id: UUID) -> None:
    it = db.get(CourseItem, item_id)
    if it is None or it.user_id != user_id:
        raise LookupError("course item")
    db.delete(it)
    db.commit()


def enqueue(user_id: UUID, recording_id: UUID) -> bool:
    """녹음을 마치거나 전사를 가져온 뒤 — 요청과 떨어진 스레드에서 한 번 뽑는다. 실패해도 녹음은 그대로(다시 뽑기 버튼)."""
    if not get_settings().course_info_auto:
        return False

    def run() -> None:
        db = SessionLocal()
        try:
            if not has_llm_consent(db, user_id):   # — 전사를 외부 LLM으로 보내기 전에(요청 없이 도는 길이라 여기서 본다)
                log.info("course info skipped for %s: no consent", recording_id)
                return
            extract_recording(db, user_id, recording_id)
        except UsageLimitError:   # 한도·하루 상한 — 오류가 아니다. 나중에 '다시 뽑기'로 채운다
            log.info("course info skipped for %s: usage limit", recording_id)
        except Exception:
            log.exception("course info extraction failed for %s", recording_id)
        finally:
            db.close()

    _jobs.submit(run)
    return True

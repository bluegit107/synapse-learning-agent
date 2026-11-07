"""학습 도우미 실행 기록·질문 세션(시연 계획 ·B1).

질문 1건 = assistant_runs 한 행. 걸음(도구 호출)은 tool_calls에 이미 있고, 여기는 실행 단위 요약(근거·탈락 문장·비용·지연)과
화면에 보낸 최종 응답을 남긴다 — 수업 관찰 가능성(입력·도구·근거·결정·실패)을 한 화면에서 다시 보기 위해서다.
다시 열기는 저장된 응답을 그대로 돌려준다(LLM 호출 없음). 제안의 상태만 지금 값으로 바꿔 싣는다(사용자가 그 뒤에 승인했을 수 있다).
세션은 질문칸의 대화 묶음일 뿐 — 앞 질문을 다음 질문의 맥락으로 넣지 않는다(다중 턴·장기 메모리는 MVP 제외).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import planning
from app.config import get_settings
from app.core.cost import call_cost
from app.models import (
    AssistantRun,
    AssistantSession,
    AtomicDocument,
    PlanSuggestion,
    SourceDocument,
    ToolCallLog,
)
from app.schemas import (
    AssistantEvidenceOut,
    AssistantRejectedOut,
    AssistantResponse,
    AssistantRunDetailOut,
    AssistantRunPage,
    AssistantRunSummaryOut,
    AssistantSessionOut,
    AssistantToolCallOut,
)

log = logging.getLogger(__name__)

TITLE_MAX = 200
PAGE_MAX = 50


@dataclass
class RunTally:
    """실행 중에 모으는 기록 — LLM 호출(모델·토큰), 근거가 처음 나온 걸음, 탈락 문장."""
    usage: list[tuple[str, int, int]] = field(default_factory=list)       # (모델, 입력 토큰, 출력 토큰)
    first_seen: dict[str, tuple[int, str]] = field(default_factory=dict)  # 근거 번호(S#/T#) → (걸음, 도구)
    rejected: list[dict] = field(default_factory=list)

    def add_usage(self, model: str, usage) -> None:
        self.usage.append((model, int(getattr(usage, "prompt_tokens", 0) or 0), int(getattr(usage, "completion_tokens", 0) or 0)))

    def saw(self, ref: str, step: int, tool: str) -> None:
        self.first_seen.setdefault(ref, (step, tool))

    def reject(self, text: str, refs: list[str], reason: str, support: float | None = None) -> None:
        self.rejected.append({"text": text[:1000], "refs": list(refs)[:12], "reason": reason, "support": support})


def estimate_cost(usage: list[tuple[str, int, int]], prices: dict[str, tuple[float, float]] | None = None) -> float:
    """LLM 호출 비용 합(USD) — 단가표(core/cost)로 계산한 추정. 로컬 서버로 간 모델은 단가 0(config.llm_prices)."""
    prices = prices if prices is not None else get_settings().llm_prices()
    return round(sum(call_cost((p, c), model, prices) for model, p, c in usage), 6)


def models_of(usage: list[tuple[str, int, int]]) -> list[str]:
    return list(dict.fromkeys(m for m, _p, _c in usage))


# --- 세션 -------------------------------------------------------------------------------------------

def owned_session(db: Session, user_id: UUID, session_id: UUID) -> AssistantSession | None:
    s = db.get(AssistantSession, session_id)
    return s if s is not None and s.user_id == user_id else None


def open_session(db: Session, user_id: UUID, session_id: UUID | None, question: str, *,
                 scope: str = "library", collection_id: UUID | None = None) -> AssistantSession:
    """질문을 세션에 묶는다. session_id가 없으면 새 세션(제목 = 이 질문). 남의 세션·없는 세션이면 LookupError."""
    if session_id is not None:
        s = owned_session(db, user_id, session_id)
        if s is None:
            raise LookupError("session not found")
        s.updated_at = func.now()
    else:
        s = AssistantSession(user_id=user_id, title=" ".join(question.split())[:TITLE_MAX] or "…", scope=scope,
                             collection_id=collection_id)
        db.add(s)
    db.flush()
    return s


# --- 저장 -------------------------------------------------------------------------------------------

def evidence_rows(book, tally: RunTally) -> list[dict]:
    """이번 실행의 근거 목록(저장용) — S#는 원자문서 id·제목, T#는 도구 관찰 요약(앞 300자). 원자문서 본문은 싣지 않는다."""
    rows: list[dict] = []
    for ref, (atom_id, title, _body) in book.atoms.items():
        step, tool = tally.first_seen.get(ref, (None, "search_documents"))
        rows.append({"ref": ref, "kind": "atom", "atom_id": str(atom_id), "title": title, "step": step, "tool": tool})
    for ref, (tool, summary) in book.tools.items():
        step, _t = tally.first_seen.get(ref, (None, tool))
        rows.append({"ref": ref, "kind": "tool", "tool": tool, "step": step, "summary": summary[:300]})
    for ref, (title, url, snippet) in getattr(book, "web", {}).items():   # 자료 밖 보충의 웹 결과(W#)
        step, _t = tally.first_seen.get(ref, (None, "web_search"))
        rows.append({"ref": ref, "kind": "web", "tool": "web_search", "step": step, "title": title, "summary": f"{url} — {snippet}"[:300]})
    return rows


def save(db: Session, *, run_id: UUID, user_id: UUID, session_id: UUID | None, question: str,
         resp: AssistantResponse | None, tally: RunTally, evidence: list[dict], latency_ms: int,
         llm_calls: int, error: str | None = None) -> None:
    """실행 한 건을 남긴다. 실패해도 답은 그대로 나가야 하므로 예외를 삼키고 되돌린다(기록이 답을 막지 않는다)."""
    try:
        p = sum(u[1] for u in tally.usage)
        c = sum(u[2] for u in tally.usage)
        row = AssistantRun(
            id=run_id, user_id=user_id, session_id=session_id, question=question,
            answer=resp.answer if resp is not None else None, grounded=bool(resp and resp.grounded),
            stop_reason=(resp.stop_reason if resp is not None else "error")[:16], steps=resp.steps if resp else 0,
            llm_calls=llm_calls, prompt_tokens=p, completion_tokens=c, cost_usd=estimate_cost(tally.usage),
            models=models_of(tally.usage), evidence=evidence, rejected=tally.rejected,
            response=resp.model_dump(mode="json", exclude={"proposals"}) if resp is not None else {},
            latency_ms=latency_ms, error=error[:1000] if error else None,
        )
        db.merge(row)   # 같은 run_id로 두 번 저장되면(재시도 등) 마지막 것이 남는다
        db.commit()
    except Exception:
        log.exception("assistant run log save failed (run %s)", run_id)
        db.rollback()


# --- 읽기 -------------------------------------------------------------------------------------------

def _tool_count(resp: dict) -> int:
    return len(resp.get("trace") or [])


def summary_out(r: AssistantRun) -> AssistantRunSummaryOut:
    resp = r.response or {}
    return AssistantRunSummaryOut(
        id=r.id, session_id=r.session_id, question=r.question, grounded=r.grounded, stop_reason=r.stop_reason,
        claims=len(resp.get("claims") or []), rejected=len(r.rejected or []), tools=_tool_count(resp),
        llm_calls=r.llm_calls, cost_usd=r.cost_usd, latency_ms=r.latency_ms, created_at=r.created_at,
    )


def list_runs(db: Session, user_id: UUID, *, limit: int = 20, before: datetime | None = None,
              session_id: UUID | None = None) -> AssistantRunPage:
    limit = max(1, min(limit, PAGE_MAX))
    q = select(AssistantRun).where(AssistantRun.user_id == user_id)
    if before is not None:
        q = q.where(AssistantRun.created_at < before)
    if session_id is not None:
        q = q.where(AssistantRun.session_id == session_id)
    rows = list(db.scalars(q.order_by(AssistantRun.created_at.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    return AssistantRunPage(items=[summary_out(r) for r in rows], next_before=rows[-1].created_at if more and rows else None)


def run_detail(db: Session, user_id: UUID, run_id: UUID) -> AssistantRunDetailOut | None:
    """상세(남의 실행이면 None → 404). 근거의 문서·쪽은 지금 DB에서 붙인다(인용된 근거는 답할 때 찾은 쪽이 우선)."""
    r = db.get(AssistantRun, run_id)
    if r is None or r.user_id != user_id:
        return None
    calls = [
        AssistantToolCallOut(step=t.step, tool=t.tool, arguments=t.arguments or {}, ok=t.ok, error=t.error,
                             summary=t.summary, latency_ms=t.latency_ms)
        for t in db.scalars(select(ToolCallLog).where(ToolCallLog.user_id == user_id, ToolCallLog.session_id == run_id)
                            .order_by(ToolCallLog.step, ToolCallLog.created_at))
    ]
    resp_dict = dict(r.response or {})
    cited_pages = {s["id"]: s for s in resp_dict.get("sources") or []}
    cited_ids = {sid for c in resp_dict.get("claims") or [] for sid in c.get("source_ids") or []}
    atom_ids = [UUID(e["atom_id"]) for e in r.evidence or [] if e.get("atom_id")]
    meta = {
        a.id: a for a in db.execute(
            select(AtomicDocument.id, AtomicDocument.source_id, AtomicDocument.page_start, SourceDocument.filename)
            .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
            .where(AtomicDocument.id.in_(atom_ids), AtomicDocument.user_id == user_id)
        ).all()
    } if atom_ids else {}
    evidence = []
    for e in r.evidence or []:
        out = AssistantEvidenceOut(ref=e["ref"], kind=e["kind"], step=e.get("step"), tool=e.get("tool"),
                                   title=e.get("title"), summary=e.get("summary"))
        if e.get("atom_id"):
            aid = UUID(e["atom_id"])
            out.atom_id, out.cited = aid, str(aid) in cited_ids
            m = meta.get(aid)
            if m is not None:   # 원자문서가 지워졌으면 제목만 남는다
                out.source_id, out.source_filename = m.source_id, m.filename
                out.page = m.page_start + 1 if m.page_start is not None else None
            if str(aid) in cited_pages and cited_pages[str(aid)].get("page"):
                out.page = cited_pages[str(aid)]["page"]
        else:
            out.cited = any(e["ref"] in (c.get("tool_refs") or []) for c in resp_dict.get("claims") or [])
        evidence.append(out)
    response = None
    if r.response:
        resp_dict["proposals"] = [
            planning.suggestion_out(db, s).model_dump(mode="json")
            for s in db.scalars(select(PlanSuggestion).where(PlanSuggestion.user_id == user_id, PlanSuggestion.run_id == run_id)
                                .order_by(PlanSuggestion.created_at))
        ]
        resp_dict["run_id"], resp_dict["session_id"] = str(r.id), str(r.session_id) if r.session_id else None
        response = AssistantResponse.model_validate(resp_dict)
    base = summary_out(r)
    return AssistantRunDetailOut(
        **base.model_dump(), answer=r.answer, steps=r.steps, models=list(r.models or []), prompt_tokens=r.prompt_tokens,
        completion_tokens=r.completion_tokens, error=r.error, tool_calls=calls, evidence=evidence,
        rejected_claims=[AssistantRejectedOut(**x) for x in r.rejected or []], response=response,
    )


def list_sessions(db: Session, user_id: UUID, *, limit: int = 20, scope: str | None = None,
                  collection_id: UUID | None = None) -> list[AssistantSessionOut]:
    """scope·collection_id로 좁히면 그 자리(로비·노트북)의 대화만 — 새 화면의 '지난 대화' 목록."""
    limit = max(1, min(limit, PAGE_MAX))
    counts = (select(AssistantRun.session_id, func.count().label("n")).where(AssistantRun.user_id == user_id)
              .group_by(AssistantRun.session_id).subquery())
    rows = db.execute(
        select(AssistantSession, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.session_id == AssistantSession.id)
        .where(AssistantSession.user_id == user_id,
               *([AssistantSession.scope == scope] if scope else []),
               *([AssistantSession.collection_id == collection_id] if collection_id else []))
        .order_by(AssistantSession.updated_at.desc()).limit(limit)
    ).all()
    return [AssistantSessionOut(id=s.id, title=s.title, runs=n, created_at=s.created_at, updated_at=s.updated_at) for s, n in rows]

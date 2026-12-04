"""학습 도우미 에이전트 — 수집(ReAct 도구 호출) → 작성(구조화 출력) → 검증 세 단계.

예전 QA(agents/qa.py, 지금은 없음)는 순서가 고정된 워크플로우였다: 검색 → 생성 → 검증.
이 에이전트는 **무엇을 확인할지 모델이 고른다** — 자료 검색, 개념 상세, 문서 학습 지도, 복습 상태, 일정.
대신 하네스가 경계를 쥔다:
- 도구는 읽기 전용만 등록한다(쓰기 = 제안 큐, 다음 단계). 사용자 id는 도구 인자가 아니라 클로저에서 온다.
- 걸음 수·걸음당 호출 수 상한(core/tools.MAX_STEPS·MAX_CALLS_PER_STEP), 관찰 길이 상한.
- 잘못된 호출(없는 도구·스키마 위반·실행 오류)은 실행하지 않고 오류 문장을 관찰로 돌려준다 — 모델이 고칠 기회.
- 최종 답은 자유 텍스트가 아니라 근거 번호가 붙은 claims이고, S번호 문장은 기존 인용 검증을 그대로 지난다.
  T번호(학습 기록) 문장은 그 관찰이 이번 턴에 실제로 있었고, 문장의 수가 모두 그 관찰에 있어야 한다.
- 모든 LLM 호출은 llm_calls(agent=assistant), 모든 도구 실행은 tool_calls에 남는다(관찰 가능성).
- 질문 1건 전체 상한: 수집 시간 상한·LLM 호출 수 상한·사용자 중단. 걸리면 그때까지 모은 근거로 작성·검증만 해서
  부분 답을 낸다(stop_reason = deadline | budget | cancelled). 진행 상황은 RunControl.emit으로 흘려보낸다(SSE, api/assistant).
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import (
    _retrieval,
    course_info,
    doc_map,
    graph_view,
    notebook_context,
    planning,
    run_log,
    source_anchor,
)
from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    default_web_search_provider,
    llm_call_row,
    observed_embedding_provider,
    observed_web_search_provider,
)
from app.agents.cards import make_similarity_fn as _make_similarity_fn
from app.config import get_settings
from app.core import citation
from app.core import course_info as course_rules
from app.core.dates import find_in_text as find_date_in_text
from app.core.dates import resolve as resolve_date
from app.core.fusion import reciprocal_rank_fusion
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError, ToolCall
from app.core.providers import EmbeddingProvider
from app.core.tools import (
    COMPOSE_SYSTEM_PROMPT,
    HEARD_MARK,
    MAX_CALLS_PER_STEP,
    MAX_GENERAL,
    MAX_STEPS,
    STEP_SYSTEM_PROMPT,
    TASK_NUDGE,
    WEB_COMPOSE_SYSTEM_PROMPT,
    EvidenceBook,
    ToolRegistry,
    ToolSpec,
    build_compose_prompt,
    build_web_compose_prompt,
    clean_general,
    numbers_supported,
    observation,
    outside_problem,
    split_refs,
    wants_task,
)
from app.db import SessionLocal
from app.models import (
    AtomicDocument,
    Collection,
    DocumentSection,
    Entity,
    LLMCall,
    Mention,
    Milestone,
    NodeMetric,
    PlanSuggestion,
    SourceDocument,
    ToolCallLog,
)
from app.schemas import (
    AssistantClaimOut,
    AssistantComposeOut,
    AssistantResponse,
    AssistantStepOut,
    NotebookSuggestionOut,
    QASourceOut,
    SupplementOut,
    WebComposeOut,
    WebSourceOut,
)

log = logging.getLogger(__name__)

AGENT = "assistant"
NO_GROUNDING_MESSAGE = "제공된 문서에서 근거를 찾지 못했습니다."


class ToolError(Exception):
    """도구가 요청을 처리할 수 없다(대상 없음 등) — 모델에게 관찰로 돌려줄 문장."""


# --- 도구 인자 스키마 ---------------------------------------------------------------------------------

class SearchArgs(BaseModel):
    query: str = Field(min_length=1, max_length=300, description="찾을 내용. 질문의 핵심어로 짧게")
    top_k: int = Field(default=5, ge=1, le=8, description="가져올 자료 조각 수")


class ConceptArgs(BaseModel):
    name: str = Field(min_length=1, max_length=120, description="개념 이름(그래프 노드 이름)")


class MapArgs(BaseModel):
    document: str = Field(min_length=1, max_length=200, description="문서 파일명 또는 그 일부")


class ReviewArgs(BaseModel):
    topic: str | None = Field(default=None, max_length=120, description="특정 주제만 보려면 그 이름(없으면 전체)")


class ScheduleArgs(BaseModel):
    days: int = Field(default=14, ge=1, le=60, description="오늘부터 며칠 앞까지 볼지")
    course: str | None = Field(default=None, description="과목(노트북) 이름 일부 — 주면 그 과목의 수업·시험·할 일만")


class NotebookArgs(BaseModel):
    notebook: str | None = Field(default=None, max_length=120, description="노트북(과목) 이름 일부(없으면 지금 노트북, 로비면 전체)")


class LectureArgs(BaseModel):
    query: str = Field(min_length=1, max_length=200, description="수업 녹음에서 찾을 낱말(교수님이 말한 표현·용어)")
    notebook: str | None = Field(default=None, max_length=120, description="노트북 이름 일부(없으면 지금 노트북, 로비면 전체)")


class CourseInfoArgs(BaseModel):
    notebook: str | None = Field(default=None, max_length=120, description="노트북(과목) 이름 일부(없으면 지금 노트북, 로비면 전체)")
    kind: str | None = Field(default=None, description="assignment(과제)·exam(시험)·notice(공지)·tip(교수님 팁)·schedule(일정 변경) 중 하나(없으면 전부)")
    last_class: bool = Field(default=False, description="'저번 수업'처럼 가장 최근 수업에서 나온 것만")


class SuggestArgs(BaseModel):
    notebook: str = Field(min_length=1, max_length=120, description="질문을 넘길 노트북 이름 일부")


class ProposeArgs(BaseModel):
    title: str = Field(min_length=1, max_length=200, description="할 일 제목(무엇을 할지 구체적으로)")
    due_date: str | None = Field(default=None, max_length=40, description="마감일 — 사용자가 말한 표현 그대로('다음 주 금요일', '3일 후', '내일') "
                                "또는 YYYY-MM-DD. 직접 계산하지 말 것. 없으면 비운다")
    notes: str | None = Field(default=None, max_length=500, description="메모(선택)")
    document: str | None = Field(default=None, max_length=200, description="연결할 문서 파일명 일부(선택)")
    concept: str | None = Field(default=None, max_length=120, description="연결할 개념 이름(선택)")
    milestone: str | None = Field(default=None, max_length=200, description="연결할 마일스톤 제목 일부(선택)")


MAX_PROPOSALS_PER_RUN = 3
# 정리된 기록만 돌려주는 도구 — 결과(수·일정·공지·점수)가 그대로 답이 된다. 한 걸음이 이것들로만 끝나면 '그만 부르기'만 하는
# 다음 걸음(판단 모델 1회, 구조 비교 실측 평균 1.6초)을 건너뛰고 작성으로 간다. 자료 검색 뒤에는 모델이 다시 찾는 일이 많아 그대로 둔다
RECORD_TOOLS = frozenset({"get_review_status", "get_schedule", "get_course_info", "list_notebooks", "get_quiz_results"})
STEP_MAX_TOKENS = 200        # 걸음 한 번의 출력 상한 — 도구 호출 3개(인자 포함)에 충분, 걸음의 글은 답에 쓰지 않는다(400이면 Sonnet이 끝 걸음에 7초)


class TaskDraftOut(BaseModel):
    """하네스 대체 경로용 — 사용자 요청에서 할 일 하나를 뽑는 구조화 출력(도구 호출이 아니라 JSON 채우기: 9b 스키마 10/10)."""
    title: str = Field(min_length=1, max_length=200, description="할 일 제목 — 짧고 구체적으로")
    due: str | None = Field(default=None, description="사용자가 말한 마감 표현 그대로(예: '다음 주 금요일') — 계산하지 말 것")
    document: str | None = Field(default=None, description="연결할 문서 — 아래 문서 목록의 파일명 중 하나(없으면 null)")


DRAFT_SYSTEM_PROMPT = ("사용자의 요청에서 만들 할 일 하나를 JSON으로 뽑습니다. title은 사용자 언어로 짧게, due는 사용자가 말한 날짜 "
                       "표현을 그대로(없으면 null), document는 주어진 문서 목록에서 요청이 가리키는 파일명(없으면 null).")


SPECS = [
    ToolSpec("search_documents", "사용자가 올린 학습 자료에서 내용을 찾는다. 개념 설명·정의·근거가 필요할 때. 결과 조각마다 S번호가 붙는다.", SearchArgs),
    ToolSpec("get_concept", "지식 그래프에서 개념 하나의 상세: 선수 개념(먼저 알아야 할 것), 상위·하위 개념, 관련 개념, "
             "학습 상태, 카드 수. '먼저 뭘 알아야 해', '무엇과 연결돼' 같은 질문에 쓴다. 이름은 한국어로 써도 된다.", ConceptArgs),
    ToolSpec("get_learning_map", "문서 하나의 학습 지도: 이 문서가 가르치는 것 요약, 주제 순서, 주제별 핵심 개념, 배경 지식.", MapArgs),
    ToolSpec("get_review_status", "복습 현황: 오늘 복습할 카드 수, 앞으로 7일 예보, 약한 주제, 시험 준비도.", ReviewArgs),
    ToolSpec("get_schedule", "일정: 수업 시간표(오늘 수업·과목별 다음 수업 시각·강의실), 다가오는 마일스톤(시험·마감·목표)과 마감일이 있는 할 일 "
             "— 모두 과목(노트북) 이름이 붙는다. '오늘 수업', '다음 수업 전에 볼 것', '○○ 시험까지 남은 것'에 쓴다.", ScheduleArgs),
    ToolSpec("get_course_info", "수업 정보: 녹음·공지에서 뽑아 둔 과제·시험·공지·교수님 팁·일정 변경(내용·마감·그 말을 한 날·녹음 시각·근거 말). "
             "'과제 뭐였지', '시험 범위', '교수님이 강조한 것', '저번 수업 공지'에 먼저 쓴다. 없으면 search_lecture로 녹음 원문을 찾는다.", CourseInfoArgs),
    ToolSpec("suggest_notebook", "로비 전용 — 개념 설명·자료 내용 질문은 로비에서 답하지 않고 그 과목 노트북에서 묻도록 넘긴다(화면에 버튼). "
             "어느 노트북인지 모르면 먼저 list_notebooks.", SuggestArgs),
    ToolSpec("list_notebooks", "노트북(과목)별 현황: 자료(주차·처리 상태), 카드 상태(복습할 것·취약), 퀴즈 수와 최근 점수, 녹음 수. "
             "'무슨 과목', '어디부터 공부', '전체 상황' 같은 질문에 먼저 쓴다.", NotebookArgs),
    ToolSpec("get_quiz_results", "스튜디오 퀴즈 기록: 최근 퀴즈 점수와 자주 틀린(모르겠음 포함) 문항 — 정답·근거 자료·쪽. "
             "'뭘 틀렸지', '약한 부분', '시험 전에 다시 볼 것'에 쓴다.", NotebookArgs),
    ToolSpec("search_lecture", "수업 녹음 전사에서 교수님 말을 찾는다(녹음 이름·시각·쪽). '수업에서 뭐라고 했지', 과제·시험 공지, "
             "강조한 내용을 물을 때. 결과는 녹음 원문 그대로.", LectureArgs),
    # 쓰기 도구는 '제안' 권한뿐 — 할 일을 직접 만들지 못하고 제안 큐에 올린다. 확정은 사용자가 승인 버튼으로(HITL)
    ToolSpec("propose_task", "사용자가 할 일·공부 계획을 만들어 달라고 할 때 할 일 하나를 **제안**한다(직접 만들지 않는다 — "
             "사용자가 승인해야 생긴다). 한 번 실행에 3개까지. 문서·개념·마일스톤을 연결할 수 있다.", ProposeArgs, permission="propose"),
]
REGISTRY = ToolRegistry([s for s in SPECS if s.name != "suggest_notebook"], allowed=frozenset({"read", "propose"}))
# 로비 도우미 — 원문 자료(검색·개념·학습 지도)는 보지 않는다: 수업 정보·일정·복습·퀴즈·노트북 현황만. 개념 질문은 노트북으로 넘긴다
LOBBY_TOOLS = frozenset({"list_notebooks", "get_course_info", "get_schedule", "get_review_status", "get_quiz_results",
                         "search_lecture", "propose_task", "suggest_notebook"})
LOBBY_REGISTRY = ToolRegistry([s for s in SPECS if s.name in LOBBY_TOOLS], allowed=frozenset({"read", "propose"}))


# --- 실행 제어 — 진행 이벤트·중단·질문 1건 상한 ------------------------------------------------------

# 작성(답 쓰기) 1회 몫으로 남겨 두는 시간 비율 — 수집은 상한의 앞 65%까지만 한다. 작성 호출 자체는 끊지 않는다(호출 도중 중단은
# HTTP 클라이언트 시간 상한이 맡는다: OpenRouter 120초, 로컬 600초)
COMPOSE_TIME_RESERVE = 0.35
DEFAULT_DEADLINE_CLOUD_S = 60.0
DEFAULT_DEADLINE_LOCAL_S = 240.0     # 로컬 9b 평균 4.6초/질문이지만 26B는 66초 — 로컬 서버면 넉넉히
DEFAULT_MAX_LLM_CALLS = 8            # 걸음 5 + 되묻기 대체 1 + 작성 1 = 7이 정상 최대. 넘는 경우는 버그·폭주로 본다

Emit = Callable[[str, dict], None]


@dataclass
class RunControl:
    """질문 1건의 실행 제어. emit(kind, data) = 진행 이벤트(SSE로 나감). cancel = 사용자 중단(요청 끊김 포함).
    deadline_s = 수집+작성 목표 시간(수집은 그 1-COMPOSE_TIME_RESERVE까지). max_llm_calls = 이 실행의 LLM 호출 수 상한."""
    emit: Emit = field(default=lambda _k, _d: None)
    cancel: threading.Event = field(default_factory=threading.Event)
    deadline_s: float = DEFAULT_DEADLINE_CLOUD_S
    max_llm_calls: int = DEFAULT_MAX_LLM_CALLS
    clock: Callable[[], float] = time.monotonic
    llm_calls: int = 0
    started: float = 0.0

    @classmethod
    def from_settings(cls, emit: Emit | None = None) -> RunControl:
        s = get_settings()
        local = bool(s.llm_base_url_judge or s.llm_provider == "ollama_local")
        deadline = s.assistant_deadline_s or (DEFAULT_DEADLINE_LOCAL_S if local else DEFAULT_DEADLINE_CLOUD_S)
        return cls(emit=emit or (lambda _k, _d: None), deadline_s=deadline, max_llm_calls=s.assistant_max_llm_calls)

    def begin(self) -> None:
        self.started = self.clock()

    def collect_stop(self, *, calls_needed: int = 1) -> str | None:
        """수집을 계속해도 되는지 — 멈출 이유(cancelled | deadline | budget)나 None. 작성 1회 몫의 호출은 늘 남겨 둔다."""
        if self.cancel.is_set():
            return "cancelled"
        if self.clock() - self.started >= self.deadline_s * (1 - COMPOSE_TIME_RESERVE):
            return "deadline"
        if self.llm_calls + calls_needed + 1 > self.max_llm_calls:
            return "budget"
        return None

    def count_llm(self) -> None:
        self.llm_calls += 1

    def send(self, event: str, /, **data) -> None:
        try:
            self.emit(event, data)
        except Exception:   # 이벤트를 받을 쪽이 사라져도 실행은 끝까지 간다(기록·제안 큐 일관성)
            log.debug("emit %s failed", event, exc_info=True)


# 진행 중인 실행(프로세스 메모리) — 중단 버튼이 run_id로 찾는다. 단일 프로세스 가정은 문서 처리 큐(agents/pipeline)와 같다
_RUNS: dict[UUID, tuple[UUID, RunControl]] = {}
_RUNS_LOCK = threading.Lock()


def register_run(run_id: UUID, user_id: UUID, control: RunControl) -> None:
    with _RUNS_LOCK:
        _RUNS[run_id] = (user_id, control)


def unregister_run(run_id: UUID) -> None:
    with _RUNS_LOCK:
        _RUNS.pop(run_id, None)


def cancel_run(run_id: UUID, user_id: UUID) -> bool:
    """그 사용자의 진행 중인 실행이면 중단 신호를 건다. 남의 실행·끝난 실행이면 False."""
    with _RUNS_LOCK:
        entry = _RUNS.get(run_id)
    if entry is None or entry[0] != user_id:
        return False
    entry[1].cancel.set()
    return True


# --- 도구 실행 ---------------------------------------------------------------------------------------

@dataclass
class _Ctx:
    """도구 실행 맥락 — 사용자 id는 여기서만 온다(모델이 인자로 넘길 수 없다)."""
    db: Session
    user_id: UUID
    embedder: EmbeddingProvider
    book: EvidenceBook
    session_id: UUID = field(default_factory=uuid.uuid4)
    question: str = ""
    proposals: list[PlanSuggestion] = field(default_factory=list)
    control: RunControl = field(default_factory=RunControl)
    tally: run_log.RunTally = field(default_factory=run_log.RunTally)   # 실행 기록 — 토큰·근거가 나온 걸음·탈락 문장
    collection_id: UUID | None = None   # 노트북 맥락 — 자료 검색을 이 노트북 문서로만
    suggestion: NotebookSuggestionOut | None = None   # 로비가 노트북으로 넘긴 질문
    lobby: bool = False                 # 로비 도우미 — 원문 대신 수업 정보·일정·복습·퀴즈만, 개념 질문은 노트북으로

    @property
    def registry(self) -> ToolRegistry:
        return LOBBY_REGISTRY if self.lobby else REGISTRY


@dataclass
class _Result:
    payload: dict
    summary: str
    atom_refs: list[str] = field(default_factory=list)   # search_documents만 — 학습 기록(T)이 아니라 자료(S) 근거


def _search_documents(ctx: _Ctx, a: SearchArgs) -> _Result:
    try:
        vec = ctx.embedder.embed([a.query])[0]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ToolError(f"임베딩 서비스에 닿지 못했다: {type(exc).__name__}") from exc
    fused = reciprocal_rank_fusion(
        [_retrieval.dense_search(ctx.db, ctx.user_id, vec, collection_id=ctx.collection_id),
         _retrieval.sparse_search(ctx.db, ctx.user_id, a.query, collection_id=ctx.collection_id),
         _retrieval.graph_search(ctx.db, ctx.user_id, a.query, collection_id=ctx.collection_id)],
        weights=[1.0, 1.0, 0.5], top_n=a.top_k,   # 노트북 범위는 채널 질의에서 건다(아래 meta 조건은 안전망)
    )
    ids = [cid for cid, _s in fused]
    if not ids:
        return _Result({"query": a.query, "results": []}, f"'{a.query}' → 결과 없음")
    bodies = _retrieval.fetch_bodies(ctx.db, ids)
    meta = {
        r.id: (r.title, r.filename) for r in ctx.db.execute(
            select(AtomicDocument.id, AtomicDocument.title, SourceDocument.filename)
            .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
            .where(AtomicDocument.id.in_(ids), AtomicDocument.user_id == ctx.user_id,
                   *([SourceDocument.collection_id == ctx.collection_id] if ctx.collection_id else []))
        ).all()
    }
    ids = [cid for cid in ids if cid in meta][: a.top_k]
    results, refs = [], []
    for cid in ids:
        if cid not in meta or cid not in bodies:
            continue
        title, filename = meta[cid]
        ref = ctx.book.add_atom(cid, title, bodies[cid])
        refs.append(ref)
        results.append({"ref": ref, "title": title, "document": filename, "text": " ".join(bodies[cid].split())[:400]})
    return _Result({"query": a.query, "results": results}, f"'{a.query}' → 자료 {len(refs)}개 ({', '.join(refs)})", refs)


# 이름이 글자로 안 맞을 때(한국어 질문 ↔ 영어 자료 개념) 임베딩 최근접을 받아들이는 조건: 1위 유사도 하한 + 2위와의 차이.
# 절대값만으로는 안 된다 — 실측(bge-m3, 2026-10-12): '함무라비 법전'→Hammurabi's Code 0.565(2위 0.45)인데
# '슈뢰딩거 방정식'의 엉뚱한 2위가 0.562였다. 확신이 없으면 후보 이름을 관찰로 돌려줘 모델이 정확한 이름으로 다시 부르게 한다.
ENTITY_MATCH_MIN_SIM = 0.55
ENTITY_MATCH_MARGIN = 0.08
ENTITY_HINT_MIN_SIM = 0.45


def _find_entity(ctx: _Ctx, name: str) -> Entity:
    """정확히 같은 이름 → 이름 포함 → 임베딩 최근접(교차 언어). 어느 것도 아니면 도구 오류."""
    base = select(Entity).where(Entity.user_id == ctx.user_id, Entity.canonical_id.is_(None))
    exact = ctx.db.execute(base.where(func.lower(Entity.name) == name.lower().strip())).scalars().first()
    if exact is not None:
        return exact
    key = name.strip()
    if len(key) >= 3:   # 짧은 이름의 부분 일치는 엉뚱한 개념을 고른다("AI" → "Chain") — 임베딩 쪽으로 넘긴다
        pattern = "%" + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        near = ctx.db.execute(
            base.where(Entity.name.ilike(pattern, escape="\\")).order_by(func.length(Entity.name)).limit(1)
        ).scalars().first()
        if near is not None:
            return near
    try:
        vec = ctx.embedder.embed([name])[0]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ToolError(f"임베딩 서비스에 닿지 못했다: {type(exc).__name__}") from exc
    dist = Entity.dense.cosine_distance(vec)
    top = [(e, 1 - d) for e, d in
           ctx.db.execute(base.add_columns(dist).where(Entity.dense.is_not(None)).order_by(dist).limit(3)).all()]
    if top and top[0][1] >= ENTITY_MATCH_MIN_SIM and (len(top) == 1 or top[0][1] - top[1][1] >= ENTITY_MATCH_MARGIN):
        return top[0][0]
    hints = [e.name for e, s in top if s >= ENTITY_HINT_MIN_SIM]
    if hints:
        raise ToolError(f"'{name}'과 정확히 맞는 개념이 없다. 비슷한 개념: {', '.join(hints)} — 맞는 것이 있으면 그 이름으로 다시 불러라")
    raise ToolError(f"'{name}' 개념을 그래프에서 찾지 못했다. search_documents로 자료를 찾아보라")


def _get_concept(ctx: _Ctx, a: ConceptArgs) -> _Result:
    ent = _find_entity(ctx, a.name)
    d = graph_view.node_detail(ctx.db, ctx.user_id, ent.id)
    if d is None:
        raise ToolError(f"'{ent.name}'은 아직 그래프 지표가 계산되지 않았다")

    def names(xs) -> list[str]:
        return [x.name for x in xs[:8]]
    payload = {
        "name": d.name, "state": d.state, "cards": d.card_count, "due_cards": d.due_card_count,
        "prerequisites": names(d.prerequisites), "dependents": names(d.dependents),
        "parents": names(d.parents), "children": names(d.children), "kinds": names(d.kinds),
        "related": names(d.related), "explanation": d.explanation,
        "matched_from": a.name if a.name.strip().lower() != d.name.lower() else None,
    }
    return _Result({k: v for k, v in payload.items() if v not in ([], None)},
                   f"{d.name}: 상태 {d.state}, 카드 {d.card_count}장(오늘 {d.due_card_count}), 선수 {len(d.prerequisites)}개")


def _get_learning_map(ctx: _Ctx, a: MapArgs) -> _Result:
    docs = ctx.db.execute(
        select(SourceDocument.id, SourceDocument.filename).where(
            SourceDocument.user_id == ctx.user_id,
            *([SourceDocument.collection_id == ctx.collection_id] if ctx.collection_id else []))   # 노트북 안이면 그 노트북 자료만
        .order_by(SourceDocument.created_at.desc())
    ).all()
    hit = [d for d in docs if a.document.lower().strip() in d.filename.lower()]
    if not hit:
        raise ToolError(f"'{a.document}' 문서가 없다. 있는 문서: {', '.join(d.filename for d in docs[:10]) or '(없음)'}")
    m = doc_map.document_map(ctx.db, ctx.user_id, hit[0].id)
    if m.mode == "expressions":   # 언어 습득형 — 단원별 표현 목록
        units = [{"unit": u.title, "expressions": [f"{x.text} = {x.gloss}" for x in u.items[:10]]} for u in m.expressions[:8]]
        n = sum(len(u.items) for u in m.expressions)
        return _Result({"document": m.filename, "workflow": "expressions", "summary": m.summary, "units": units},
                       f"{m.filename}: 단원 {len(m.expressions)}개, 표현 {n}개")
    topics = [
        {"topic": g.label or "먼저 알아둘 개념",
         "concepts": [c.name + (" (핵심)" if c.importance == "core" else "") for c in g.concepts[:10]]}
        for g in m.groups[:12]
    ]
    payload = {"document": m.filename, "summary": m.summary, "topics": topics, "background": m.background[:10]}
    return _Result({k: v for k, v in payload.items() if v not in ([], None)},
                   f"{m.filename}: 주제 {len(m.groups)}개, 개념 {m.concept_count}개")


def _get_review_status(ctx: _Ctx, a: ReviewArgs) -> _Result:
    la = planning.learning_assist(ctx.db, ctx.user_id)
    weak = la.weak_topics
    if a.topic:
        weak = [w for w in weak if a.topic.lower() in w.label.lower()]
    payload = {
        "today": la.today.isoformat(), "due_today": la.due_today,
        "next_7_days": [{"date": f.date.isoformat(), "cards": f.count} for f in la.forecast[:7]],
        "weak_topics": [{"topic": w.label, "weak_cards": w.weak_card_count} for w in weak[:5]],
        "exam_readiness": [
            {"title": r.title, "days_left": r.days_left, "cards": r.total, "mature": r.mature, "learning": r.learning, "new": r.new}
            for r in la.milestones[:5]
        ],
        "due_by_course": _due_by_course(ctx),
    }
    return _Result(payload, f"오늘 복습 {la.due_today}장, 약한 주제 {len(weak)}개")


def _due_by_course(ctx: _Ctx) -> list[dict]:
    """지금 복습할 카드 수를 과목(노트북)별로 — 일정 도구의 과목 이름과 이어 보게(12-03: '그 과목 복습 카드 없음'으로 잘못 답함)."""
    from app.models import Card
    rows = ctx.db.execute(
        select(Collection.name, func.count(Card.id))
        .join(AtomicDocument, AtomicDocument.id == Card.atomic_id)
        .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
        .join(Collection, Collection.id == SourceDocument.collection_id)
        .where(Card.user_id == ctx.user_id, Card.due <= func.now())
        .group_by(Collection.name).order_by(func.count(Card.id).desc())).all()
    return [{"course": name, "due": n} for name, n in rows[:10]]


WEEKDAYS = "월화수목금토일"


def _next_class(slots: list, now: datetime) -> dict | None:
    """수업 칸들 중 지금 이후 가장 가까운 시작(이번 주·다음 주) — 지금 진행 중이면 그 수업."""
    best = None
    for sl in slots:
        for add in range(8):
            day = now.date() + timedelta(days=add)
            if day.weekday() != sl.weekday:
                continue
            start = datetime.combine(day, datetime.strptime(sl.start, "%H:%M").time(), tzinfo=now.tzinfo)
            end = datetime.combine(day, datetime.strptime(sl.end, "%H:%M").time(), tzinfo=now.tzinfo)
            if end <= now:
                continue
            if best is None or start < best[0]:
                best = (start, sl, start <= now)
            break
    if best is None:
        return None
    start, sl, ongoing = best
    return {"date": start.date().isoformat(), "weekday": WEEKDAYS[sl.weekday], "start": sl.start, "end": sl.end,
            "location": sl.location, "ongoing": ongoing}


def _get_schedule(ctx: _Ctx, a: ScheduleArgs) -> _Result:
    """시간표 · 마일스톤 · 할 일을 과목(노트북) 이름으로 엮어서(0039 collection_id) — 12-03: 시간표를 에이전트가 못 보던 것을 붙임."""
    from zoneinfo import ZoneInfo

    from app.agents import timetable
    today, tz = planning.local_today(planning.DEFAULT_TZ)
    now = datetime.now(ZoneInfo(tz))
    until = today + timedelta(days=a.days)
    names = {c.id: c.name for c in ctx.db.scalars(select(Collection).where(Collection.user_id == ctx.user_id))}
    want = (a.course or "").strip().lower()
    keep = (lambda cid: bool(want) and want in (names.get(cid) or "").lower()) if want else (lambda cid: True)
    ms = [m for m in planning.list_milestones(ctx.db, ctx.user_id) if today <= m.date <= until and keep(m.collection_id)]
    tasks = [t for t in planning.list_tasks(ctx.db, ctx.user_id)
             if t.status != "done" and t.due_date is not None and t.due_date <= until and keep(t.collection_id)]
    by_course: dict = {}
    for sl in timetable.list_slots(ctx.db, ctx.user_id):
        if keep(sl.collection_id):
            by_course.setdefault(sl.collection_id, []).append(sl)
    today_classes = sorted(({"course": names.get(cid), "start": sl.start, "end": sl.end, "location": sl.location}
                            for cid, sls in by_course.items() for sl in sls if sl.weekday == today.weekday()),
                           key=lambda x: x["start"])
    courses = [{"course": names.get(cid), "professor": next((sl.professor for sl in sls if sl.professor), None),
                "times": [f"{WEEKDAYS[sl.weekday]} {sl.start}-{sl.end}" for sl in sorted(sls, key=lambda x: (x.weekday, x.start))],
                "next_class": _next_class(sls, now)} for cid, sls in by_course.items()]
    courses.sort(key=lambda c: (c["next_class"] or {}).get("date", "9999") + (c["next_class"] or {}).get("start", ""))
    payload = {
        "today": today.isoformat(), "weekday": WEEKDAYS[today.weekday()], "now": now.strftime("%H:%M"),
        "until": until.isoformat(), "days": a.days, "course_filter": a.course,
        "today_classes": today_classes,
        "courses": courses,
        "milestones": [{"title": m.title, "kind": m.kind, "date": m.date.isoformat(), "course": names.get(m.collection_id),
                        "tasks_done": m.task_done, "tasks_total": m.task_total} for m in sorted(ms, key=lambda m: m.date)[:10]],
        "tasks": [{"title": t.title, "due": t.due_date.isoformat(), "status": t.status, "overdue": t.due_date < today,
                   "course": names.get(t.collection_id)} for t in sorted(tasks, key=lambda t: t.due_date)[:15]],
    }
    return _Result(payload, f"오늘 수업 {len(today_classes)}개 · 과목 {len(courses)}개 · {a.days}일 안 마일스톤 {len(ms)}개, 할 일 {len(tasks)}개")


def _propose_task(ctx: _Ctx, a: ProposeArgs) -> _Result:
    """제안 큐에 적재만 한다. 날짜·연결은 코드가 검사·해석하고(모델이 낸 문자열을 그대로 믿지 않는다), 확정은 사용자."""
    if len(ctx.proposals) >= MAX_PROPOSALS_PER_RUN:
        raise ToolError(f"한 번에 제안은 {MAX_PROPOSALS_PER_RUN}개까지다 — 더 부르지 말고 끝내라")
    today, _tz = planning.local_today(planning.DEFAULT_TZ)
    due = None
    said = find_date_in_text(ctx.question, today)   # 사용자가 질문에서 말한 날짜 표현이 있으면 코드가 푼 값이 우선
    if said is not None and a.due_date:
        due = said[1]
    elif a.due_date:
        due = resolve_date(a.due_date, today)   # 날짜 계산은 코드가(core/dates) — 모델은 표현을 옮기기만
        if due is None:
            raise ToolError(f"due_date '{a.due_date}'를 날짜로 해석하지 못했다 — '다음 주 금요일', '3일 후' 같은 표현이나 "
                            f"YYYY-MM-DD로(오늘 {today.isoformat()})")
        if not today <= due <= today + timedelta(days=365):
            raise ToolError(f"due_date는 오늘({today.isoformat()})부터 1년 안이어야 한다")
    fields: dict = {"title": a.title.strip(), "due_date": due.isoformat() if due else None, "notes": a.notes}
    names: dict = {}
    if a.document:
        docs = ctx.db.execute(select(SourceDocument.id, SourceDocument.filename)
                              .where(SourceDocument.user_id == ctx.user_id)).all()
        hit = [d for d in docs if a.document.lower().strip() in d.filename.lower()]
        if not hit:
            raise ToolError(f"'{a.document}' 문서가 없다. 있는 문서: {', '.join(d.filename for d in docs[:10]) or '(없음)'}")
        fields["source_id"], names["document"] = str(hit[0].id), hit[0].filename
    if a.concept:
        ent = _find_entity(ctx, a.concept)
        fields["entity_id"], names["concept"] = str(ent.id), ent.name
    if a.milestone:
        ms = ctx.db.execute(select(Milestone).where(Milestone.user_id == ctx.user_id,
                                                    Milestone.title.ilike(f"%{a.milestone.strip()}%"))).scalars().first()
        if ms is None:
            raise ToolError(f"'{a.milestone}' 마일스톤이 없다 — 연결 없이 제안하거나 get_schedule로 확인하라")
        fields["milestone_id"], names["milestone"] = str(ms.id), ms.title
    s = PlanSuggestion(user_id=ctx.user_id, run_id=ctx.session_id, kind="agent_task",
                       ops=[{"op": "create", "target": "task", "fields": fields}],
                       reason={"question": ctx.question[:500], "tool": "propose_task"}, status="pending")
    ctx.db.add(s)
    ctx.db.flush()
    ctx.proposals.append(s)
    payload = {"proposal": f"P{len(ctx.proposals)}", "status": "승인 대기 — 사용자가 승인해야 할 일이 만들어진다",
               "title": fields["title"], "due_date": fields["due_date"], **names}
    if said is not None and a.due_date and said[1] == due:
        payload["due_date_from"] = f"질문의 '{said[0]}'(코드가 계산)"
    return _Result({k: v for k, v in payload.items() if v is not None},
                   f"할 일 제안 '{fields['title']}'" + (f"(마감 {fields['due_date']})" if due else "") + " — 승인 대기")


def _notebook_scope(ctx: _Ctx, name: str | None) -> UUID | None:
    """도구 인자의 노트북 이름 → id. 이름이 없으면 지금 노트북(노트북 채팅) 또는 전체(로비)."""
    if not name:
        return ctx.collection_id
    c = notebook_context.find_notebook(ctx.db, ctx.user_id, name)
    if c is None:
        names = notebook_context.notebook_names(ctx.db, ctx.user_id)
        raise ToolError(f"'{name}' 노트북이 없다. 있는 노트북: {', '.join(names) or '(없음)'}")
    return c.id


def _get_course_info(ctx: _Ctx, a: CourseInfoArgs) -> _Result:
    cid = _notebook_scope(ctx, a.notebook)
    kind = a.kind if a.kind in course_rules.KINDS else None
    items = course_info.list_items(ctx.db, ctx.user_id, cid)
    if kind:   # 종류로 거르되 그 종류 이름이 나오는 다른 항목(예: '과제 때 LLM 자제' 팁)도 함께 — 실측에서 과제 질문이 팁을 놓쳤다
        word = course_rules.KIND_LABEL[kind]
        items = [i for i in items if i.kind == kind or word in i.title or word in i.detail]
    if a.last_class and items:
        last = max((i.said_on for i in items if i.said_on), default=None)
        items = [i for i in items if i.said_on == last]
    if not items:
        raise ToolError("뽑아 둔 수업 정보가 없다 — search_lecture로 녹음 원문을 찾아본다")
    names = dict(ctx.db.execute(select(Collection.id, Collection.name).where(Collection.user_id == ctx.user_id)).all())
    rows = [{"notebook": names.get(i.collection_id), "kind": course_rules.KIND_LABEL.get(i.kind, i.kind), "title": i.title,
             "detail": i.detail, **({"due": i.due_date.isoformat() if i.due_date else i.due_text} if i.due_text else {}),
             "said_on": i.said_on.isoformat() if i.said_on else None,
             **({"at": notebook_context._clock(i.t_ms)} if i.t_ms is not None else {}),
             **({"page": i.page} if i.page else {}), "quote": i.quote,
             **({"updated_times": i.updates} if i.updates else {})} for i in items[:20]]
    return _Result({"items": rows}, f"수업 정보 {len(rows)}개")


def _suggest_notebook(ctx: _Ctx, a: SuggestArgs) -> _Result:
    c = notebook_context.find_notebook(ctx.db, ctx.user_id, a.notebook)
    if c is None:
        names = notebook_context.notebook_names(ctx.db, ctx.user_id)
        raise ToolError(f"'{a.notebook}' 노트북이 없다. 있는 노트북: {', '.join(names) or '(없음)'}")
    ctx.suggestion = NotebookSuggestionOut(collection_id=c.id, name=c.name, question=ctx.question[:1000])
    return _Result({"notebook": c.name, "status": "노트북에서 묻도록 버튼을 띄운다 — 개념 설명은 쓰지 않는다"}, f"'{c.name}'에서 묻기")


def _list_notebooks(ctx: _Ctx, a: NotebookArgs) -> _Result:
    nbs = notebook_context.notebooks(ctx.db, ctx.user_id, only=_notebook_scope(ctx, a.notebook))
    if not nbs:
        raise ToolError("노트북이 없다 — 로비에서 노트북을 만들고 자료를 올려야 한다")
    return _Result({"notebooks": nbs}, f"노트북 {len(nbs)}개")


def _get_quiz_results(ctx: _Ctx, a: NotebookArgs) -> _Result:
    r = notebook_context.quiz_results(ctx.db, ctx.user_id, _notebook_scope(ctx, a.notebook))
    if not r["quizzes"]:
        raise ToolError("만든 퀴즈가 없다 — 노트북 스튜디오에서 퀴즈를 만들 수 있다")
    return _Result(r, f"퀴즈 {len(r['quizzes'])}개, 자주 틀린 문항 {len(r['missed'])}개")


def _search_lecture(ctx: _Ctx, a: LectureArgs) -> _Result:
    hits = notebook_context.search_lecture(ctx.db, ctx.user_id, a.query, _notebook_scope(ctx, a.notebook))
    if not hits:
        raise ToolError(f"녹음 전사에서 '{a.query}'를 찾지 못했다 — 다른 낱말(영어 용어·줄임말)로 다시 찾거나 끝낸다")
    return _Result({"query": a.query, "segments": hits}, f"녹음에서 {len(hits)}곳")


RUNNERS: dict[str, Callable[[_Ctx, BaseModel], _Result]] = {
    "search_documents": _search_documents,
    "get_concept": _get_concept,
    "get_learning_map": _get_learning_map,
    "get_review_status": _get_review_status,
    "get_schedule": _get_schedule,
    "get_course_info": _get_course_info,
    "suggest_notebook": _suggest_notebook,
    "list_notebooks": _list_notebooks,
    "get_quiz_results": _get_quiz_results,
    "search_lecture": _search_lecture,
    "propose_task": _propose_task,
}


# --- 루프 ---------------------------------------------------------------------------------------------

def _parsed_args(raw: str) -> dict:
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {"_raw": raw}
    except json.JSONDecodeError:
        return {"_raw": raw[:500]}


def _execute(ctx: _Ctx, call: ToolCall, step: int, session_id: UUID) -> tuple[AssistantStepOut, str]:
    """도구 하나를 검사·실행하고 (화면 기록, 모델에게 돌려줄 관찰)을 낸다. 실패도 관찰이다."""
    t0 = time.monotonic()
    checked = ctx.registry.check(call)
    ref, error, result = "", checked.error, None
    if checked.ok:
        n_props = len(ctx.proposals)
        try:
            # 도구 하나 = SAVEPOINT 하나. 실패하면 이 도구가 쓴 것만 되돌린다 — 예전엔 세션 전체 rollback이라 같은 걸음의
            # 앞선 기록(llm_calls·tool_calls)과 이미 적재한 제안까지 사라졌다(코드 리뷰 2026-10-12)
            with ctx.db.begin_nested():
                result = RUNNERS[call.name](ctx, checked.args)
        except ToolError as exc:
            error = str(exc)
        except Exception as exc:  # 도구 버그가 대화 전체를 죽이지 않게 — 기록하고 관찰로 돌려준다
            log.exception("tool %s failed", call.name)
            error = f"도구 실행 오류({type(exc).__name__})"
        if result is None:
            del ctx.proposals[n_props:]   # 되돌린 SAVEPOINT 안에서 적재한 제안은 응답에도 넣지 않는다
    ms = int((time.monotonic() - t0) * 1000)
    if result is not None:
        # 자료 검색은 S번호로 근거가 되고, 나머지(학습 기록·일정)는 관찰 전체가 T번호 근거가 된다
        ref = ",".join(result.atom_refs) if call.name == "search_documents" else ctx.book.add_tool(call.name, observation(result.payload))
        for r in filter(None, ref.split(",")):
            ctx.tally.saw(r, step, call.name)
        obs = observation(result.payload if call.name == "search_documents" else {"ref": ref, **result.payload})
        summary = result.summary
    else:
        obs = observation({"error": error})
        summary = error or ""
    args = _parsed_args(call.arguments)
    ctx.db.add(ToolCallLog(
        user_id=ctx.user_id, session_id=session_id, step=step, tool=call.name, arguments=args,
        ok=result is not None, error=error, summary=summary[:500], latency_ms=ms,
    ))
    return AssistantStepOut(step=step, ref=ref, tool=call.name, arguments=args, ok=result is not None,
                            summary=summary, latency_ms=ms), obs


def _log_llm(ctx: _Ctx, llm: LLMProvider, purpose: str, usage, attempts: int, error: str | None, ms: int) -> None:
    """llm_calls 한 행 + 실행 기록의 토큰 합."""
    ctx.db.add(_llm_row(ctx.user_id, llm, purpose, usage, attempts, error, ms, run_id=ctx.session_id))
    ctx.tally.add_usage(getattr(llm, "model", "unknown"), usage)


def _llm_row(user_id: UUID, llm: LLMProvider, purpose: str, usage, attempts: int, error: str | None, ms: int,
             *, run_id: UUID | None = None) -> LLMCall:
    return llm_call_row(
        user_id=user_id, agent=AGENT, purpose=purpose, model=getattr(llm, "model", "unknown"),
        usage=usage, latency_ms=ms, attempts=attempts, ok=error is None, error=error, run_id=run_id,
    )


def _abstain(rejected: int, trace: list[AssistantStepOut], steps: int, stop: str) -> AssistantResponse:
    return AssistantResponse(answer=NO_GROUNDING_MESSAGE, grounded=False, rejected_count=rejected,
                             trace=trace, steps=steps, stop_reason=stop)


def run(
    question: str,
    user_id: UUID,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    compose_llm: LLMProvider | None = None,
    control: RunControl | None = None,
    run_id: UUID | None = None,
    session: UUID | None = None,
    record: bool = True,
    collection_id: UUID | None = None,
    lobby: bool = False,
    light: bool = False,
    light_resets_at: datetime | None = None,
) -> AssistantResponse:
    """llm = 도구를 고르는 모델, compose_llm = 답을 쓰는 모델(없으면 llm). 역할별로 다른 모델을 쓸 수 있게 나눴다 —
    도구 호출 벤치(devtools/tool_bench.py)가 역할마다 고른다('역할별 모델 선정').
    control = 진행 이벤트·중단·상한(없으면 설정값으로, 이벤트는 버림). run_id = tool_calls.session_id(실행 기록 묶음).
    session = 질문 세션(assistant_sessions, 없으면 새로) — 남의 세션이면 LookupError. record=False면 실행 기록을 남기지 않는다(벤치).
    실행 기록(assistant_runs)은 성공·기권·중단·상한뿐 아니라 예외로 끝나도 남긴다.
    light = 이번 창의 판단 모델 질문을 다 썼다(usage.question_model) → 걸음·작성 모두 가벼운 모델, 응답에 표시."""
    owns_db = db is None
    db = db or SessionLocal()
    if llm is None:   # 기본 경로: 걸음 = 설정 역할(기본 judge), 작성 = judge — 넘겨받은 llm이 있으면(벤치·테스트) 둘 다 그것
        step_role = get_settings().assistant_step_role
        llm = default_llm_provider("bulk" if light or step_role in ("bulk", "cheap") else "judge")
        # 로비는 정리된 기록(수업 정보·일정·복습)만 다뤄 작은 모델로 충분하다 — 판단 모델은 노트북 도우미(자료 근거·추론)에
        composer = compose_llm or default_llm_provider("bulk" if lobby or light else "judge")
    else:
        composer = compose_llm or llm
    control = control or RunControl.from_settings()
    try:
        where = "notebook" if collection_id else "lobby" if lobby else "library"
        conversation = run_log.open_session(db, user_id, session, question, scope=where, collection_id=collection_id).id if record else None
        if record:
            db.commit()
        control.begin()
        session_id = run_id or uuid.uuid4()
        embedder = observed_embedding_provider(db, user_id, AGENT, embedder or default_embedding_provider(), run_id=session_id)
        book = EvidenceBook()
        ctx = _Ctx(db, user_id, embedder, book, session_id=session_id, question=question, control=control,
                   collection_id=collection_id, lobby=lobby and collection_id is None)
        control.send("start", run_id=str(session_id), session_id=str(conversation) if conversation else None,
                     deadline_s=control.deadline_s, max_llm_calls=control.max_llm_calls)
        trace: list[AssistantStepOut] = []
        try:
            resp = _answer(ctx, question, llm, composer, session_id, trace)
        except Exception as exc:
            db.rollback()
            if record:
                run_log.save(db, run_id=session_id, user_id=user_id, session_id=conversation, question=question, resp=None,
                             tally=ctx.tally, evidence=run_log.evidence_rows(book, ctx.tally),
                             latency_ms=_ms_since(control), llm_calls=control.llm_calls, error=f"{type(exc).__name__}: {exc}")
            raise
        # 이번 실행의 제안(승인 대기) — 답이 기권이어도 제안은 큐에 남아 있으므로 같이 돌려준다
        resp.proposals = [planning.suggestion_out(db, s) for s in ctx.proposals]
        resp.run_id = session_id
        resp.session_id = conversation
        resp.llm_calls = control.llm_calls
        resp.light_model, resp.light_resets_at = light, light_resets_at if light else None
        if record:
            run_log.save(db, run_id=session_id, user_id=user_id, session_id=conversation, question=question, resp=resp,
                         tally=ctx.tally, evidence=run_log.evidence_rows(book, ctx.tally),
                         latency_ms=_ms_since(control), llm_calls=control.llm_calls)
        return resp
    finally:
        if owns_db:
            db.close()


def _ms_since(control: RunControl) -> int:
    return int((control.clock() - control.started) * 1000) if control.started else 0


def _answer(ctx: _Ctx, question: str, llm: LLMProvider, composer: LLMProvider, session_id: UUID,
            trace: list[AssistantStepOut]) -> AssistantResponse:
    """수집 → 작성 → 검증."""
    db, book = ctx.db, ctx.book
    steps, stop = _collect(ctx, question, llm, session_id, trace)
    db.commit()
    if ctx.suggestion and not any(t.ok and t.tool not in ("suggest_notebook", "list_notebooks") for t in trace):
        # 로비가 노트북으로 넘기기만 했다 — 작성 단계를 부르지 않는다(비용 0, 화면은 '그 노트북에서 묻기' 버튼)
        return AssistantResponse(answer="", grounded=False, trace=trace, steps=steps, stop_reason=stop,
                                 notebook_suggestion=ctx.suggestion)
    if stop == "cancelled" and not book.atoms and not book.tools:
        return _abstain(0, trace, steps, stop)
    # 근거가 하나도 없어도 작성은 한다 — 기권 대신 자료 밖 보충(일반 설명·웹)을 고르게

    # 중단·상한으로 수집이 끊겨도 모은 근거가 있으면 작성·검증은 한다(부분 답) — 작성 1회 몫은 상한에서 미리 남겨 두었다
    ctx.control.send("compose", partial=stop in ("cancelled", "deadline", "budget"), stop_reason=stop)
    ctx.control.count_llm()
    t0 = time.monotonic()
    try:
        # 로비는 자료 밖 보충을 하지 않는다 — 노트북·서재 질문만 '근거도 보충도 없는' 출력을 되돌린다
        result = composer.structured(AssistantComposeOut, system=COMPOSE_SYSTEM_PROMPT, user=build_compose_prompt(question, book),
                                     check=None if ctx.lobby else outside_problem)
    except StructuredOutputError as exc:
        _log_llm(ctx, composer, "assistant_compose", None, 0, str(exc)[:500], _ms(t0))
        db.commit()
        # 근거가 없던 실행의 작성 실패는 예전처럼 '근거 없음' 기권 — 오류로 적으면 기권 통계가 흐려진다
        return _abstain(0, trace, steps, "error" if book.atoms or book.tools else stop)
    _log_llm(ctx, composer, "assistant_compose", result.usage, result.attempts, None, _ms(t0))
    db.commit()
    resp = _verify(ctx, result.parsed, trace, steps, stop)
    resp.notebook_suggestion = ctx.suggestion
    if ctx.lobby:   # 로비는 자료 밖 보충(일반 설명·웹)을 하지 않는다 — 그건 노트북 도우미의 일
        return resp
    return _supplement(ctx, question, result.parsed, resp, composer, session_id, trace)


OUTSIDE_NOTE = "자료에는 이 내용이 없습니다."
WEB_RESULTS = 5   # 웹 검색 결과 수 — W번호 발췌가 곧 검증 기준이라 많이 넣을수록 작성 입력만 커진다


def _supplement(ctx: _Ctx, question: str, composed: AssistantComposeOut, resp: AssistantResponse, composer: LLMProvider,
                session_id: UUID, trace: list[AssistantStepOut]) -> AssistantResponse:
    """자료 밖 보충 — 문서 근거 답(claims)과 섞지 않는 두 번째 블록.
    general = 작성 단계가 쓴 일반 설명(도구 호출 없음, 근거로 세지 않음, 숫자·번호 금지 — tools.clean_general).
    web = 확인이 필요한 사실일 때만 검색 1회 → W번호 발췌로 다시 쓰고 발췌와 대조해 통과한 문장만.
    웹 검색이 꺼져 있으면(공급자 none) web은 general로 내린다 — 일반 설명 문장이 없으면 보충 없음."""
    outside = composed.outside
    if outside == "none" and not resp.grounded and any(g.strip() for g in composed.general):
        outside = "general"   # 근거 문장이 검증에서 모두 떨어졌으면 — 모델이 써 둔 일반 설명이 있으면 기권 대신 그것으로
    if outside == "web" and (get_settings().web_search_provider == "none" or not composed.web_query.strip()
                             or ctx.control.cancel.is_set() or ctx.control.llm_calls + 1 > ctx.control.max_llm_calls):
        outside = "general"
    supplement: list[SupplementOut] = []
    if outside == "general":
        kept, dropped = clean_general(composed.general, len(resp.claims))
        for text, why in dropped:
            ctx.tally.reject(text, [], why)
        supplement = [SupplementOut(text=t, kind="general") for t in kept]
    elif outside == "web":
        supplement = _web_supplement(ctx, question, composed.web_query.strip(), composer, session_id, trace)
        resp.trace = list(trace)   # 응답 모델은 trace를 복사해 들고 있다 — 웹 검색 걸음을 더한 목록으로 바꾼다
    resp.outside = outside if supplement or outside == "web" else "none"
    resp.supplement = supplement
    resp.web_sources = [WebSourceOut(ref=r, title=t, url=u, snippet=sn) for r, (t, u, sn) in ctx.book.web.items()
                        if any(r in x.refs for x in supplement)]
    for n, x in enumerate(supplement):
        ctx.control.send("supplement", index=n, supplement=x.model_dump(mode="json"),
                         sources=[w.model_dump(mode="json") for w in resp.web_sources if w.ref in x.refs])
    if not resp.grounded and (supplement or outside == "web"):
        # 기권 대신: 자료에 없음을 먼저 밝히고 보충을 붙인다(웹에서도 못 찾았으면 그렇게 말한다)
        tail = " ".join(x.text for x in supplement) or "웹에서도 확인하지 못했습니다."
        resp.answer = f"{OUTSIDE_NOTE} {tail}"
    return resp


def _web_supplement(ctx: _Ctx, question: str, query: str, composer: LLMProvider, session_id: UUID,
                    trace: list[AssistantStepOut]) -> list[SupplementOut]:
    step = (trace[-1].step if trace else 0) + 1
    ctx.control.send("tool_start", step=step, tool="web_search", arguments={"query": query})
    t0 = time.monotonic()
    searcher = observed_web_search_provider(ctx.db, ctx.user_id, AGENT, default_web_search_provider(), run_id=session_id)
    try:
        results = searcher.search(query, max_results=WEB_RESULTS)
        error = None
    except Exception as exc:  # noqa: BLE001 — 검색 공급자 오류는 보충 없음으로(답 전체를 깨지 않는다)
        results, error = [], f"웹 검색 오류({type(exc).__name__})"
    refs = [ctx.book.add_web(w.title, w.url, w.snippet) for w in results]
    for ref in refs:
        ctx.tally.saw(ref, step, "web_search")
    rec = AssistantStepOut(step=step, ref=",".join(refs), tool="web_search", arguments={"query": query}, ok=error is None,
                           summary=error or f"웹 결과 {len(results)}개", latency_ms=_ms(t0))
    ctx.db.add(ToolCallLog(user_id=ctx.user_id, session_id=session_id, step=step, tool="web_search", arguments={"query": query},
                           ok=error is None, error=error, summary=rec.summary, latency_ms=rec.latency_ms))
    trace.append(rec)
    ctx.control.send("tool_end", **rec.model_dump(mode="json"))
    ctx.db.commit()
    if not refs:
        return []
    ctx.control.count_llm()
    t0 = time.monotonic()
    try:
        out = composer.structured(WebComposeOut, system=WEB_COMPOSE_SYSTEM_PROMPT, user=build_web_compose_prompt(question, ctx.book),
                                  check=lambda o: _web_ref_problem(o, ctx.book))
    except StructuredOutputError as exc:
        _log_llm(ctx, composer, "assistant_web_compose", None, 0, str(exc)[:500], _ms(t0))
        ctx.db.commit()
        return []
    _log_llm(ctx, composer, "assistant_web_compose", out.usage, out.attempts, None, _ms(t0))
    # W 문장도 근거 대조(web): 인용한 발췌와 같은 임베딩 검증을 통과해야 보인다
    ids = {ref: uuid.uuid5(uuid.NAMESPACE_URL, f"{session_id}/{ref}") for ref in ctx.book.web}
    retrieved = {ids[ref]: snippet for ref, (_t, _u, snippet) in ctx.book.web.items()}
    claims = [(c, [x.strip().upper() for x in c.refs if x.strip().upper() in ids]) for c in out.parsed.claims if c.text.strip()]
    claims = [(c, rs) for c, rs in claims if rs]
    if not claims:
        ctx.db.commit()
        return []
    v = citation.verify([citation.Claim(text=c.text, source_ids=tuple(ids[r] for r in rs)) for c, rs in claims], retrieved,
                        similarity_fn=_make_similarity_fn(ctx.embedder))
    kept = []
    for (c, rs), checked in zip(claims, v.claims, strict=True):
        if checked.is_publishable:
            kept.append(SupplementOut(text=c.text, kind="web", refs=rs, support=checked.support))
        else:
            ctx.tally.reject(c.text, rs, checked.verdict.value, checked.support)
    ctx.db.commit()
    return kept[:MAX_GENERAL]


def _web_ref_problem(out: WebComposeOut, book: EvidenceBook) -> str | None:
    bad = [r for c in out.claims for r in c.refs if r.strip().upper() not in book.web]
    return f"refs는 W번호({', '.join(book.web)})만 쓸 수 있다: {', '.join(bad[:5])}" if bad else None


_WEEKDAYS = "월화수목금토일"


def situation(ctx: _Ctx) -> str:
    """지금 어디서 묻는지 — 노트북 채팅이면 그 노트북(도구가 저절로 그 범위), 로비면 노트북 목록. 내용은 도구로 확인한다."""
    if ctx.collection_id:
        c = ctx.db.get(Collection, ctx.collection_id)
        n = ctx.db.scalar(select(func.count()).select_from(SourceDocument).where(SourceDocument.collection_id == ctx.collection_id)) or 0
        return f"지금 위치: 노트북 '{c.name if c else '?'}' 안(자료 {n}개). 도구는 이 노트북 범위로 찾는다 — 다른 노트북은 notebook 인자로."
    names = notebook_context.notebook_names(ctx.db, ctx.user_id)
    if not ctx.lobby:   # 옛 서재 질문칸 — 모든 자료
        return f"지금 위치: 서재(모든 자료). 노트북: {', '.join(names) or '(없음)'}. 과목을 가리키는 질문이면 notebook 인자로 좁힌다."
    return (f"지금 위치: 로비. 노트북: {', '.join(names) or '(없음)'}. 과목을 가리키는 질문이면 notebook 인자로 좁힌다.\n"
            "로비에서는 수업 정보(과제·시험·공지·팁)·일정·복습·퀴즈 기록·노트북 현황만 다룬다. 과제·시험·공지는 get_course_info, "
            "없으면 search_lecture. 개념 설명·자료 내용 질문은 답하지 말고 suggest_notebook으로 그 노트북에 넘긴다.")


def date_table(today: date, tz: str) -> str:
    """오늘·이번 주 날짜(월~일) — 일정 질문의 기준. 도구 호출 벤치(2026-10-12): "다음 주 금요일"을 9b는 10/30, 35B는 10/16으로
    계산했고, 이번·다음 주 날짜표를 줘도 10/17·10/25를 골랐다(정답 10/23). 그래서 할 일 마감일은 모델에 계산시키지 않고
    propose_task가 사용자 질문의 날짜 표현을 코드로 푼다(core/dates.find_in_text). 이 줄은 참고용."""
    monday = today - timedelta(days=today.weekday())
    week = " ".join(f"{d.isoformat()}({_WEEKDAYS[d.weekday()]})" for d in (monday + timedelta(days=i) for i in range(7)))
    return f"오늘: {today.isoformat()}({_WEEKDAYS[today.weekday()]}, {tz}) · 이번 주 {week}"


def _collect(ctx: _Ctx, question: str, llm: LLMProvider, session_id: UUID,
             trace: list[AssistantStepOut]) -> tuple[int, str]:
    """수집 단계(ReAct). 반환: (도구를 고른 걸음 수, 멈춘 이유)."""
    control = ctx.control
    if not hasattr(llm, "tool_step"):
        # 도구 호출을 못 하는 프로바이더(목업 모드 등) — 고정 워크플로우로 내려간다: 질문으로 자료 검색 한 번
        return _search_once(ctx, question, session_id, trace)
    today, tz = planning.local_today(planning.DEFAULT_TZ)
    system = f"{STEP_SYSTEM_PROMPT}\n{situation(ctx)}\n{date_table(today, tz)}"
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    tools = ctx.registry.definitions()
    nudged = False
    first = 1
    if _should_prefetch(ctx, question):
        # 노트북 질문은 거의 늘 자료 검색이 첫 걸음이었다 — 그 걸음(판단 모델 1회, 5~15초)을 코드가 대신한다(11-16 검토).
        # 모델은 결과를 본 상태에서 시작해 충분하면 바로 끝내고, 모자라면 다른 검색어·도구를 고른다
        query = question.split(HEARD_MARK, 1)[0].strip()[:300]
        call = ToolCall("prefetch", "search_documents", json.dumps({"query": query}, ensure_ascii=False))
        control.send("step", step=1, phase="decided", tools=[call.name])
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}]})
        messages.append({"role": "tool", "tool_call_id": call.id, "content": _run_call(ctx, call, 1, session_id, trace)})
        ctx.db.commit()
        first = 2
    for step in range(first, MAX_STEPS + 1):
        halt = control.collect_stop()
        if halt:
            return step - 1, halt
        control.send("step", step=step, phase="thinking")
        t0 = time.monotonic()
        # 되묻는 걸음은 제안 도구만 내놓고 도구 호출을 요구한다 — 문장으로 되물어도 9b가 또 글로 끝냈다(화면 실측 2026-10-12)
        forced = nudged and not any(t.tool == "propose_task" for t in trace)
        step_tools = [d for d in tools if d["function"]["name"] == "propose_task"] if forced else tools
        control.count_llm()
        try:
            out = (llm.tool_step(messages, step_tools, tool_choice="required", max_tokens=STEP_MAX_TOKENS) if forced
                   else llm.tool_step(messages, tools, max_tokens=STEP_MAX_TOKENS))
        except StructuredOutputError as exc:
            _log_llm(ctx, llm, "assistant_step", None, 0, str(exc)[:500], _ms(t0))
            if step == first and first > 1:   # 미리 찾은 결과는 있다 — 그것으로 작성한다
                return first - 1, "fallback"
            if step == 1 and not trace:
                # 첫 걸음부터 실패 — 도구 호출을 지원하지 않는 작은 모델(노트북 비상용 gemma e4b 등)이거나 서버 오류.
                # 기권으로 끝내지 않고 고정 워크플로(질문으로 검색 1회 → 작성 → 검증)로 내려간다(폴백)
                return _search_once(ctx, question, session_id, trace)
            return step - 1, "error"
        _log_llm(ctx, llm, "assistant_step", out.usage, 1, None, _ms(t0))
        if not out.tool_calls:
            # 종료 조건 검사(하네스): 할 일을 만들어 달라는 요청인데 제안 도구를 부르지 않고 끝내려 하면 한 번만 되묻는다
            if not nudged and wants_task(question) and not any(t.tool == "propose_task" and t.ok for t in trace):
                nudged = True
                messages.append({"role": "assistant", "content": out.content or ""})
                messages.append({"role": "user", "content": TASK_NUDGE})
                continue
            if forced:   # 되물어도 도구를 안 불렀다(로컬 서버는 tool_choice를 무시한다) → 하네스 대체 경로
                halt = control.collect_stop()
                if halt:
                    return step - 1, halt
                _fallback_proposal(ctx, question, llm, step, session_id, trace)
            return step - 1, "done"
        calls = out.tool_calls[:MAX_CALLS_PER_STEP]
        control.send("step", step=step, phase="decided", tools=[c.name for c in calls])
        messages.append({"role": "assistant", "content": out.content or "", "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in calls
        ]})
        for c in calls:
            if control.cancel.is_set():   # 같은 걸음의 남은 도구는 실행하지 않는다 — 수집은 여기서 끝(작성은 아래에서)
                ctx.db.commit()
                return step, "cancelled"
            obs = _run_call(ctx, c, step, session_id, trace)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": obs})
        ctx.db.commit()
        if {c.name for c in calls} <= RECORD_TOOLS and all(t.ok for t in trace[-len(calls):]) and not wants_task(question):
            return step, "done"
    return MAX_STEPS, "max_steps"


def _should_prefetch(ctx: _Ctx, question: str) -> bool:
    """노트북 안 질문이고 할 일 요청이 아니면 질문으로 먼저 찾는다(로비·서재는 도구가 다양해 모델이 고른다)."""
    return ctx.collection_id is not None and not ctx.lobby and not wants_task(question) \
        and bool(question.split(HEARD_MARK, 1)[0].strip())


def _run_call(ctx: _Ctx, call: ToolCall, step: int, session_id: UUID, trace: list[AssistantStepOut]) -> str:
    """도구 하나 실행 + 진행 이벤트(tool_start → tool_end, 제안이면 proposal). 반환 = 모델에게 돌려줄 관찰."""
    ctx.control.send("tool_start", step=step, tool=call.name, arguments=_parsed_args(call.arguments))
    n_props = len(ctx.proposals)
    rec, obs = _execute(ctx, call, step, session_id)
    trace.append(rec)
    ctx.control.send("tool_end", **rec.model_dump(mode="json"))
    for p in ctx.proposals[n_props:]:
        ctx.control.send("proposal", **planning.suggestion_out(ctx.db, p).model_dump(mode="json"))
    return obs


def _fallback_proposal(ctx: _Ctx, question: str, llm: LLMProvider, step: int, session_id: UUID,
                       trace: list[AssistantStepOut]) -> None:
    """에이전트가 끝내 제안 도구를 고르지 않을 때(화면 실측 2026-10-12: 9b가 일정만 보고 "할 일은 없습니다"로 끝냄, 되묻기·도구 목록
    좁히기·tool_choice=required도 무시) — 하네스가 구조화 출력 한 번으로 필드를 뽑아 **같은 propose_task 경로**로 제안한다.
    날짜·문서 연결 검사, 제안 큐(사용자 승인)는 그대로다. 기록에는 하네스가 대신 부른 것으로 남긴다."""
    docs = [r[0] for r in ctx.db.execute(select(SourceDocument.filename).where(SourceDocument.user_id == ctx.user_id)).all()]
    ctx.control.count_llm()
    t0 = time.monotonic()
    try:
        res = llm.structured(TaskDraftOut, system=DRAFT_SYSTEM_PROMPT,
                             user=f"문서 목록: {', '.join(docs) or '(없음)'}\n요청: {question}")
    except StructuredOutputError as exc:
        _log_llm(ctx, llm, "assistant_draft", None, 0, str(exc)[:500], _ms(t0))
        return
    _log_llm(ctx, llm, "assistant_draft", res.usage, res.attempts, None, _ms(t0))
    d = res.parsed
    args = {"title": d.title, "due_date": d.due, "document": d.document if d.document in docs else None}
    n = len(trace)
    _run_call(ctx, ToolCall("harness-fallback", "propose_task", json.dumps(args, ensure_ascii=False)), step, session_id, trace)
    trace[n].summary = f"(하네스 대체 호출) {trace[n].summary}"
    ctx.db.commit()


def _search_once(ctx: _Ctx, question: str, session_id: UUID, trace: list[AssistantStepOut]) -> tuple[int, str]:
    """고정 워크플로 폴백: 노트북이면 질문으로 자료 검색 한 번, 로비면 수업 정보를 한 번 본다(로비는 원문을 보지 않는다)."""
    tool, args = ("get_course_info", {}) if ctx.lobby else ("search_documents", {"query": question[:300]})
    ctx.control.send("step", step=1, phase="decided", tools=[tool])
    _run_call(ctx, ToolCall("fallback", tool, json.dumps(args, ensure_ascii=False)), 1, session_id, trace)
    return 1, "fallback"


def _verify(ctx: _Ctx, composed: AssistantComposeOut, trace: list[AssistantStepOut],
            steps: int, stop: str) -> AssistantResponse:
    """검증 단계. S번호가 있는 문장 → 인용 검증. T번호만 있는 문장 → 그 관찰이 이번 턴에 있었고 수치가 관찰과 맞는지.
    책에 없는 번호를 하나라도 쓴 문장은 버린다(환각 인용)."""
    ctx.control.send("verify", claims=len(composed.claims))
    kept: dict[int, AssistantClaimOut] = {}
    to_check: list[tuple[int, citation.Claim, list[str]]] = []
    rejected = 0
    for i, c in enumerate(composed.claims):
        if not c.text.strip():
            continue
        atoms, tools, unknown = split_refs(c.refs, ctx.book)
        if unknown or (not atoms and not tools):
            rejected += 1
            ctx.tally.reject(c.text, c.refs, "unknown_ref" if unknown else "no_ref")
        elif atoms:
            to_check.append((i, citation.Claim(text=c.text, source_ids=tuple(dict.fromkeys(atoms))), tools))
        elif numbers_supported(c.text, [ctx.book.tools[r][1] for r in tools]):
            kept[i] = AssistantClaimOut(text=c.text, tool_refs=tools)
        else:
            rejected += 1
            ctx.tally.reject(c.text, c.refs, "numbers_mismatch")

    publishable = []
    if to_check:
        lang_fn = detect_language if get_settings().cross_lingual_entailment == "grounding_only" else None
        retrieved = ctx.book.retrieved()
        # 검증에 쓸 문장·인용 근거 본문을 한 번에 임베딩한다 — 문장마다 따로 부르면(같은 근거도 다시) 답 하나에 5~6회·약 5초였다
        # (실측 2026-10-14). 검증 규칙·임계값은 그대로, 같은 텍스트의 같은 벡터를 미리 계산해 둘 뿐이다(불변)
        texts = list(dict.fromkeys([cl.text for _i, cl, _t in to_check]
                                   + [retrieved[sid] for _i, cl, _t in to_check for sid in cl.source_ids if sid in retrieved]))
        try:
            known = dict(zip(texts, ctx.embedder.embed(texts), strict=True)) if texts else {}
        except Exception:  # noqa: BLE001 — 한 번에 실패하면 예전처럼 문장마다(그때 실패하면 검증 단계가 처리)
            known = {}
        v = citation.verify([cl for _i, cl, _t in to_check], retrieved,
                            similarity_fn=_make_similarity_fn(ctx.embedder, known), lang_fn=lang_fn)
        for (i, _cl, tools), checked in zip(to_check, v.claims, strict=True):
            # 자료(S)와 학습 기록(T)을 함께 인용한 문장은 숫자도 본다 — 문장의 수가 인용한 관찰·원문 어디에도 없으면 탈락
            # (예전: S가 섞이면 인용 검증만 하고 숫자 검사를 건너뛰었다 — 처음 보는 사람 관점 검토, 2026-10-14)
            mixed_ok = not tools or numbers_supported(
                checked.claim.text, [ctx.book.tools[r][1] for r in tools] + [retrieved[a] for a in checked.claim.source_ids if a in retrieved])
            if checked.is_publishable and mixed_ok:
                publishable.append(checked)
                kept[i] = AssistantClaimOut(text=checked.claim.text, source_ids=list(checked.claim.source_ids), tool_refs=tools,
                                            support=checked.support, confidence=citation.confidence_level(checked))
            else:
                rejected += 1
                ctx.tally.reject(checked.claim.text, composed.claims[i].refs, checked.verdict.value, checked.support)
    ctx.db.commit()  # 검증 중 임베딩 호출의 llm_calls 행
    if not kept:
        return _abstain(rejected, trace, steps, stop)
    claims = [kept[i] for i in sorted(kept)]
    sources = _located_sources(ctx.db, ctx.user_id, publishable, ctx.book.retrieved())
    # 검증을 통과한 문장만 하나씩 내보낸다 — 검증 전 문장(토큰 스트리밍)은 화면에 나가지 않는다
    by_id = {s.id: s for s in sources}
    for n, c in enumerate(claims):
        ctx.control.send("claim", index=n, claim=c.model_dump(mode="json"),
                         sources=[by_id[sid].model_dump(mode="json") for sid in c.source_ids if sid in by_id])
    return AssistantResponse(
        answer=" ".join(c.text for c in claims), grounded=True, rejected_count=rejected, claims=claims,
        sources=sources, trace=trace, steps=steps, stop_reason=stop,
    )


def _located_sources(db: Session, user_id: UUID, publishable, bodies: dict[UUID, str]):
    """근거 목록 + 인용 문장 기준 원문 위치. 위치 찾기가 실패해도 근거 목록은 그대로다."""
    by_source: dict[UUID, list[str]] = {}
    for c in publishable:
        for sid in c.claim.source_ids:
            by_source.setdefault(sid, []).append(c.claim.text)
    return source_anchor.refine_sources(db, user_id, _cited_sources(db, user_id, publishable), by_source, bodies)


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def _cited_sources(db: Session, user_id: UUID, publishable) -> list[QASourceOut]:
    """검증을 통과한 문장들이 인용한 원자문서를 첫 인용 순으로 — 화면의 [1], [2] 번호가 이 순서다."""
    order: list[UUID] = []
    for c in publishable:
        for sid in c.claim.source_ids:
            if sid not in order:
                order.append(sid)
    if not order:
        return []
    rows = {
        r.id: r for r in db.execute(
            select(AtomicDocument.id, AtomicDocument.title, AtomicDocument.source_id,
                   SourceDocument.filename, DocumentSection.path, AtomicDocument.page_start, AtomicDocument.anchor_text)
            .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
            .outerjoin(DocumentSection, DocumentSection.id == AtomicDocument.section_id)
            .where(AtomicDocument.id.in_(order), AtomicDocument.user_id == user_id)
        ).all()
    }
    top_entity: dict[UUID, UUID] = {}
    for atomic_id, entity_id, _pr in db.execute(
        select(Mention.atomic_id, Mention.entity_id, NodeMetric.pagerank)
        .join(NodeMetric, (NodeMetric.node_id == Mention.entity_id) & (NodeMetric.node_kind == "entity"))
        .where(Mention.atomic_id.in_(order), NodeMetric.user_id == user_id)
        .order_by(Mention.atomic_id, NodeMetric.pagerank.desc())
    ).all():
        top_entity.setdefault(atomic_id, entity_id)
    return [
        QASourceOut(
            id=i, title=rows[i].title, source_id=rows[i].source_id, source_filename=rows[i].filename,
            section_path=list(rows[i].path or []), entity_id=top_entity.get(i),
            page=None if rows[i].page_start is None else rows[i].page_start + 1, anchor_text=rows[i].anchor_text,
        )
        for i in order if i in rows
    ]

"""학습 도우미 에이전트. 질문과 도구 관찰이 LLM으로 가므로 동의가 필요하다. 답은 인용 검증을 지난 문장만.

POST /assistant         한 번에 최종 답(벤치·테스트·스트리밍 실패 시 대체 경로)
POST /assistant/stream 같은 실행을 SSE로 — 진행 이벤트(걸음·도구·작성·검증) → 검증 통과 문장 → done
POST /assistant/runs/{run_id}/cancel  중단 — 실행은 그때까지 모은 근거로 부분 답을 내고 done으로 끝난다
GET /assistant/runs · /assistant/runs/{run_id} 실행 기록 목록·상세 — 다시 열기는 LLM 호출 없음
GET /assistant/sessions 질문 세션(질문칸의 대화) 목록(B1)
"""
import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agents import assistant as assistant_agent
from app.agents import run_log, usage
from app.api.deps import consented_user, current_user
from app.db import get_db
from app.models import Collection, User
from app.schemas import (
    AssistantRequest,
    AssistantResponse,
    AssistantRunDetailOut,
    AssistantRunPage,
    AssistantSessionOut,
)

log = logging.getLogger(__name__)
router = APIRouter()

KEEPALIVE_S = 15.0   # 걸음 하나가 오래 걸려도(로컬 26B ≈ 1분) 프록시·터널이 유휴 연결을 끊지 않게 주석 줄을 보낸다
_END = object()


def _check_collection(db: Session, user: User, collection_id: UUID | None) -> None:
    if collection_id is not None:
        c = db.get(Collection, collection_id)
        if c is None or c.user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "notebook not found")


def _check_session(db: Session, user: User, session_id: UUID | None) -> None:
    """이어 묻는 세션이 그 사용자 것인지 — 남의 세션·없는 세션은 404. 스트림은 시작 전에 막아야 상태 코드로 알린다."""
    if session_id is not None and run_log.owned_session(db, user.id, session_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "session not found")


def _question_budget(db: Session, user: User) -> dict:
    """질문 전 사용량 한도: 창·주 한도에 닿았으면 429 usage_limit, 판단 모델 질문을 다 썼으면 가벼운 모델로."""
    try:
        usage.ensure_budget(db, user.id)
    except usage.UsageLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            {"code": "usage_limit", "resets_at": exc.resets_at.isoformat() if exc.resets_at else None}) from None
    light, resets = usage.question_model(db, user.id)
    return {"light": light, "light_resets_at": resets}


@router.post("", response_model=AssistantResponse)
def ask(req: AssistantRequest, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> AssistantResponse:
    _check_session(db, user, req.session_id)
    _check_collection(db, user, req.collection_id)
    budget = _question_budget(db, user)
    return assistant_agent.run(req.question, user.id, db=db, session=req.session_id, collection_id=req.collection_id,
                               lobby=req.lobby, **budget)


def _sse(kind: str, data: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.post("/stream")
async def ask_stream(req: AssistantRequest, db: Session = Depends(get_db),
                     user: User = Depends(consented_user)) -> StreamingResponse:
    _check_session(db, user, req.session_id)
    _check_collection(db, user, req.collection_id)
    budget = _question_budget(db, user)
    user_id = user.id          # 의존성 세션이 닫혀도 쓰도록 미리 꺼낸다 — 실행은 작업 스레드가 자기 세션으로 한다
    run_id = uuid.uuid4()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def emit(kind: str, data: dict) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, (kind, data))

    control = assistant_agent.RunControl.from_settings(emit)
    assistant_agent.register_run(run_id, user_id, control)

    def work() -> None:
        try:
            resp = assistant_agent.run(req.question, user_id, control=control, run_id=run_id, session=req.session_id,
                                       collection_id=req.collection_id, lobby=req.lobby, **budget)
            emit("done", resp.model_dump(mode="json"))
        except Exception:
            log.exception("assistant stream run failed")
            emit("error", {"message": "답을 만들지 못했습니다", "run_id": str(run_id)})
        finally:
            assistant_agent.unregister_run(run_id)
            loop.call_soon_threadsafe(queue.put_nowait, (_END, None))

    loop.run_in_executor(None, work)

    async def events() -> AsyncIterator[str]:
        try:
            while True:
                try:
                    kind, data = await asyncio.wait_for(queue.get(), KEEPALIVE_S)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if kind is _END:
                    return
                yield _sse(kind, data)
        finally:
            # 연결이 끊기면(탭 닫기·fetch 중단) 실행에도 중단 신호 — 남은 걸음을 돌지 않는다. 이미 끝났으면 아무 일도 없다
            control.cancel.set()

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        # 프록시·압축이 이벤트를 모아 두지 않게(Next 프록시는 no-transform이면 압축하지 않는다, nginx류는 X-Accel-Buffering)
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel(run_id: UUID, user: User = Depends(current_user)) -> dict:
    """중단 버튼. 스트림은 열린 채로 부분 답(stop_reason=cancelled)과 done이 온다. 남의 실행·이미 끝난 실행은 404."""
    if not assistant_agent.cancel_run(run_id, user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return {"run_id": str(run_id), "cancelling": True}


@router.get("/runs", response_model=AssistantRunPage)
def runs(limit: int = Query(20, ge=1, le=run_log.PAGE_MAX), before: datetime | None = None, session_id: UUID | None = None,
         db: Session = Depends(get_db), user: User = Depends(current_user)) -> AssistantRunPage:
    """실행 기록 목록(최근 것부터). 다음 쪽은 ?before=next_before. 동의 없이도 볼 수 있다(열람은 외부 전송이 아니다)."""
    return run_log.list_runs(db, user.id, limit=limit, before=before, session_id=session_id)


@router.get("/runs/{run_id}", response_model=AssistantRunDetailOut)
def run_detail(run_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)) -> AssistantRunDetailOut:
    """실행 기록 상세 — 입력·도구 호출·근거·검증(통과/탈락)·출력·비용. 저장된 응답을 그대로(LLM 호출 없음). 남의 실행은 404."""
    out = run_log.run_detail(db, user.id, run_id)
    if out is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return out


@router.get("/sessions", response_model=list[AssistantSessionOut])
def sessions(limit: int = Query(20, ge=1, le=run_log.PAGE_MAX), scope: str | None = Query(None, pattern="^(library|lobby|notebook)$"),
             collection: UUID | None = Query(None), db: Session = Depends(get_db),
             user: User = Depends(current_user)) -> list[AssistantSessionOut]:
    return run_log.list_sessions(db, user.id, limit=limit, scope=scope, collection_id=collection)

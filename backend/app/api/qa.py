"""질의응답. 인용 검증을 우회하는 경로를 추가하지 않는다. 질문은 외부 LLM으로 가므로 동의가 필요하다."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents import qa as qa_agent
from app.api.deps import consented_user
from app.db import get_db
from app.models import User
from app.schemas import QARequest, QAResponse

router = APIRouter()


@router.post("", response_model=QAResponse)
def ask(req: QARequest, db: Session = Depends(get_db), user: User = Depends(consented_user)) -> QAResponse:
    try:
        return qa_agent.answer(req.question, user.id, req.top_k, db=db)
    except qa_agent.ProviderUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "검색 서비스에 일시적으로 연결할 수 없습니다") from None

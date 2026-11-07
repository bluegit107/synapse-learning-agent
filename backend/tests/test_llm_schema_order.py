"""LLM 출력 스키마의 필드 순서 — 필수 필드가 앞에 온다.

약한 모델은 긴 출력의 뒤쪽 필드를 빠뜨린다. 필수 필드를 앞에 두면 잘려도 검증에 걸리는 쪽은 선택 필드다.
새 LLM 출력 스키마를 만들면 LLM_OUTPUTS에 더한다."""
import typing

import pytest
from pydantic import BaseModel

from app.agents.assistant import TaskDraftOut
from app.core.expressions import ExpressionsOut
from app.schemas import (
    AnswerOut,
    AssistantComposeOut,
    AtomicDecomposeOut,
    GeneratedCardDraft,
    LectureNoteOut,
    MergeVerdictOut,
    RelationBatchOut,
    SkeletonEdgesOut,
    SkeletonOut,
)

LLM_OUTPUTS = [AnswerOut, AssistantComposeOut, AtomicDecomposeOut, ExpressionsOut, GeneratedCardDraft,
               MergeVerdictOut, RelationBatchOut, SkeletonEdgesOut, SkeletonOut, TaskDraftOut, LectureNoteOut]


def _models(model: type[BaseModel], seen: set) -> list[type[BaseModel]]:
    """스키마 안에 들어 있는 모든 하위 모델(목록·선택 타입 속까지)."""
    if model in seen:
        return []
    seen.add(model)
    out = [model]
    for f in model.model_fields.values():
        stack = [f.annotation]
        while stack:
            t = stack.pop()
            if isinstance(t, type) and issubclass(t, BaseModel):
                out += _models(t, seen)
            stack += typing.get_args(t)
    return out


@pytest.mark.parametrize("root", LLM_OUTPUTS, ids=lambda m: m.__name__)
def test_required_fields_come_first(root):
    for model in _models(root, set()):
        required = [f.is_required() for f in model.model_fields.values()]
        assert required == sorted(required, reverse=True), (
            f"{model.__name__}: 필수 필드가 선택 필드 뒤에 있다 — {list(model.model_fields)}")

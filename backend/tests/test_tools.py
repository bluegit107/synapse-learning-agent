"""도구 등록부·근거 책(core/tools) — 순수 단위 테스트. DB·네트워크 없음."""
import uuid

from pydantic import BaseModel, Field

from app.core.llm import MockLLMProvider, ToolCall
from app.core.tools import (
    OBSERVATION_MAX_CHARS,
    EvidenceBook,
    ToolRegistry,
    ToolSpec,
    build_compose_prompt,
    numbers_supported,
    observation,
    split_refs,
)


class _Args(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=8)


REG = ToolRegistry([
    ToolSpec("search", "찾기", _Args),
    ToolSpec("propose_task", "할 일 제안", _Args, permission="propose"),
])


def _call(name, args):
    return ToolCall("c1", name, args)


def test_definitions_are_openai_shape_and_hide_unpermitted_tools():
    defs = REG.definitions()
    assert [d["function"]["name"] for d in defs] == ["search"]
    params = defs[0]["function"]["parameters"]
    assert params["required"] == ["query"] and "title" not in params
    assert "title" not in params["properties"]["query"]


def test_check_accepts_valid_call():
    c = REG.check(_call("search", '{"query": "교착 상태", "top_k": 3}'))
    assert c.ok and c.args.top_k == 3


def test_check_rejects_with_reasons_the_model_can_fix():
    assert "알 수 없는 도구" in REG.check(_call("delete_all", "{}")).error
    assert "권한" in REG.check(_call("propose_task", '{"query": "x"}')).error
    assert "JSON이 아니다" in REG.check(_call("search", "{query: x}")).error
    assert "객체" in REG.check(_call("search", '["x"]')).error
    err = REG.check(_call("search", '{"query": "x", "top_k": 99}')).error
    assert "스키마 위반" in err and "top_k" in err


def test_observation_is_truncated():
    assert len(observation("가" * (OBSERVATION_MAX_CHARS + 50))) <= OBSERVATION_MAX_CHARS + 10
    assert observation({"a": "한글"}) == '{"a": "한글"}'


def test_evidence_book_numbers_and_split_refs():
    book = EvidenceBook()
    a1, a2 = uuid.uuid4(), uuid.uuid4()
    assert book.add_atom(a1, "t1", "b1") == "S1"
    assert book.add_atom(a2, "t2", "b2") == "S2"
    assert book.add_atom(a1, "t1", "b1") == "S1"            # 같은 원자문서는 같은 번호
    assert book.add_tool("get_review_status", "{}") == "T1"
    assert book.retrieved() == {a1: "b1", a2: "b2"}
    atoms, tools, unknown = split_refs(["s2", "T1", "S9", "T5", "[S1]"], book)
    assert atoms == [a2] and tools == ["T1"] and unknown == ["S9", "T5", "[S1]"]


def test_compose_prompt_lists_only_book_entries():
    book = EvidenceBook()
    book.add_atom(uuid.uuid4(), "교착 상태", "네 가지 조건이   모두 성립해야 한다")
    book.add_tool("get_review_status", '{"due_today": 4}')
    p = build_compose_prompt("교착 상태 조건은?", book)
    assert "[S1] (자료) 교착 상태 — 네 가지 조건이 모두 성립해야 한다" in p
    assert "[T1] (학습 기록 · get_review_status)" in p
    assert "(근거 없음)" in build_compose_prompt("q", EvidenceBook())


def test_mock_provider_replays_steps_then_ends():
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("a", "search", '{"query": "x"}')], "끝")
    tools = REG.definitions()
    assert llm.tool_step([], tools).tool_calls[0].name == "search"
    s2 = llm.tool_step([], tools)
    assert s2.tool_calls == [] and s2.content == "끝"
    assert llm.tool_step([], tools).tool_calls == []           # 바닥나면 도구 없이 끝


def test_numbers_in_learning_record_claims_must_come_from_observation():
    obs = ['{"today": "2026-10-12", "due_today": 313, "weak_topics": []}']
    assert numbers_supported("오늘(2026년 10월 12일) 복습할 카드는 313장입니다.", obs)
    assert numbers_supported("복습할 카드가 있습니다.", obs)             # 수가 없으면 통과
    assert not numbers_supported("오늘 복습할 카드는 120장입니다.", obs)  # 지어낸 수
    sched = ['{"next_class": {"date": "2026-12-08", "start": "09:00"}}']
    assert numbers_supported("다음 수업은 12월 8일 9:00입니다.", sched)        # ISO의 08·09 = 8·9(12-03)
    assert not numbers_supported("다음 수업은 12월 9일입니다.", ['{"date": "2026-12-08"}'])


def test_date_table_lists_this_week_from_code():
    from datetime import date

    from app.agents.assistant import date_table
    t = date_table(date(2026, 10, 12), "Asia/Seoul")      # 월요일
    assert "오늘: 2026-10-12(월" in t and "2026-10-18(일)" in t
    assert "이번 주 2026-10-12(월)" in date_table(date(2026, 10, 18), "Asia/Seoul")   # 일요일도 같은 주


def test_write_intent_detection():
    from app.core.tools import wants_task
    assert wants_task("다음 주 금요일까지 양자역학 문서 복습하는 할 일 만들어줘")
    assert wants_task("시험 대비 계획 좀 짜줘")
    assert wants_task("복습 일정 잡아줘")
    assert not wants_task("오늘 복습할 카드 몇 장이야?")
    assert not wants_task("앞으로 2주 동안 일정 알려줘")
    assert not wants_task("교착 상태 퀴즈 만들어줘")              # 맨 '만들어줘'는 할 일 요청이 아니다(11-16 검토)
    assert not wants_task("예시 하나 만들어줘")
    assert wants_task("리포트 쓰기 추가해줘")
    assert not wants_task("이게 무슨 뜻이야?\n\n[방금 강의 녹음] 과제는 각자 만들어 오세요")   # 붙인 녹음 조각은 보지 않는다


def test_prompt_cache_marks_anthropic_system_only():
    from app.core.llm import _with_prompt_cache

    msgs = [{"role": "system", "content": "규칙"}, {"role": "user", "content": "q"}]
    out = _with_prompt_cache("anthropic/claude-sonnet-4.5", msgs)
    assert out[0]["content"] == [{"type": "text", "text": "규칙", "cache_control": {"type": "ephemeral"}}]
    assert msgs[0]["content"] == "규칙" and out[1] is msgs[1]          # 받은 목록은 그대로(도구 루프가 계속 덧붙인다)
    assert _with_prompt_cache("google/gemini-2.5-flash", msgs) is msgs

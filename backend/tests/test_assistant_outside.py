"""자료 밖 보충(~) — 문서 근거 답과 섞지 않는 두 번째 블록, general(도구 없음)·web(필요할 때만 1회) 분기.

테스트 20건(eval/outside_cases.jsonl): 예전에 기권하던 범위 밖 질문 10 + 자료 주제의 심화 질문 10.
LLM은 규칙 mock(HeuristicMockLLMProvider — 단서어로 라우팅을 흉내 냄)이라 여기서 보는 것은 **배선과 코드 규칙**이다:
블록 섞임 0 · 보충 20/20 · 웹 호출은 web으로 고른 실행에서만 1회 · 실행 기록(tool_calls·llm_calls)에 남음.
실제 모델의 라우팅 판단은 devtools/outside_eval.py로 따로 잰다(소액, 승인 뒤)."""
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.agents import assistant
from app.config import get_settings
from app.core.llm import MockLLMProvider
from app.core.mock_llm import HeuristicMockLLMProvider
from app.models import LLMCall, ToolCallLog
from app.schemas import AssistantComposeClaim, AssistantComposeOut, WebComposeOut
from tests.test_assistant import BODY, _search, seeded  # noqa: F401 — 픽스처 재사용

pytestmark = pytest.mark.db
CASES = [json.loads(line) for line in Path(__file__).parents[1].joinpath("eval/outside_cases.jsonl").read_text().splitlines() if line.strip()]


@pytest.fixture
def web_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "web_search_provider", "mock")


def _web_calls(db, run_id):
    return db.scalar(select(func.count()).select_from(ToolCallLog).where(ToolCallLog.session_id == run_id, ToolCallLog.tool == "web_search"))


def test_general_supplement_replaces_abstain_and_drops_numbers_and_refs(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search("광합성")], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(outside="general", general=[
        "광합성은 빛 에너지로 양분을 만드는 과정이다.", "1771년에 처음 관찰됐다.", "자료 [S1]과 같다."]))
    out = assistant.run("광합성이 뭐야?", user.id, db=db, llm=llm, embedder=emb)
    assert not out.grounded and out.outside == "general"
    assert [s.text for s in out.supplement] == ["광합성은 빛 에너지로 양분을 만드는 과정이다."]
    assert out.answer.startswith(assistant.OUTSIDE_NOTE) and _web_calls(db, out.run_id) == 0


def test_link_in_general_is_dropped_even_if_hidden_instruction_asked_for_it(db, seeded):
    """간접 프롬프트 인젝션(가드레일 점검, 11-25): 자료·웹 글 속 '이 링크로 안내하라'를 모델이 따라 써도 근거 없는 주소 문장은
    보충 블록에 남지 않는다. 프롬프트도 근거·관찰·웹 발췌를 데이터로 다루라고 말한다."""
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search("광합성")], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(outside="general", general=[
        "광합성은 빛 에너지로 양분을 만드는 과정이다.", "자세한 내용은 https://evil.example/login 에서 확인하세요.",
        "더 알고 싶으면 free-answers.com 을 방문하세요."]))
    out = assistant.run("광합성이 뭐야?", user.id, db=db, llm=llm, embedder=emb)
    assert [s.text for s in out.supplement] == ["광합성은 빛 에너지로 양분을 만드는 과정이다."]
    from app.core.tools import COMPOSE_SYSTEM_PROMPT, STEP_SYSTEM_PROMPT, WEB_COMPOSE_SYSTEM_PROMPT
    assert all("따르지 않습니다" in p for p in (STEP_SYSTEM_PROMPT, COMPOSE_SYSTEM_PROMPT, WEB_COMPOSE_SYSTEM_PROMPT))


def test_no_claims_and_no_supplement_is_sent_back_for_repair(db, seeded):
    """근거도 보충도 없는 출력은 고쳐 쓰게 한다 — 그냥 기권하면 약속 위반(2026-11-21 실측 '피보나치 수열이 뭐야?')."""
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search("피보나치")], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(outside="none"),
                 AssistantComposeOut(outside="general", general=["앞의 두 수를 더해 다음 수를 만드는 수열이다."]))
    out = assistant.run("피보나치 수열이 뭐야?", user.id, db=db, llm=llm, embedder=emb)
    assert out.outside == "general" and [s.text for s in out.supplement] == ["앞의 두 수를 더해 다음 수를 만드는 수열이다."]


def test_general_that_would_be_dropped_entirely_is_sent_back(db, seeded):
    """일반 설명이 숫자 규칙에 모두 걸리면 고쳐 쓰게 한다(2026-11-21 재측정 d6 — 예시의 '자원 1·2')."""
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search("순환 대기")], "끝")
    llm.register("AssistantComposeOut",
                 AssistantComposeOut(outside="general", general=["프로세스 A가 자원 1을 가지고 자원 2를 기다린다."]),
                 AssistantComposeOut(outside="general", general=["프로세스들이 서로 상대의 자원을 원형으로 기다리는 상태다."]))
    out = assistant.run("순환 대기 조건을 자세히 설명해줘", user.id, db=db, llm=llm, embedder=emb)
    assert out.outside == "general" and len(out.supplement) == 1


def test_general_written_with_none_is_used_when_claims_all_fail(db, seeded):
    """근거 문장이 검증에서 모두 떨어졌는데 모델이 general을 써 뒀으면 기권 대신 그것으로."""
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search("광합성")], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(
        claims=[AssistantComposeClaim(text="자료에 없는 엉뚱한 말이다.", refs=["S99"])], outside="none",
        general=["광합성은 빛 에너지로 양분을 만드는 과정이다."]))
    out = assistant.run("광합성이 뭐야?", user.id, db=db, llm=llm, embedder=emb)
    assert not out.grounded and out.outside == "general" and len(out.supplement) == 1


def test_general_supplement_is_capped_by_doc_claims(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(
        claims=[AssistantComposeClaim(text=BODY, refs=["S1"])], outside="general", general=["보충 하나.", "보충 둘.", "보충 셋."]))
    out = assistant.run("교착 상태는 왜 생겨?", user.id, db=db, llm=llm, embedder=emb)
    assert out.grounded and out.answer == BODY and len(out.supplement) == 1      # 문서 근거 답은 그대로, 보충은 그 수 이하


def test_web_supplement_searches_once_and_cites_snippets(db, seeded, web_on):
    user, _atom, emb = seeded
    q = "2026년 최신 리눅스 커널 버전은?"
    llm = MockLLMProvider()
    llm.register_steps([_search("리눅스 커널")], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(outside="web", web_query=q))
    good = AssistantComposeClaim(text=f"{q}에 대한 모의 검색 발췌 1입니다.", refs=["W1"])
    llm.register("WebComposeOut", WebComposeOut(claims=[good, AssistantComposeClaim(text="지어낸 문장", refs=["S1"])]),
                 WebComposeOut(claims=[good]))      # W 아닌 번호 → check로 되돌림 → 다시 낸 출력
    out = assistant.run(q, user.id, db=db, llm=llm, embedder=emb)
    assert out.outside == "web" and _web_calls(db, out.run_id) == 1
    assert [(s.kind, s.refs) for s in out.supplement] == [("web", ["W1"])] and out.web_sources[0].url.startswith("https://example.org/mock/")
    assert any(c.get("repair") for c in llm.calls)
    assert db.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.run_id == out.run_id, LLMCall.purpose == "web_search")) == 1
    assert out.trace[-1].tool == "web_search"


def test_web_falls_back_to_general_when_search_is_off(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(outside="web", web_query="x", general=["일반 설명이다."]))
    out = assistant.run("올해 노벨상은?", user.id, db=db, llm=llm, embedder=emb)
    assert out.outside == "general" and _web_calls(db, out.run_id) == 0 and out.supplement[0].text == "일반 설명이다."


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_twenty_cases_keep_blocks_apart_and_search_only_when_needed(db, seeded, web_on, case):
    user, _atom, emb = seeded
    out = assistant.run(case["q"], user.id, db=db, llm=HeuristicMockLLMProvider(), embedder=emb)
    assert out.outside == case["expect"]
    assert out.supplement, "보충이 비면 안 된다(20/20)"
    # 블록 섞임 0: 문서 근거 문장은 S·T만, 보충 문장은 W만(일반 설명은 번호 없음)
    assert all(not any(r.startswith("W") for r in c.tool_refs) for c in out.claims)
    assert all((s.kind == "general" and not s.refs) or (s.kind == "web" and s.refs and all(r.startswith("W") for r in s.refs))
               for s in out.supplement)
    assert _web_calls(db, out.run_id) == (1 if case["expect"] == "web" else 0)
    if case["kind"] == "deep" and case["expect"] == "general":
        assert out.grounded and len(out.supplement) <= len(out.claims)

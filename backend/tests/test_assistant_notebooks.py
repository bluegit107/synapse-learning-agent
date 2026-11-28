"""학습 도우미 — 새 구조(노트북) 도구: 노트북 현황·퀴즈 기록·수업 녹음 찾기, 노트북 안에서는 그 범위로. OpenRouter 웹 검색 파싱."""
import json
import uuid

import httpx
import pytest

from app.agents import assistant, notebook_context
from app.core.llm import MockLLMProvider, ToolCall
from app.core.websearch import OpenRouterWebSearch
from app.models import (
    AtomicDocument,
    Collection,
    Quiz,
    QuizAttempt,
    QuizItem,
    Recording,
    SourceDocument,
    TranscriptSegment,
    User,
)
from app.schemas import AssistantComposeClaim, AssistantComposeOut
from tests.test_assistant import BODY, FakeEmbedder


@pytest.fixture
def nb(db):
    emb = FakeEmbedder()
    user = User(email=f"nb-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    os_nb, dl_nb = Collection(user_id=user.id, name="운영체제", position=0), Collection(user_id=user.id, name="딥러닝", position=1)
    db.add_all([os_nb, dl_nb])
    db.flush()
    src = SourceDocument(user_id=user.id, filename="os-lecture.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="ready", collection_id=os_nb.id, week=3)
    db.add(src)
    db.flush()
    atom = AtomicDocument(user_id=user.id, source_id=src.id, title="교착 상태 조건", body_md=BODY, order_in_source=0,
                          page_start=11, dense=emb.embed([BODY])[0])
    db.add(atom)
    db.flush()
    quiz = Quiz(user_id=user.id, collection_id=os_nb.id, title="운영체제 퀴즈")
    db.add(quiz)
    db.flush()
    item = QuizItem(quiz_id=quiz.id, user_id=user.id, position=0, atomic_id=atom.id, question="교착 상태의 조건이 아닌 것은?",
                    choices=["상호 배제", "점유 대기", "선점", "순환 대기"], answer_index=2, explanation="비선점이 조건이다")
    db.add(item)
    db.flush()
    db.add(QuizAttempt(user_id=user.id, quiz_id=quiz.id, answers=[{"item_id": str(item.id), "choice": -1}], correct=0, total=1))
    rec = Recording(user_id=user.id, collection_id=dl_nb.id, title="녹음 1", status="stopped")
    db.add(rec)
    db.flush()
    db.add_all([TranscriptSegment(recording_id=rec.id, user_id=user.id, seq=1, t_start_ms=0, t_end_ms=30000,
                                  text="오늘은 word2vec을 봅니다", page=2),
                TranscriptSegment(recording_id=rec.id, user_id=user.id, seq=2, t_start_ms=3_960_000, t_end_ms=3_990_000,
                                  text="과제는 다음 주 화요일이나 목요일에 공지하겠습니다", page=None)])
    db.commit()
    return user, os_nb, dl_nb, emb


@pytest.mark.db
def test_notebook_context_reads_measured_state(db, nb):
    user, os_nb, dl_nb, _ = nb
    rows = notebook_context.notebooks(db, user.id)
    assert [r["notebook"] for r in rows] == ["운영체제", "딥러닝"]
    assert rows[0]["documents"] == [{"name": "os-lecture.pdf", "week": 3}] and rows[0]["last_quiz"].startswith("0/1")
    assert rows[1]["recordings"] == 1
    q = notebook_context.quiz_results(db, user.id, os_nb.id)
    assert q["missed"][0]["answer"] == "선점" and q["missed"][0]["dont_know"] == 1 and q["missed"][0]["page"] == 12
    assert notebook_context.quiz_results(db, user.id, dl_nb.id) == {"quizzes": [], "missed": []}
    hits = notebook_context.search_lecture(db, user.id, "과제 공지", dl_nb.id)
    assert hits[0]["at"] == "1:06:00" and "과제" in hits[0]["text"]
    assert notebook_context.search_lecture(db, user.id, "과제", os_nb.id) == []


@pytest.mark.db
def test_tools_follow_notebook_scope_and_situation(db, nb):
    user, os_nb, _dl, emb = nb
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "list_notebooks", "{}"), ToolCall("c2", "get_quiz_results", "{}"),
                        ToolCall("c3", "search_lecture", json.dumps({"query": "과제", "notebook": "딥러닝"}, ensure_ascii=False))],
                       [ToolCall("c4", "search_lecture", json.dumps({"query": "과제", "notebook": "없는과목"}, ensure_ascii=False))], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(claims=[AssistantComposeClaim(text="교착 상태 문항을 틀렸습니다.", refs=["T2"])]))
    out = assistant.run("뭘 다시 봐야 해?", user.id, db=db, llm=llm, embedder=emb, collection_id=os_nb.id)
    by_tool = {t.tool: t for t in out.trace}
    assert by_tool["list_notebooks"].ok and by_tool["list_notebooks"].summary == "노트북 1개"   # 노트북 안 → 그 노트북만
    assert by_tool["get_quiz_results"].ok
    lectures = [t for t in out.trace if t.tool == "search_lecture"]
    assert lectures[0].ok and not lectures[1].ok
    assert "운영체제" in assistant.situation(assistant._Ctx(db, user.id, emb, None, collection_id=os_nb.id))
    assert "딥러닝" in assistant.situation(assistant._Ctx(db, user.id, emb, None))


SAMPLE = {
    "choices": [{"message": {"content": "- [a](https://a.example)", "annotations": [
        {"type": "url_citation", "url_citation": {"url": "https://a.example", "title": "A", "content": "첫 발췌 [...] 둘째 발췌"}},
        {"type": "url_citation", "url_citation": {"url": "https://a.example", "title": "A again", "content": "중복"}},
        {"type": "url_citation", "url_citation": {"url": "https://b.example", "title": "B", "content": ""}},
        {"type": "url_citation", "url_citation": {"url": "https://c.example", "title": "C", "content": "x" * 3000}},
    ]}}],
    "usage": {"cost": 0.0081},
}


def test_openrouter_web_search_parses_citations_and_falls_back(monkeypatch):
    rs = OpenRouterWebSearch.parse(SAMPLE)
    assert [r.url for r in rs] == ["https://a.example", "https://c.example"]       # 중복·빈 발췌는 버린다
    assert rs[0].snippet == "첫 발췌 … 둘째 발췌" and len(rs[1].snippet) <= 1200
    bodies = []

    def fake_post(url, json, timeout, headers):
        bodies.append(json)
        data = {"choices": [{"message": {"content": "no search"}}], "usage": {"cost": 0.0003}} if len(bodies) == 1 else SAMPLE
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    s = OpenRouterWebSearch(api_key="k")
    out = s.search("word2vec negative sampling", max_results=5)
    assert len(out) == 2 and s.last_cost_usd == pytest.approx(0.0084)
    assert bodies[0]["tools"][0]["type"] == "openrouter:web_search" and bodies[1]["plugins"][0]["id"] == "web"


@pytest.mark.db
def test_notebook_question_searches_first_and_only_in_that_notebook(db, nb):
    """노트북 질문은 코드가 먼저 찾는다(판단 모델 걸음 1회 절약), 검색은 그 노트북 자료만 — 다른 노트북의 같은 글은 나오지 않는다(11-16 검토)."""
    user, os_nb, dl_nb, emb = nb
    other = SourceDocument(user_id=user.id, filename="dl-notes.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                           storage_path="/dev/null", status="ready", collection_id=dl_nb.id)
    db.add(other)
    db.flush()
    db.add(AtomicDocument(user_id=user.id, source_id=other.id, title="교착 상태(딥러닝 노트)", body_md=BODY, order_in_source=0,
                          dense=emb.embed([BODY])[0]))
    db.commit()
    llm = MockLLMProvider()
    llm.register_steps("완료")
    llm.register("AssistantComposeOut", AssistantComposeOut(claims=[AssistantComposeClaim(text=BODY, refs=["S1"])]))
    q = "교착 상태 조건은?"
    out = assistant.run(q + "\n\n[방금 강의 녹음] 과제는 다음 주까지 만들어 오세요", user.id, db=db, llm=llm, embedder=emb,
                        collection_id=os_nb.id)
    assert out.trace[0].tool == "search_documents" and out.trace[0].arguments == {"query": q}   # 녹음 조각은 검색어에서 뺀다
    steps = [c for c in llm.calls if "tool_step" in c]
    assert len(steps) == 1 and steps[0]["tool_step"] == 4        # 시스템·질문·미리 찾기 호출·결과를 본 채로 한 걸음
    assert out.grounded and {s.title for s in out.sources} == {"교착 상태 조건"}
    # 할 일 요청은 미리 찾지 않는다(모델이 일정·제안 도구를 고른다)
    llm2 = MockLLMProvider()
    llm2.register_steps("완료")
    llm2.register("AssistantComposeOut", AssistantComposeOut(claims=[]))
    out2 = assistant.run("다음 주 금요일까지 복습 할 일 추가해줘", user.id, db=db, llm=llm2, embedder=emb, collection_id=os_nb.id)
    assert not out2.trace or out2.trace[0].tool != "search_documents"

"""수업 정보(alembic 0026) — 녹음에서 과제·시험·공지·팁을 뽑아 노트북마다 따로, 다시 언급되면 같은 항목을 고친다.
로비 도우미는 원문 대신 이것을 보고, 개념 질문은 노트북으로 넘긴다(작성 단계 없이)."""
import json
import uuid
from datetime import UTC, datetime

import pytest

from app.agents import assistant, course_info
from app.agents.lecture import quote_in
from app.core import course_info as rules
from app.core.llm import MockLLMProvider, ToolCall
from app.core.mock_llm import HeuristicMockLLMProvider
from app.models import Collection, Recording, TranscriptSegment, User
from app.schemas import AssistantComposeClaim, AssistantComposeOut, CourseItemDraft, CourseItemsOut
from tests.test_assistant import FakeEmbedder


def test_windows_and_quote_check():
    segs = [rules.Seg(i, "가" * 5000) for i in range(1, 6)]
    assert [len(w) for w in rules.windows(segs)] == [2, 2, 1]
    w = [rules.Seg(1, "오늘은 word2vec"), rules.Seg(2, "과제는 다음 주 화요일에 공지하겠습니다")]
    ok = CourseItemsOut(items=[CourseItemDraft(kind="assignment", title="과제", detail="d", quote="과제는 다음 주 화요일에", seg=2)])
    assert rules.problem(ok, w, [], quote_in) is None
    made_up = ok.items[0].model_copy(update={"quote": "기말고사는 오픈북입니다"})
    assert "quote" in rules.problem(CourseItemsOut(items=[made_up]), w, [], quote_in)       # 모두 틀리면 다시 쓰게
    mixed = CourseItemsOut(items=[made_up, ok.items[0].model_copy(update={"same_as": "C9"})])
    assert rules.problem(mixed, w, [], quote_in) is None                                     # 하나라도 맞으면 받고
    kept = rules.keep(mixed, w, [], quote_in)
    assert len(kept) == 1 and kept[0].same_as == ""                                           # 틀린 것만 버리고 없는 C번호는 지운다
    assert rules.similar("영화 추천 신경망 과제", "영화 추천 신경망 만들기 과제")
    old = "슬라이드 16 구조로 신경망을 만든다. 데이터셋과 스켈레톤을 준다."
    assert rules.merge_detail(old, "공지는 다음 주 화요일") == f"{old} 공지는 다음 주 화요일"
    assert rules.merge_detail(old, old + " 마감은 11월 20일") == old + " 마감은 11월 20일"
    long = "so I recommend " * 40
    assert len(rules.clip_quote(long)) <= 201 and rules.clip_quote(long).endswith("…") and rules.clip_quote("짧다") == "짧다"


@pytest.fixture
def lecture_nb(db):
    user = User(email=f"ci-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    nb = Collection(user_id=user.id, name="강화학습개론", position=0)
    db.add(nb)
    db.flush()

    def rec(day: int, lines: list[str]) -> Recording:
        r = Recording(user_id=user.id, collection_id=nb.id, title=f"녹음 {day}", status="stopped",
                      started_at=datetime(2026, 10, day, 1, tzinfo=UTC))
        db.add(r)
        db.flush()
        for i, t in enumerate(lines, 1):
            db.add(TranscriptSegment(recording_id=r.id, user_id=user.id, seq=i, t_start_ms=i * 30000, t_end_ms=(i + 1) * 30000, text=t))
        db.commit()
        return r

    return user, nb, rec


@pytest.mark.db
def test_extract_creates_then_updates_same_item(db, lecture_nb):
    user, nb, rec = lecture_nb
    r1 = rec(27, ["오늘은 MDP를 봅니다", "과제는 다음 주 화요일에 공지하겠습니다", "이 부분은 시험에 나옵니다"])
    out = course_info.extract_recording(db, user.id, r1.id, llm=HeuristicMockLLMProvider())
    assert {o.kind for o in out} == {"assignment", "exam"}
    a = next(o for o in out if o.kind == "assignment")
    assert a.said_on.isoformat() == "2026-10-27" and a.t_ms == 60000 and a.updates == 0
    r2 = rec(29, ["지난번 과제 마감은 11월 20일입니다"])
    again = course_info.extract_recording(db, user.id, r2.id, llm=HeuristicMockLLMProvider())
    assert len(again) == 1 and again[0].id == a.id and again[0].updates == 1 and again[0].said_on.isoformat() == "2026-10-29"
    # 언급마다 그 녹음의 위치가 남는다 — 첫 언급(r1)도 다시 찾아갈 수 있다
    assert [(m.recording_id, m.said_on.isoformat()) for m in again[0].mentions] == [(r1.id, "2026-10-27"), (r2.id, "2026-10-29")]
    assert again[0].mentions[0].t_ms == 60000
    assert len(course_info.list_items(db, user.id, nb.id)) == 2
    db.refresh(r2)
    assert r2.course_info_at is not None


@pytest.mark.db
def test_lobby_reads_course_info_and_hands_concepts_to_notebook(db, lecture_nb):
    user, _nb, rec = lecture_nb
    r1 = rec(27, ["과제는 다음 주 화요일에 공지하겠습니다"])
    course_info.extract_recording(db, user.id, r1.id, llm=HeuristicMockLLMProvider())
    emb = FakeEmbedder()
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "get_course_info", json.dumps({"notebook": "강화학습", "last_class": True}, ensure_ascii=False)),
                        ToolCall("c2", "search_documents", '{"query": "MDP"}')], "끝")
    llm.register("AssistantComposeOut", AssistantComposeOut(claims=[AssistantComposeClaim(text="과제는 다음 주 화요일에 공지됩니다.", refs=["T1"])]))
    out = assistant.run("강화학습개론 저번 수업 과제 뭐였지?", user.id, db=db, llm=llm, embedder=emb, lobby=True)
    by = {t.tool: t for t in out.trace}
    assert by["get_course_info"].ok and not by["search_documents"].ok      # 로비는 원문 검색 도구가 없다
    assert out.grounded and out.claims[0].tool_refs == ["T1"] and out.outside == "none"
    # 개념 질문 → 노트북으로 넘기기만(작성 단계 호출 없음)
    llm2 = MockLLMProvider()
    llm2.register_steps([ToolCall("c1", "suggest_notebook", json.dumps({"notebook": "강화학습"}, ensure_ascii=False))], "끝")
    out2 = assistant.run("벨만 방정식 설명해줘", user.id, db=db, llm=llm2, embedder=emb, lobby=True)
    assert out2.notebook_suggestion.name == "강화학습개론" and out2.notebook_suggestion.question == "벨만 방정식 설명해줘"
    assert out2.answer == "" and not any(c.get("schema") == "AssistantComposeOut" for c in llm2.calls)


@pytest.mark.db
def test_sessions_remember_where_they_were_asked(db, lecture_nb):
    """새 화면에서 대화 내역이 안 보였다(2026-11-01) — 세션에 자리(로비·노트북)를 남기고 그 자리 것만 다시 연다."""
    from app.agents import run_log
    user, nb, rec = lecture_nb
    rec(27, ["과제는 다음 주 화요일에 공지하겠습니다"])
    emb = FakeEmbedder()
    for kw in ({"lobby": True}, {"collection_id": nb.id}):
        llm = MockLLMProvider()
        llm.register_steps("끝")
        assistant.run("과제 뭐였지?", user.id, db=db, llm=llm, embedder=emb, **kw)
    lobby = run_log.list_sessions(db, user.id, scope="lobby")
    notebook = run_log.list_sessions(db, user.id, scope="notebook", collection_id=nb.id)
    assert len(lobby) == 1 and len(notebook) == 1 and lobby[0].id != notebook[0].id


@pytest.mark.db
def test_extract_rechecks_service_budget_between_windows(db, lecture_nb, monkeypatch):
    """긴 녹음은 창이 여럿 — 도중에 서비스 하루 상한에 닿으면 남은 창은 부르지 않는다."""
    from decimal import Decimal

    from sqlalchemy import func, select

    from app.agents.usage import UsageLimitError
    from app.config import get_settings
    from app.models import LLMCall

    user, _nb, rec = lecture_nb
    r = rec(27, ["가" * 5000 for _ in range(5)])          # 창 3개(test_windows_and_quote_check)
    spent = float(db.scalar(select(func.coalesce(func.sum(LLMCall.cost_usd), 0)).where(
        LLMCall.created_at >= datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0))) or 0)
    monkeypatch.setattr(get_settings(), "global_daily_usd", spent + 1.0)
    inner, calls = HeuristicMockLLMProvider(), []

    class Pricey:              # 한 번 부를 때마다 하루 상한을 넘기는 비용을 남긴다
        model = "mock"

        def structured(self, *a, **kw):
            calls.append(1)
            db.add(LLMCall(user_id=user.id, agent="x", purpose="x", model="m", ok=True, cost_usd=Decimal(2)))
            return inner.structured(*a, **kw)

    with pytest.raises(UsageLimitError):
        course_info.extract_recording(db, user.id, r.id, llm=Pricey())
    assert len(calls) == 1
    db.refresh(r)
    assert r.course_info_at is None

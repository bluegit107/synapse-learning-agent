"""스튜디오 퀴즈(alembic 0025) — 누르면 만들고, 틀린 것은 다시 써서(생성 0) 비용을 줄인다. 사용량 한도 창 계산."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.agents import quizzes, usage
from app.config import get_settings
from app.core import quiz as rules
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.usage_window import WINDOW, current_window
from app.models import AtomicDocument, LLMCall
from app.schemas import QuizGenItem, QuizGenOut
from tests.test_collections_api import _consent, _doc, _login, client  # noqa: F401 — 픽스처 재사용

BODY = "프로세스는 실행 중인 프로그램이며 자기만의 주소 공간을 가진다. 스레드는 프로세스 안에서 주소 공간을 함께 쓴다. " * 2


def _atom(i: int, body: str = BODY) -> rules.Atom:
    return rules.Atom(uuid.uuid4(), uuid.uuid4(), f"개념 {i}", body)


def test_spread_picks_evenly_prefers_near_and_unused():
    atoms = [_atom(i) for i in range(20)] + [_atom(99, "짧음")]
    picked = rules.spread(atoms, 5)
    assert len(picked) == 5 and len({a.id for a in picked}) == 5 and atoms[20] not in picked
    assert picked[0] is atoms[0] and picked[-1] is not atoms[4]          # 앞에 몰리지 않는다
    near = {atoms[7].id, atoms[8].id}
    assert {a.id for a in rules.spread(atoms, 3, near=near)} >= near
    used = {a.id for a in atoms[:18]}
    assert {a.id for a in rules.spread(atoms, 2, used=used)} == {atoms[18].id, atoms[19].id}


def test_problem_rejects_bad_items():
    ok = QuizGenItem(explanation="e", question="q", choices=["a", "b", "c", "d"], answer_index=2, ref="A1")
    assert rules.problem(QuizGenOut(items=[ok]), 1) is None
    assert rules.problem(QuizGenOut(items=[ok.model_copy(update={"choices": ["a", "a", "c", "d"]})]), 1)
    assert rules.problem(QuizGenOut(items=[ok.model_copy(update={"answer_index": 4})]), 1)
    assert rules.problem(QuizGenOut(items=[ok.model_copy(update={"ref": "A2"})]), 1)
    assert rules.problem(QuizGenOut(items=[]), 1)
    assert "빠진 조각: A2" in rules.problem(QuizGenOut(items=[ok]), 2)                       # 2문항 부탁에 1문항
    assert "하나씩" in rules.problem(QuizGenOut(items=[ok, ok]), 2)
    assert rules.tidy_korean("출력 레이어의 역할은 무엇입습니까?") == "출력 레이어의 역할은 무엇입니까?"


def test_usage_window_opens_at_first_call_and_resets():
    t0 = datetime(2026, 10, 31, 9, tzinfo=UTC)
    ev = [(t0, 0.1), (t0 + timedelta(hours=2), 0.2), (t0 + timedelta(hours=6), 0.05)]
    assert current_window(ev, WINDOW, t0 + timedelta(hours=3)) == (pytest.approx(0.3), t0 + WINDOW)
    assert current_window(ev, WINDOW, t0 + timedelta(hours=7)) == (pytest.approx(0.05), t0 + timedelta(hours=11))
    assert current_window(ev, WINDOW, t0 + timedelta(hours=12)) == (0.0, None)
    assert current_window([], WINDOW, t0) == (0.0, None)


def _setup(client, db):
    h, me = _login(client, db)
    nb = client.post("/collections", json={"name": "운영체제"}, headers=h).json()
    doc = _doc(db, me, "os.pdf")
    doc.collection_id = uuid.UUID(nb["id"])
    for i in range(12):
        db.add(AtomicDocument(user_id=me.id, source_id=doc.id, title=f"개념 {i}", body_md=f"{i}번째 설명. " + BODY,
                              order_in_source=i, page_start=i))
    db.commit()
    return h, me, nb


@pytest.mark.db
def test_quiz_is_made_on_request_and_weak_reuses_wrong_items(db, client):
    h, me, nb = _setup(client, db)
    llm = HeuristicMockLLMProvider()
    q = quizzes.create(db, me.id, uuid.UUID(nb["id"]), 5, "all", llm=llm)
    assert q.n == 5 and q.reused == 0 and all(len(it.choices) == 4 and it.page for it in q.items)
    calls = len(llm.calls)
    # 두 문제 틀림(하나는 모르겠음) → 약한 것 위주: 틀린 두 문제는 그대로 다시 쓰고 나머지만 새로 만든다
    wrong = [(q.items[0].id, (q.items[0].answer_index + 1) % 4), (q.items[1].id, -1)]
    right = [(it.id, it.answer_index) for it in q.items[2:]]
    assert client.post(f"/quizzes/{q.id}/attempts", headers=h,
                       json={"answers": [{"item_id": str(i), "choice": c} for i, c in wrong + right]}).json() == {"correct": 3, "total": 5}
    w = quizzes.create(db, me.id, uuid.UUID(nb["id"]), 4, "weak", llm=llm)
    assert w.reused == 2 and w.n == 4 and {it.question for it in w.items[:2]} == {q.items[0].question, q.items[1].question}
    assert len(llm.calls) == calls + 1
    listed = client.get(f"/quizzes?collection={nb['id']}", headers=h).json()
    assert [x["n"] for x in listed] == [4, 5] and listed[1]["last_correct"] == 3
    # 다 틀린 것만 다시 쓰면 생성 호출이 없다
    assert quizzes.create(db, me.id, uuid.UUID(nb["id"]), 2, "weak", llm=llm).reused == 2 and len(llm.calls) == calls + 1


@pytest.mark.db
def test_quiz_needs_own_notebook_and_respects_usage_limit(db, client, monkeypatch):
    h, me, nb = _setup(client, db)
    other_h, _ = _login(client, db)
    _consent(client, other_h)
    assert client.get(f"/quizzes?collection={nb['id']}", headers=other_h).status_code == 404
    assert client.post("/quizzes", json={"collection_id": nb["id"], "n": 5}, headers=other_h).status_code == 404
    db.add(LLMCall(user_id=me.id, agent="x", purpose="x", model="m", cost_usd=get_settings().usage_window_usd, ok=True))
    db.commit()
    lim = client.get("/usage/limits", headers=h).json()
    assert lim["blocked"] and lim["window_pct"] == 100 and lim["window_resets_at"]
    assert client.post("/quizzes", json={"collection_id": nb["id"], "n": 5}, headers=h).status_code == 403   # 동의 전
    _consent(client, h)
    r = client.post("/quizzes", json={"collection_id": nb["id"], "n": 5}, headers=h)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "usage_limit"
    monkeypatch.setattr(get_settings(), "usage_limits", False)
    assert not usage.limits(db, me.id).blocked


@pytest.mark.db
def test_processing_confirm_respects_usage_limit(db, client):
    """실측(2026-11-01): 문서 처리는 한도를 보지 않아 5시간 창을 넘겼다 — 이미 닿았으면 처리 시작도 429."""
    h, me, _nb = _setup(client, db)
    _consent(client, h)
    doc = _doc(db, me, "late.pdf")
    doc.status = "awaiting_confirmation"
    db.add(LLMCall(user_id=me.id, agent="x", purpose="x", model="m", cost_usd=get_settings().usage_window_usd, ok=True))
    db.commit()
    r = client.post(f"/documents/{doc.id}/confirm", json={}, headers=h)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "usage_limit"
    assert client.get("/usage/limits", headers=h).json()["window_usd"] == get_settings().usage_window_usd

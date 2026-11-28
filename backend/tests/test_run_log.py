"""학습 도우미 실행 기록·질문 세션(B1) — 성공·기권·중단·오류가 모두 남고, 다시 열기는 LLM을 부르지 않는다.

실제 Postgres가 있어야 돈다(없으면 skip). LLM은 MockLLMProvider, 임베딩은 결정적 가짜(test_assistant와 같은 픽스처).
"""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.agents import assistant, run_log
from app.agents.assistant import NO_GROUNDING_MESSAGE
from app.config import get_settings
from app.core.cost import call_cost
from app.core.llm import MockLLMProvider, Usage
from app.main import app
from app.models import AssistantRun, AssistantSession, User
from tests.test_assistant import BODY, FakeEmbedder, _compose, _search, seeded  # noqa: F401 — 픽스처 재사용
from tests.test_assistant_stream import Recorder, _control, _parse_sse


class TokenMock(MockLLMProvider):
    """호출마다 토큰을 쓴 것처럼 — 비용 합 검사용."""

    def tool_step(self, *a, **kw):
        out = super().tool_step(*a, **kw)
        out.usage = Usage(1000, 100)
        return out

    def structured(self, *a, **kw):
        out = super().structured(*a, **kw)
        out.usage = Usage(2000, 300)
        return out


class BrokenComposer(MockLLMProvider):
    def structured(self, *a, **kw):
        raise RuntimeError("connection reset")


def _row(db, run_id) -> AssistantRun:
    db.expire_all()
    return db.get(AssistantRun, run_id)


def test_success_is_recorded_with_evidence_rejections_tokens_and_cost(db, seeded):
    user, atom, emb = seeded
    llm = TokenMock()
    llm.register_steps([_search()], "충분하다")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"]), ("이건 지어낸 문장이다", ["S7"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    r = _row(db, out.run_id)
    assert r is not None and r.user_id == user.id and r.session_id == out.session_id
    assert r.question == "교착 상태 조건은?" and r.answer == BODY and r.grounded and r.stop_reason == "done"
    assert r.llm_calls == 3 and r.prompt_tokens == 2 * 1000 + 2000 and r.completion_tokens == 2 * 100 + 300
    prices = get_settings().llm_prices()
    expected = call_cost((1000, 100), llm.model, prices) * 2 + call_cost((2000, 300), llm.model, prices)
    assert r.cost_usd == pytest.approx(expected) and r.models == [llm.model]
    assert r.evidence == [{"ref": "S1", "kind": "atom", "atom_id": str(atom.id), "title": atom.title,
                           "step": 1, "tool": "search_documents"}]
    assert r.rejected == [{"text": "이건 지어낸 문장이다", "refs": ["S7"], "reason": "unknown_ref", "support": None}]
    assert r.response["claims"][0]["text"] == BODY and "proposals" not in r.response
    sess = db.get(AssistantSession, out.session_id)
    assert sess.user_id == user.id and sess.title == "교착 상태 조건은?"


def test_abstain_cancel_and_error_are_all_recorded(db, seeded):
    user, _atom, emb = seeded
    # 기권 — 근거 없음
    llm = MockLLMProvider()
    llm.register_steps("자료가 없다")
    out = assistant.run("광합성은?", user.id, db=db, llm=llm, embedder=emb)
    r = _row(db, out.run_id)
    assert r.answer == NO_GROUNDING_MESSAGE and not r.grounded and r.stop_reason == "done"
    # 중단 — 근거 전에 멈춤
    control = _control(Recorder())
    control.cancel.set()
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=MockLLMProvider(), embedder=emb, control=control)
    assert _row(db, out.run_id).stop_reason == "cancelled"
    # 오류 — 작성 단계 예외는 다시 던지되 기록은 남는다(answer NULL + error)
    llm = BrokenComposer()
    llm.register_steps([_search()], "끝")
    rid = uuid.uuid4()
    with pytest.raises(RuntimeError):
        assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb, run_id=rid)
    r = _row(db, rid)
    assert r.answer is None and r.stop_reason == "error" and "connection reset" in r.error
    assert r.evidence and r.evidence[0]["ref"] == "S1"            # 오류 전까지 본 근거도 남는다


def test_rejection_reason_from_citation_verdict(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"]), ("양자 얽힘은 순간이동을 가능하게 한다", ["S1"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    rej = _row(db, out.run_id).rejected
    assert len(rej) == 1 and rej[0]["reason"] == "weak_support" and rej[0]["support"] is not None


def test_session_groups_runs_and_foreign_session_is_refused(db, seeded):
    user, _atom, emb = seeded

    def ask(q, session=None):
        llm = MockLLMProvider()
        llm.register_steps([_search()], "끝")
        llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
        return assistant.run(q, user.id, db=db, llm=llm, embedder=emb, session=session)

    first = ask("교착 상태 조건은?")
    second = ask("다시 알려줘", session=first.session_id)
    assert second.session_id == first.session_id
    page = run_log.list_runs(db, user.id, session_id=first.session_id)
    assert [i.question for i in page.items] == ["다시 알려줘", "교착 상태 조건은?"]
    sessions = run_log.list_sessions(db, user.id)
    assert sessions[0].id == first.session_id and sessions[0].runs == 2 and sessions[0].title == "교착 상태 조건은?"
    other = User(email=f"runlog-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(other)
    db.commit()
    with pytest.raises(LookupError):
        assistant.run("남의 세션", other.id, db=db, llm=MockLLMProvider(), embedder=emb, session=first.session_id)
    assert run_log.run_detail(db, other.id, first.run_id) is None   # 남의 실행은 안 보인다
    assert run_log.list_runs(db, other.id).items == []


def test_reopen_returns_stored_response_without_llm_and_refreshes_proposal_status(db, seeded):
    user, atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    calls_before = len(llm.calls)
    d = run_log.run_detail(db, user.id, out.run_id)
    assert len(llm.calls) == calls_before                          # 다시 열기는 LLM을 부르지 않는다
    assert d.response.answer == BODY and d.response.run_id == out.run_id and d.response.session_id == out.session_id
    assert [t.tool for t in d.tool_calls] == ["search_documents"] and d.tool_calls[0].ok
    ev = d.evidence[0]
    assert ev.atom_id == atom.id and ev.cited and ev.source_filename == "os-lecture.md"
    assert d.claims == 1 and d.rejected == 0 and d.tools == 1


def test_pagination_with_before_cursor(db, seeded):
    user, _atom, emb = seeded
    for i in range(3):
        llm = MockLLMProvider()
        llm.register_steps("없음")
        assistant.run(f"질문 {i}", user.id, db=db, llm=llm, embedder=emb)
    p1 = run_log.list_runs(db, user.id, limit=2)
    assert [i.question for i in p1.items] == ["질문 2", "질문 1"] and p1.next_before is not None
    p2 = run_log.list_runs(db, user.id, limit=2, before=p1.next_before)
    assert [i.question for i in p2.items] == ["질문 0"] and p2.next_before is None


def test_estimate_cost_uses_price_table_and_local_is_free():
    usage = [("a/model", 1_000_000, 0), ("a/model", 0, 1_000_000), ("local", 5_000, 5_000)]
    prices = {"a/model": (1.0, 4.0), "local": (0.0, 0.0)}
    assert run_log.estimate_cost(usage, prices) == pytest.approx(5.0)
    assert run_log.models_of(usage) == ["a/model", "local"]


def test_bench_runs_are_not_recorded(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps("없음")
    out = assistant.run("벤치 질문", user.id, db=db, llm=llm, embedder=emb, record=False)
    assert out.session_id is None and _row(db, out.run_id) is None


# --- API ---------------------------------------------------------------------------------------------------------

def test_api_records_stream_runs_and_serves_detail_owner_only(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)

    def login():
        email = f"runlog-{uuid.uuid4().hex[:8]}@example.com"
        tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        user = db.query(User).filter_by(email=email).one()
        ver = client.get("/auth/consents", headers=h).json()[0]["required_version"]
        client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": ver}, headers=h)
        return user, h

    user, h = login()
    _other, h2 = login()
    emb = FakeEmbedder()
    from app.models import AtomicDocument, SourceDocument
    src = SourceDocument(user_id=user.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="ready")
    db.add(src)
    db.flush()
    db.add(AtomicDocument(user_id=user.id, source_id=src.id, title="교착", body_md=BODY, order_in_source=0,
                          dense=emb.embed([BODY])[0]))
    db.commit()

    def mock_llm(*_a, **_k):
        llm = MockLLMProvider()
        llm.register_steps([_search()], "끝")
        llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
        return llm
    monkeypatch.setattr(assistant, "default_llm_provider", mock_llm)
    monkeypatch.setattr(assistant, "default_embedding_provider", lambda: emb)

    events = _parse_sse(client.post("/assistant/stream", json={"question": "교착 상태 조건은?"}, headers=h).text)
    start, done = events[0][1], events[-1][1]
    assert start["session_id"] and done["session_id"] == start["session_id"]
    # 같은 세션으로 이어 묻기(한 번에 받는 경로)
    r = client.post("/assistant", json={"question": "한 번 더", "session_id": done["session_id"]}, headers=h)
    assert r.status_code == 200 and r.json()["session_id"] == done["session_id"]
    # 남의 세션으로는 못 묻는다(스트림도 시작 전에 404)
    assert client.post("/assistant/stream", json={"question": "x", "session_id": done["session_id"]}, headers=h2).status_code == 404
    assert client.post("/assistant", json={"question": "x", "session_id": done["session_id"]}, headers=h2).status_code == 404

    page = client.get("/assistant/runs", headers=h).json()
    assert [i["question"] for i in page["items"]] == ["한 번 더", "교착 상태 조건은?"]
    detail = client.get(f"/assistant/runs/{done['run_id']}", headers=h)
    assert detail.status_code == 200 and detail.json()["response"]["answer"] == BODY
    assert client.get(f"/assistant/runs/{done['run_id']}", headers=h2).status_code == 404
    assert client.get("/assistant/runs", headers=h2).json()["items"] == []
    sessions = client.get("/assistant/sessions", headers=h).json()
    assert sessions[0]["id"] == done["session_id"] and sessions[0]["runs"] == 2

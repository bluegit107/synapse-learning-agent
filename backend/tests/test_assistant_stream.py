"""학습 도우미 진행 이벤트·중단·질문 1건 상한 — agents/assistant.RunControl과 POST /assistant/stream.

실제 Postgres가 있어야 돈다(없으면 skip). LLM은 MockLLMProvider, 임베딩은 결정적 가짜(test_assistant와 같은 픽스처).
"""
import json
import uuid

from fastapi.testclient import TestClient

from app.agents import assistant
from app.agents.assistant import NO_GROUNDING_MESSAGE
from app.config import get_settings
from app.core.llm import MockLLMProvider, ToolCall
from app.main import app
from app.models import AtomicDocument, SourceDocument, User
from tests.test_assistant import BODY, FakeEmbedder, _compose, _search, seeded  # noqa: F401 — 픽스처 재사용


class Recorder:
    """emit을 받아 쌓는다. on=(종류, 함수)면 그 이벤트를 받을 때 함수를 부른다(중단 버튼 흉내)."""

    def __init__(self, on: tuple[str, callable] | None = None):
        self.events: list[tuple[str, dict]] = []
        self.on = on

    def __call__(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))
        if self.on and self.on[0] == kind:
            self.on[1]()

    def kinds(self) -> list[str]:
        return [k for k, _d in self.events]


def _control(rec: Recorder, **kw) -> assistant.RunControl:
    return assistant.RunControl(emit=rec, deadline_s=kw.pop("deadline_s", 60.0), max_llm_calls=kw.pop("max_llm_calls", 8), **kw)


def test_event_order_and_only_verified_claims_are_emitted(db, seeded):
    user, atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "충분하다")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"]), ("이건 지어낸 문장이다", ["S7"])))
    rec = Recorder()
    run_id = uuid.uuid4()
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb, control=_control(rec), run_id=run_id)
    assert rec.kinds() == ["start", "step", "step", "tool_start", "tool_end", "step", "compose", "verify", "claim"]
    assert rec.events[0][1]["run_id"] == str(run_id) and out.run_id == run_id
    assert rec.events[2][1] == {"step": 1, "phase": "decided", "tools": ["search_documents"]}
    claims = [d for k, d in rec.events if k == "claim"]
    assert [c["claim"]["text"] for c in claims] == [BODY]                 # 검증에서 탈락한 문장은 이벤트로도 나가지 않는다
    assert claims[0]["sources"][0]["id"] == str(atom.id)
    assert out.rejected_count == 1 and out.llm_calls == 3                 # 걸음 2 + 작성 1
    assert not rec.events[6][1]["partial"]


def test_cancel_mid_step_skips_remaining_tools_and_gives_partial_answer(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search(cid="c1"), _search("점유 대기", cid="c2")], [_search(cid="c3")], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    control: assistant.RunControl
    rec = Recorder(on=("tool_end", lambda: control.cancel.set()))
    control = _control(rec)
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb, control=control)
    assert out.stop_reason == "cancelled" and out.grounded and out.answer == BODY    # 모은 근거로 부분 답
    assert len(out.trace) == 1                                                     # 같은 걸음의 두 번째 도구는 실행 안 함
    assert [d["partial"] for k, d in rec.events if k == "compose"] == [True]
    assert sum(1 for c in llm.calls if "tool_step" in c) == 1                       # 다음 걸음으로 가지 않았다


def test_cancel_before_any_evidence_abstains_without_compose(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    control = _control(Recorder())
    control.cancel.set()
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb, control=control)
    assert out.stop_reason == "cancelled" and not out.grounded and out.answer == NO_GROUNDING_MESSAGE
    assert llm.calls == [] and out.llm_calls == 0


def test_deadline_stops_collection_but_still_composes(db, seeded):
    user, _atom, emb = seeded
    now = [0.0]

    class SlowMock(MockLLMProvider):
        def tool_step(self, *a, **kw):
            now[0] += 30.0          # 걸음 하나가 30초 걸린다
            return super().tool_step(*a, **kw)

    llm = SlowMock()
    llm.register_steps([_search()], [_search(cid="c2")], [_search(cid="c3")], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    control = _control(Recorder(), deadline_s=60.0, clock=lambda: now[0])
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb, control=control)
    # 수집 상한 = 60 × 0.65 = 39초 → 걸음 2(60초) 뒤 세 번째 걸음 전에 멈춤
    assert out.stop_reason == "deadline" and out.steps == 2 and out.grounded


def test_llm_call_budget_reserves_one_call_for_compose(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps(*([[_search()]] * 10))
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb,
                        control=_control(Recorder(), max_llm_calls=3))
    assert out.stop_reason == "budget" and out.steps == 2 and out.llm_calls == 3 and out.grounded


def test_cancel_run_only_for_owner():
    control = assistant.RunControl()
    rid, owner = uuid.uuid4(), uuid.uuid4()
    assistant.register_run(rid, owner, control)
    try:
        assert not assistant.cancel_run(rid, uuid.uuid4()) and not control.cancel.is_set()
        assert assistant.cancel_run(rid, owner) and control.cancel.is_set()
    finally:
        assistant.unregister_run(rid)
    assert not assistant.cancel_run(rid, owner)


# --- SSE 엔드포인트 ----------------------------------------------------------------------------------------------

def _parse_sse(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln and not ln.startswith(":")]
        if not lines:
            continue
        kind = next(ln[7:] for ln in lines if ln.startswith("event: "))
        data = json.loads(next(ln[6:] for ln in lines if ln.startswith("data: ")))
        out.append((kind, data))
    return out


def test_stream_endpoint_emits_progress_then_done(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    email = f"stream-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    user = db.query(User).filter_by(email=email).one()
    assert client.post("/assistant/stream", json={"question": "q"}, headers=h).status_code == 403   # 동의 전
    ver = client.get("/auth/consents", headers=h).json()[0]["required_version"]
    client.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": ver}, headers=h)

    emb = FakeEmbedder()
    src = SourceDocument(user_id=user.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="ready")
    db.add(src)
    db.flush()
    db.add(AtomicDocument(user_id=user.id, source_id=src.id, title="교착", body_md=BODY, order_in_source=0,
                          dense=emb.embed([BODY])[0]))
    db.commit()
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    monkeypatch.setattr(assistant, "default_llm_provider", lambda *_a, **_k: llm)
    monkeypatch.setattr(assistant, "default_embedding_provider", lambda: emb)

    r = client.post("/assistant/stream", json={"question": "교착 상태 조건은?"}, headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in r.headers["cache-control"] and r.headers["x-accel-buffering"] == "no"
    events = _parse_sse(r.text)
    kinds = [k for k, _d in events]
    assert kinds[0] == "start" and kinds[-1] == "done" and "claim" in kinds and "tool_end" in kinds
    done = events[-1][1]
    assert done["grounded"] and done["answer"] == BODY and done["run_id"] == events[0][1]["run_id"]
    # 끝난 실행은 중단할 수 없다(목록에서 빠짐)
    assert client.post(f"/assistant/runs/{done['run_id']}/cancel", headers=h).status_code == 404


def test_proposal_is_emitted_as_its_own_event(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "propose_task", json.dumps({"title": "교착 상태 복습"}, ensure_ascii=False))], "끝")
    llm.register("AssistantComposeOut", _compose(("할 일을 제안했습니다.", ["T1"])))
    rec = Recorder()
    out = assistant.run("교착 상태 복습 할 일 만들어줘", user.id, db=db, llm=llm, embedder=emb, control=_control(rec))
    props = [d for k, d in rec.events if k == "proposal"]
    assert len(props) == 1 and props[0]["id"] == str(out.proposals[0].id) and props[0]["status"] == "pending"

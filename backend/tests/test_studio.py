"""스튜디오 결과물(-7) — 줄마다 인용 검증을 통과한 것만, 오디오 연결 말만 근거 없이, 빠진 줄 수를 숨기지 않는다.
LLM은 규칙 mock, 임베딩은 해싱 mock(네트워크·과금 0)."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.agents import studio
from app.config import get_settings
from app.core import studio as rules
from app.core.llm import MockLLMProvider
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.providers import build_embedding_provider
from app.main import app
from app.models import AtomicDocument, Collection, SourceDocument, User
from app.schemas import StudioGen, StudioLineGen, StudioSectionGen
from tests.test_collections_api import _consent

BODY = "세마포어는 정수 변수로 임계 구역에 들어갈 수 있는 프로세스 수를 센다. P 연산은 값을 줄이고 V 연산은 늘린다. " * 3
EMB = build_embedding_provider("mock")


@pytest.fixture
def notebook(db):
    user = User(email=f"st-{uuid.uuid4().hex[:8]}@example.com")
    db.add(user)
    db.flush()
    col = Collection(user_id=user.id, name="운영체제", position=0)
    db.add(col)
    db.flush()
    src = SourceDocument(user_id=user.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready", collection_id=col.id)
    db.add(src)
    db.flush()
    for i in range(6):
        db.add(AtomicDocument(user_id=user.id, source_id=src.id, title=f"세마포어 {i}", body_md=BODY, order_in_source=i, page_start=i))
    db.commit()
    return user, col


@pytest.mark.parametrize("kind", ["guide", "briefing", "infographic", "video", "audio"])
def test_every_kind_keeps_only_verified_lines(db, notebook, kind):
    user, col = notebook
    out = studio.create(db, user.id, col.id, kind, llm=HeuristicMockLLMProvider(), embedder=EMB)
    lines = [ln for s in out.sections for ln in s.lines]
    assert out.kind == kind and lines and out.dropped == 0
    grounded = [ln for ln in lines if ln.source_id]
    assert grounded and all(ln.page for ln in grounded)
    if kind == "audio":
        assert {ln.speaker for ln in lines} == {"A", "B"}
        assert [ln.text for ln in lines if not ln.source_id] == ["좋아요, 함께 시작해 볼까요?"]   # 연결 말만 근거 없이
    else:
        assert len(grounded) == len(lines)


def test_unsupported_and_refless_lines_are_dropped_and_counted(db, notebook):
    user, col = notebook
    llm = MockLLMProvider()
    llm.register("StudioGen", StudioGen(title="t", sections=[StudioSectionGen(heading="핵심", lines=[
        StudioLineGen(text="세마포어는 정수 변수로 임계 구역에 들어갈 수 있는 프로세스 수를 센다.", refs=["S1"]),
        StudioLineGen(text="양자 컴퓨터는 큐비트의 중첩으로 계산 속도를 기하급수적으로 높인다.", refs=["S2"]),   # 근거와 무관
        StudioLineGen(text="세마포어는 1965년 다익스트라가 고안했다.", refs=[]),                         # 근거 없음
    ])]))
    out = studio.create(db, user.id, col.id, "briefing", llm=llm, embedder=EMB)
    assert [ln.text for s in out.sections for ln in s.lines] == ["세마포어는 정수 변수로 임계 구역에 들어갈 수 있는 프로세스 수를 센다."]
    assert out.dropped == 2


def test_output_check_rejects_leaks_bad_refs_and_speakers():
    g = StudioGen(title="t", sections=[StudioSectionGen(heading="h", lines=[StudioLineGen(text="원문 [S1]에 따르면", refs=["S1"])])])
    assert "조각" in rules.problem(g, "guide", 3)
    g = StudioGen(title="t", sections=[StudioSectionGen(heading="h", lines=[StudioLineGen(text="x", refs=["S9"])])])
    assert "S1~S3" in rules.problem(g, "guide", 3)
    g = StudioGen(title="t", sections=[StudioSectionGen(heading="h", lines=[StudioLineGen(text="x", refs=["S1"], speaker="C")])])
    assert "speaker" in rules.problem(g, "audio", 3)
    assert rules.is_talk("audio", "다음으로 가 볼까요?", []) and not rules.is_talk("audio", "1965년에 만들었다", [])
    assert not rules.is_talk("guide", "다음으로 가 볼까요?", [])


def test_api_owner_only(db, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    monkeypatch.setattr(s, "llm_provider", "mock")
    monkeypatch.setattr(s, "embedding_provider", "mock")
    client = TestClient(app)
    hs = []
    for _ in range(2):
        tok = client.post("/auth/register", json={"email": f"sa-{uuid.uuid4().hex[:8]}@example.com", "password": "correct horse battery"}).json()["access_token"]
        hs.append({"Authorization": f"Bearer {tok}"})
    _consent(client, hs[0])
    col = client.post("/collections", json={"name": "OS"}, headers=hs[0]).json()
    owner = db.get(Collection, uuid.UUID(col["id"])).user_id
    src = SourceDocument(user_id=owner, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready", collection_id=uuid.UUID(col["id"]))
    db.add(src)
    db.flush()
    for i in range(4):
        db.add(AtomicDocument(user_id=owner, source_id=src.id, title=f"세마포어 {i}", body_md=BODY, order_in_source=i, page_start=i))
    db.commit()
    r = client.post("/studio", json={"collection_id": col["id"], "kind": "guide"}, headers=hs[0])
    assert r.status_code == 201, r.text
    doc = r.json()
    assert client.get(f"/studio?collection={col['id']}", headers=hs[0]).json()[0]["id"] == doc["id"]
    assert client.get(f"/studio/{doc['id']}", headers=hs[1]).status_code == 404
    assert client.delete(f"/studio/{doc['id']}", headers=hs[0]).status_code == 204

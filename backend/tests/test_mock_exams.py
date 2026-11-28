"""모의고사(P0-3) — 족보·출제 경향 메모는 선택, 스타일대로 유형 배분, 문항 근거 = 원자문서, 채점(객관식·단답 자동, 서술 스스로).
LLM은 규칙 mock(HeuristicMockLLMProvider)이라 여기서 보는 것은 배선과 코드 규칙이다."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.agents import mock_exams
from app.config import get_settings
from app.core import mock_exam as rules
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.quiz import Atom
from app.main import app
from app.models import AtomicDocument, Collection, Entity, LLMCall, Mention, SourceDocument, User
from app.schemas import ExamStyleGen, MockAnswerIn
from tests.test_collections_api import _consent

BODY = "세마포어는 정수 변수로 임계 구역에 들어갈 수 있는 프로세스 수를 센다. P 연산은 값을 줄이고 V 연산은 늘린다. " * 3


def test_mix_counts_and_kinds_follow_style():
    s = ExamStyleGen(mcq=50, short=25, essay=25)
    assert sum(rules.mix_counts(s, 10).values()) == 10 and rules.mix_counts(s, 10)["mcq"] == 5
    assert rules.mix_counts(ExamStyleGen(mcq=0, short=0, essay=0), 10) == {"mcq": 6, "short": 3, "essay": 1}   # 기본 스타일
    atoms = [Atom(uuid.uuid4(), uuid.uuid4(), f"t{i}", "가" * (100 + i * 50)) for i in range(4)]
    kinds = rules.assign_kinds(atoms, {"mcq": 2, "short": 1, "essay": 1})
    assert kinds == ["mcq", "mcq", "short", "essay"]       # 서술형은 가장 긴 조각, 순서는 원문 순서


def test_short_answer_matching_ignores_spacing_and_case():
    assert rules.short_correct(" Semaphore ", "세마포어", ["semaphore"])
    assert rules.short_correct("임계 구역", "임계구역", [])
    assert not rules.short_correct("뮤텍스", "세마포어", ["semaphore"])
    assert not rules.short_correct("", "세마포어", [])


@pytest.fixture
def notebook(db):
    user = User(email=f"mx-{uuid.uuid4().hex[:8]}@example.com")
    db.add(user)
    db.flush()
    col = Collection(user_id=user.id, name="운영체제", position=0)
    db.add(col)
    db.flush()
    src = SourceDocument(user_id=user.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready", collection_id=col.id)
    db.add(src)
    db.flush()
    ent = Entity(user_id=user.id, name="세마포어", entity_type="concept")
    db.add(ent)
    db.flush()
    for i in range(8):
        a = AtomicDocument(user_id=user.id, source_id=src.id, title=f"세마포어 {i}", body_md=BODY + f" 예시 {i}.",
                           order_in_source=i, function_tag="definition", page_start=i)
        db.add(a)
        db.flush()
        db.add(Mention(atomic_id=a.id, entity_id=ent.id))
    db.commit()
    return user, col, ent


def test_no_hint_no_past_means_default_style_without_a_style_call(db, notebook):
    user, col, ent = notebook
    out = mock_exams.create(db, user.id, col.id, 8, llm=HeuristicMockLLMProvider())
    assert out.style["mcq"] == 60 and not out.from_past and out.hint is None
    assert [it.kind for it in out.items].count("essay") == 1 and len(out.items) == 8
    assert all(it.entity_ids == [ent.id] and it.page for it in out.items)
    purposes = {p for (p,) in db.query(LLMCall.purpose).filter(LLMCall.user_id == user.id)}
    assert purposes == {"mock_exam"}                         # 스타일 분석 호출 없음


def test_hint_drives_style_and_grading(db, notebook):
    user, col, _ = notebook
    llm = HeuristicMockLLMProvider()
    out = mock_exams.create(db, user.id, col.id, 8, hint="교수님은 서술형을 많이 낸다", llm=llm, style_llm=llm)
    assert out.style["essay"] == 40 and out.hint and out.style["tips"]
    assert sum(it.kind == "essay" for it in out.items) == 3
    mcq = next(it for it in out.items if it.kind == "mcq")
    short = next(it for it in out.items if it.kind == "short")
    essay = next(it for it in out.items if it.kind == "essay")
    r = mock_exams.attempt(db, user.id, out.id, [
        MockAnswerIn(item_id=mcq.id, choice=mcq.answer_index),
        MockAnswerIn(item_id=short.id, text=f" {short.answer.upper()} "),
        MockAnswerIn(item_id=essay.id, text="요점 하나만 썼다", self_score=0.5),
    ])
    assert r.score == 2.5 and r.total == 3 and [x.auto for x in r.results] == [True, True, False]
    assert mock_exams.list_exams(db, user.id, col.id)[0].last_score == 2.5


def test_api_reads_past_exam_text_and_rejects_scans(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    monkeypatch.setattr(get_settings(), "llm_provider", "mock")   # 기본 LLM = 규칙 mock(유료 호출 금지)
    client = TestClient(app)
    email = f"mxa-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    _consent(client, h)
    me = db.query(User).filter_by(email=email).one()
    col = client.post("/collections", json={"name": "OS"}, headers=h).json()
    src = SourceDocument(user_id=me.id, filename="os.md", file_type="md", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready", collection_id=uuid.UUID(col["id"]))
    db.add(src)
    db.flush()
    for i in range(6):
        db.add(AtomicDocument(user_id=me.id, source_id=src.id, title=f"세마포어 {i}", body_md=BODY, order_in_source=i, page_start=i))
    db.commit()

    past = ("1. 세마포어와 뮤텍스의 차이를 서술하시오. (10점)\n2. 교착 상태의 네 조건을 쓰시오.\n" * 5).encode()
    r = client.post("/mock-exams", data={"collection_id": col["id"], "n": "6"}, files={"file": ("past.txt", past, "text/plain")}, headers=h)
    assert r.status_code == 201, r.text
    exam = r.json()
    assert exam["from_past"] and len(exam["items"]) == 6
    assert client.post("/mock-exams", data={"collection_id": col["id"]}, files={"file": ("scan.txt", b"   ", "text/plain")},
                       headers=h).status_code == 422
    assert client.get(f"/mock-exams?collection={col['id']}", headers=h).json()[0]["id"] == exam["id"]
    other = client.post("/auth/register", json={"email": f"o-{uuid.uuid4().hex[:6]}@example.com", "password": "correct horse battery"})
    h2 = {"Authorization": f"Bearer {other.json()['access_token']}"}
    assert client.get(f"/mock-exams/{exam['id']}", headers=h2).status_code == 404

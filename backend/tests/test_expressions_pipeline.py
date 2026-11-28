"""자료 유형 라우터 → 언어 습득형 워크플로 DB 통합 테스트. Postgres 없으면 skip. LLM은 MockLLMProvider."""
import uuid

from app.agents import doc_map, ingestion
from app.core.expressions import ExpressionItemOut, ExpressionsOut, ExpressionUnitOut
from app.core.llm import MockLLMProvider
from app.models import AtomicDocument, DocumentSkeleton, Entity, Mention, SourceDocument, User

BODY = "¿Cómo está usted? — Muy bien, gracias. Quiero presentarle a la señora García. Mucho gusto."

def _doc(db, profile: str):
    user = User(email=f"expr-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    src = SourceDocument(user_id=user.id, filename="spanish-unit1.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                         storage_path="/dev/null", status="ready", profile=profile, lang="es")
    db.add(src)
    db.flush()
    atom = AtomicDocument(user_id=user.id, source_id=src.id, title="Saludos", body_md=BODY, order_in_source=0, page_start=0)
    ent = Entity(user_id=user.id, name="saludos", entity_type="concept")
    db.add_all([atom, ent])
    db.flush()
    db.add(Mention(atomic_id=atom.id, entity_id=ent.id))
    db.commit()
    return user, src, atom, ent


def _llm():
    llm = MockLLMProvider()
    llm.register("ExpressionsOut", ExpressionsOut(summary="인사와 소개", units=[ExpressionUnitOut(title="인사", items=[
        ExpressionItemOut(text="¿Cómo está usted?", gloss="안부를 묻는 정중한 표현", evidence=[0]),
        ExpressionItemOut(text="Hasta luego.", gloss="나중에 봐요"),               # 원문에 없음 → L2 탈락
    ])]))
    return llm


def test_language_document_is_routed_to_expression_workflow(db):
    user, src, atom, ent = _doc(db, "language")
    assert ingestion._structure_stage(db, src.id, _llm(), embedder=None)
    sk = db.get(DocumentSkeleton, src.id)
    assert sk.mode == "expressions" and sk.applied_at is not None
    assert [i["text"] for t in sk.topics for i in t["items"]] == ["¿Cómo está usted?"]
    assert ["Hasta luego.", "원문에 없음"] in sk.dropped
    db.refresh(src)
    assert src.progress["workflow"] == "expressions" and src.progress["expressions"] == 1
    # 그래프 노드로 보지 않는다 — 이 문서에만 쓰이던 노드와 연결은 걷어 낸다
    assert db.query(Mention).filter_by(atomic_id=atom.id).count() == 0 and db.get(Entity, ent.id) is None
    m = doc_map.document_map(db, user.id, src.id)
    assert m.mode == "expressions" and m.workflow == "expressions" and m.summary == "인사와 소개"
    item = m.expressions[0].items[0]
    assert item.text == "¿Cómo está usted?" and item.atomic_id == atom.id and item.page == 1


def test_concept_document_keeps_concept_workflow(db, monkeypatch):
    _user, src, _atom, _ent = _doc(db, "concept")
    called = {}
    monkeypatch.setattr(ingestion, "_skeleton_stage", lambda *a, **k: called.setdefault("skeleton", True))
    assert ingestion._structure_stage(db, src.id, _llm(), embedder=None)
    assert called == {"skeleton": True}
    db.refresh(src)
    assert src.progress["workflow"] == "concepts"

"""문서 목록 API — 처리 중 문서에 남은 시간 추정이 붙는다. Postgres 필요(없으면 skip)."""
import uuid

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import SourceDocument, User


def test_indexing_document_gets_fraction_and_eta(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "password_auth", "on")
    client = TestClient(app)
    email = f"eta-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    user = db.query(User).filter_by(email=email).one()
    for status, progress in [
        ("indexing", {"chunks_total": 10, "chunks_done": list(range(5))}),
        ("ready", {"chunks_total": 4, "relation_batches_total": 2, "cards_total": 8}),
    ]:
        db.add(SourceDocument(user_id=user.id, filename=f"{status}.md", file_type="md", content_hash=uuid.uuid4().hex,
                              storage_path="/dev/null", status=status, progress=progress))
    db.commit()
    docs = {d["status"]: d for d in client.get("/documents", headers={"Authorization": f"Bearer {tok}"}).json()}
    p = docs["indexing"]["progress"]
    assert 0 < p["fraction"] < 1 and p["eta_seconds"] > 0
    assert docs["ready"]["progress"]["eta_seconds"] is None   # 끝난 문서에는 붙이지 않는다

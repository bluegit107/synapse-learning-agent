"""계정 직접 삭제(11-28 법·정책 검토) — 이메일 확인, 모든 데이터 CASCADE, 공유 안 된 원본 파일 삭제, 비용 기록은 익명으로 남김."""
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import Collection, LLMCall, SourceDocument, User


def test_delete_account_removes_everything_but_anonymous_cost(db, monkeypatch, tmp_path):
    s = get_settings()
    monkeypatch.setattr(s, "password_auth", "on")
    monkeypatch.setattr(s, "storage_dir", str(tmp_path))
    client = TestClient(app)
    email = f"del-{uuid.uuid4().hex[:8]}@example.com"
    tok = client.post("/auth/register", json={"email": email, "password": "correct horse battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    me = db.query(User).filter_by(email=email).one()
    mine, shared = tmp_path / "mine.pdf", tmp_path / "shared.pdf"
    mine.write_bytes(b"x")
    shared.write_bytes(b"y")
    other = User(email=f"keep-{uuid.uuid4().hex[:6]}@example.com")
    db.add(other)
    db.flush()
    db.add_all([
        Collection(user_id=me.id, name="OS", position=0),
        SourceDocument(user_id=me.id, filename="a.pdf", file_type="pdf", content_hash=uuid.uuid4().hex, storage_path=str(mine), status="ready"),
        SourceDocument(user_id=me.id, filename="b.pdf", file_type="pdf", content_hash=uuid.uuid4().hex, storage_path=str(shared), status="ready"),
        SourceDocument(user_id=other.id, filename="b.pdf", file_type="pdf", content_hash=uuid.uuid4().hex, storage_path=str(shared), status="ready"),
        LLMCall(user_id=me.id, agent="quizzes", purpose="quiz", model="m", ok=True, attempts=1, cost_usd=Decimal("0.01")),
    ])
    db.commit()
    uid = me.id

    assert client.request("DELETE", "/auth/me", json={"confirm_email": "wrong@example.com"}, headers=h).status_code == 422
    assert client.request("DELETE", "/auth/me", json={"confirm_email": f" {email.upper()} "}, headers=h).status_code == 204
    db.expire_all()
    assert db.get(User, uid) is None
    assert db.query(Collection).filter_by(user_id=uid).count() == 0
    assert db.query(SourceDocument).filter_by(user_id=uid).count() == 0
    assert not mine.exists() and shared.exists()                     # 다른 계정이 쓰는 같은 파일은 남긴다
    assert db.query(LLMCall).filter(LLMCall.user_id.is_(None), LLMCall.agent == "quizzes").count() >= 1   # 비용 기록은 익명으로
    assert client.get("/auth/me", headers=h).status_code == 401

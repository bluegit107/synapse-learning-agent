"""강의 중 지금 말하는 슬라이드 찾기(0031, DECISIONS 0053) — 이동 모형·결정 규칙, 그리고 녹음 조각이 말로 찾은 쪽을 받는가."""
import uuid

import pytest

from app.agents import lecture
from app.core import slide_match
from app.core.stt import MockSTT
from app.models import EMBED_DIM, AtomicDocument, Collection, Recording, SourceDocument, User


def _sims(n: int, hot: int, gap: float = 0.08) -> list[float]:
    return [0.70 if j == hot else 0.70 - gap for j in range(n)]


def test_repeated_evidence_settles_on_the_page_and_is_trusted():
    b = None
    for _ in range(3):
        b = slide_match.step(b, _sims(10, 3))
    assert slide_match.decide(b, viewed_page=1) == (4, "speech")


def test_flat_evidence_keeps_the_viewed_page():
    b = slide_match.step(None, [0.6] * 10)
    assert slide_match.decide(b, viewed_page=7) == (7, "view")
    assert slide_match.decide(b, viewed_page=None) == (None, None)   # 모르면 쪽을 붙이지 않는다


def test_one_noisy_chunk_does_not_jump_back_but_steady_forward_does():
    b = None
    for _ in range(3):
        b = slide_match.step(b, _sims(20, 10))
    noisy = slide_match.step(b, _sims(20, 2, gap=0.03))       # 한 조각만 앞 슬라이드와 조금 더 닮았다
    assert max(range(20), key=lambda j: noisy[j]) == 10
    for _ in range(2):
        b = slide_match.step(b, _sims(20, 15))                   # 절을 건너뛰어 앞으로 — 두 조각이면 따라간다
    assert slide_match.decide(b, None) == (16, "speech")


class _PageEmbedder:
    """쪽 i의 원자문서 벡터 = i번째 축. 질문은 늘 target 쪽과 같은 방향."""
    def __init__(self, target: int):
        self.target = target

    def embed(self, texts):
        return [_axis(self.target) for _ in texts]


def _axis(i: int) -> list[float]:
    v = [0.0] * EMBED_DIM
    v[i] = 1.0
    v[EMBED_DIM - 1] = 0.5   # 모든 쪽이 조금씩 닮게(코사인 0이 아니게)
    return v


@pytest.mark.db
def test_chunks_follow_the_spoken_slide_not_the_viewed_one(db):
    user = User(email=f"sm-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    nb = Collection(user_id=user.id, name="추천 시스템", position=0)
    doc = SourceDocument(user_id=user.id, filename="w10.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                         storage_path="/nonexistent", status="ready", page_count=5)
    db.add_all([nb, doc])
    db.flush()
    for p in range(5):
        db.add(AtomicDocument(user_id=user.id, source_id=doc.id, title=f"slide {p + 1}", body_md="…", order_in_source=p,
                              page_start=p, page_end=p, dense=_axis(p)))
    r = Recording(user_id=user.id, collection_id=nb.id, source_id=doc.id, title="녹음 1")
    db.add(r)
    db.commit()

    segs = [lecture.add_chunk(db, user.id, r.id, bytes([i + 1]), "audio/webm", t_start_ms=i * 15000, t_end_ms=(i + 1) * 15000,
                              page=1, stt=MockSTT(), embedder=_PageEmbedder(3)) for i in range(3)]
    assert segs[-1].page == 4 and segs[-1].page_by == "speech" and segs[-1].source_id == doc.id   # 학생은 1쪽, 교수님은 4쪽
    assert db.get(Recording, r.id).slide_state["source_id"] == str(doc.id)

    # 쪽 앵커가 없는 자료(글이 아닌 자료·처리 전)면 보던 쪽 그대로
    bare = SourceDocument(user_id=user.id, filename="notes.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                          storage_path="/nonexistent", status="ready", page_count=3)
    db.add(bare)
    db.commit()
    seg = lecture.add_chunk(db, user.id, r.id, b"zz", "audio/webm", t_start_ms=60000, t_end_ms=75000, page=2,
                            source_id=bare.id, stt=MockSTT(), embedder=_PageEmbedder(0))
    assert (seg.page, seg.page_by, seg.source_id) == (2, "view", bare.id)

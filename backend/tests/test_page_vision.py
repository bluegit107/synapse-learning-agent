"""쪽 비전 전사: 진단이 고른 쪽만 읽고(호출 수 = 표시된 쪽 수), 다시 처리해도 다시 읽지 않으며,
전사한 글이 분해 입력과 원문 쪽 연결로 이어진다."""
import io
import uuid

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.agents import ingestion
from app.agents.ingestion import prepare_document, run_document
from app.config import Settings
from app.core.llm import MockLLMProvider
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.page_render import render_pages
from app.core.vision import PageFigureOut, PageTranscriptOut
from app.models import AtomicDocument, DocumentPage, LLMCall, SourceDocument, User

pytestmark = pytest.mark.db

PAGE0 = "# 페이지 교체\n\n**페이지 교체**는 빈 프레임이 없을 때 희생 페이지를 고른다. **LRU**는 가장 오래 쓰지 않은 페이지를 고른다."
PAGE1 = "# 유효 접근 시간\n\n$$EAT = (1-p) \\times ma + p \\times t_{fault}$$\n\n**페이지 폴트** 비율 $p$가 작아야 한다."


class FakeEmbedder:
    """텍스트 해시 임베딩 — 상수 벡터면 서로 다른 쪽의 원자문서가 '반복 슬라이드'로 합쳐진다."""

    def __init__(self):
        from app.core.providers import build_embedding_provider
        self._hash = build_embedding_provider("mock")

    def embed(self, texts):
        return self._hash.embed(texts)


def _scanned_pdf(pages: int = 2) -> bytes:
    """글자 층이 없는 PDF(스캔본) — 쪽마다 그림 하나뿐이다."""
    imgs = [Image.new("RGB", (300, 400), (255, 255, 255 - 40 * i)) for i in range(pages)]
    buf = io.BytesIO()
    imgs[0].save(buf, format="PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


@pytest.fixture
def vision_on(monkeypatch):
    monkeypatch.setattr(Settings, "vision_route", lambda self: "mock")


def _source(db, tmp_path) -> SourceDocument:
    user = User(email=f"vision-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    path = tmp_path / "scan.pdf"
    path.write_bytes(_scanned_pdf())
    src = SourceDocument(user_id=user.id, filename="scan.pdf", file_type="pdf", content_hash=uuid.uuid4().hex,
                         storage_path=str(path), status="pending")
    db.add(src)
    db.commit()
    return src


def _vision_llm() -> MockLLMProvider:
    m = MockLLMProvider(model="mock/vision")
    m.register("PageTranscriptOut", PageTranscriptOut(text_md=PAGE0),
               PageTranscriptOut(text_md=PAGE1, figures=[PageFigureOut(description="폴트 처리 순서도", caption="그림 9.6")]))
    return m


def test_render_pages_gives_png_per_requested_page():
    out = render_pages(_scanned_pdf(3), [0, 2, 9], long_side=200)
    assert sorted(out) == [0, 2] and all(png.startswith(b"\x89PNG") for png in out.values())


def test_scanned_pdf_is_not_failed_when_vision_can_read_it(db, tmp_path, vision_on):
    src = _source(db, tmp_path)
    prepare_document(src.id, db=db, force_continue=True)
    db.refresh(src)
    assert src.status == "indexing"
    assert src.progress["pages"]["vision"] == [0, 1] and src.progress["pages"]["route"] == "mock"
    assert src.estimate["vision_pages"] == 2 and "vision" in src.estimate["breakdown"]


def test_scanned_pdf_fails_with_reason_when_vision_is_off(db, tmp_path, monkeypatch):
    monkeypatch.setattr(Settings, "vision_route", lambda self: None)   # 온프레미스에 vision 주소가 없을 때
    src = _source(db, tmp_path)
    prepare_document(src.id, db=db, force_continue=True)
    db.refresh(src)
    assert src.status == "failed" and "쪽 비전" in src.error


def test_vision_pages_feed_decomposition_and_are_read_once(db, tmp_path, vision_on):
    src = _source(db, tmp_path)
    prepare_document(src.id, db=db, force_continue=True)
    vision = _vision_llm()
    summary = run_document(src.id, db=db, llm=HeuristicMockLLMProvider(), embedder=FakeEmbedder(), vision_llm=vision)
    assert not summary.failed

    rows = list(db.scalars(select(DocumentPage).where(DocumentPage.source_id == src.id).order_by(DocumentPage.page)))
    assert [(r.page, r.reason) for r in rows] == [(0, "scanned"), (1, "scanned")]
    assert rows[1].figures == [{"description": "폴트 처리 순서도", "caption": "그림 9.6"}]
    calls = db.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.source_id == src.id, LLMCall.purpose == "vision_page"))
    assert calls == 2 == len(src.progress["pages"]["vision"])     # 호출 수 = 표시된 쪽 수
    assert all(c["images"] == 1 for c in vision.calls)

    atoms = list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == src.id)))
    text = " ".join(a.body_md for a in atoms)
    assert "LRU" in text and "t_{fault}" in text                 # 전사한 글(수식 포함)이 분해 입력이 됐다
    covered = {p for a in atoms if a.page_start is not None for p in range(a.page_start, (a.page_end or a.page_start) + 1)}
    assert covered >= {0, 1}                                     # 원문 쪽 연결(두 쪽에 걸친 원자문서는 시작~끝)

    # 다시 처리해도 이미 읽은 쪽은 부르지 않는다
    assert ingestion._vision_stage(db, src.id, src.user_id, vision, ingestion._CallSink()) == 0
    assert len(vision.calls) == 2


def test_vision_route_never_sends_pages_out_silently():
    """온프레미스(판단·대량 로컬)인데 vision 주소가 없으면 외부로 보내지 않고 끈다. 클라우드로 갈 때만 외부 전송으로 센다."""
    base = {"_env_file": None, "mock_mode": False, "vision_transcribe": True}
    onprem = {"llm_provider": "openrouter", "openrouter_api_key": "k", "llm_base_url_bulk": "http://x/v1", "llm_base_url_judge": "http://x/v1"}
    assert Settings(**base, **onprem).vision_route() is None
    assert Settings(**base, **onprem, llm_base_url_vision="http://x/v1").vision_route() == "local"
    assert Settings(**base, llm_provider="openrouter", openrouter_api_key="k").vision_route() == "cloud"
    assert Settings(**base, llm_provider="openrouter", openrouter_api_key="").vision_route() is None
    assert Settings(**{**base, "mock_mode": True}).vision_route() == "mock"
    assert Settings(**{**base, "vision_transcribe": False}, llm_provider="openrouter", openrouter_api_key="k").vision_route() is None

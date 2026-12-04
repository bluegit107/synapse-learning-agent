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
    if kind == "guide":   # Word 내보내기 — 제목·칸이 문서에 들어간다
        from io import BytesIO

        from docx import Document
        title, data = studio.to_docx(db, user.id, out.id)
        text = "\n".join(p.text for p in Document(BytesIO(data)).paragraphs)
        assert title == out.title and out.sections[0].heading in text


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


def test_deep_chunks_keep_order_and_cap_calls():
    """깊은 문서(11-30) — 노트북 순서대로 글자 수로 묶고, 묶음이 상한을 넘으면 묶음을 키운다."""
    from app.core.quiz import Atom
    atoms = [Atom(uuid.uuid4(), uuid.uuid4(), f"t{i}", "가" * 1200) for i in range(100)]
    chunks = rules.chunk_atoms(atoms)
    assert [a for c in chunks for a in c] == atoms and len(chunks) <= rules.MAX_CHUNKS
    assert len(rules.chunk_atoms(atoms[:5])) == 1


def test_deep_merge_dedupes_terms_and_caps_questions():
    part1 = [{"heading": "퍼셉트론", "lines": [{"text": "a"}]}, {"heading": rules.GLOSSARY, "lines": [{"label": "편향", "text": "x"}]},
             {"heading": rules.QUESTIONS, "lines": [{"label": f"q{i}", "text": "y"} for i in range(8)]}]
    part2 = [{"heading": "ReLU", "lines": [{"text": "b"}]}, {"heading": rules.GLOSSARY, "lines": [{"label": "편향 ", "text": "z"}]},
             {"heading": rules.QUESTIONS, "lines": [{"label": f"r{i}", "text": "y"} for i in range(8)]}]
    out = rules.merge_deep("guide", [part1, part2])
    assert [s["heading"] for s in out] == ["퍼셉트론", "ReLU", rules.GLOSSARY, rules.QUESTIONS]
    assert len(out[2]["lines"]) == 1 and len(out[3]["lines"]) == rules.MAX_QUESTIONS
    assert [s["heading"] for s in rules.merge_deep("briefing", [part1, part2])] == ["퍼셉트론", "ReLU"]


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg 필요")
def test_audio_is_voiced_to_one_mp3_with_line_starts(db, notebook, monkeypatch, tmp_path):
    """오디오 개요(11-30) — 대사 줄마다 합성해 mp3 하나, 줄 시작 초는 늘어나기만, 지우면 파일도 지운다."""
    from app.core.tts import MockTTS
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    user, col = notebook
    out = studio.create(db, user.id, col.id, "audio", llm=HeuristicMockLLMProvider(), embedder=EMB, tts=MockTTS())
    lines = [ln for s in out.sections for ln in s.lines]
    assert out.audio_seconds and out.audio_seconds > 0
    assert len(out.audio_starts) == len(lines) and out.audio_starts == sorted(out.audio_starts)
    path = studio.audio_file(db, user.id, out.id)
    assert path.read_bytes()[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3")
    with pytest.raises(LookupError):
        studio.audio_file(db, uuid.uuid4(), out.id)
    studio.delete(db, user.id, out.id)
    assert not path.exists()


TOOLS = __import__("shutil").which("ffmpeg") and __import__("shutil").which("rsvg-convert")


@pytest.mark.skipif(not TOOLS, reason="ffmpeg·rsvg-convert 필요")
def test_slides_and_video_render_files_owner_only(db, notebook, monkeypatch, tmp_path):
    """슬라이드(11-30) — 표지·본문·정리 SVG, PDF·PPTX(발표자 노트 = 내레이션). 영상 — 같은 덱 + 음성 → mp4. 남의 것은 LookupError."""
    from io import BytesIO

    from pptx import Presentation

    from app.core.tts import MockTTS
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    user, col = notebook
    deck = studio.create(db, user.id, col.id, "slides", llm=HeuristicMockLLMProvider(), embedder=EMB)
    assert deck.slide_count and deck.slide_count >= 3 and deck.slides[0]["layout"] == "title" and deck.slides[-1]["layout"] == "summary"
    assert {"deck.pdf", "deck.pptx"} <= set(deck.assets) and "video.mp4" not in deck.assets
    assert studio.slide_svg(db, user.id, deck.id, 1).read_text().startswith("<svg")
    path, media = studio.asset(db, user.id, deck.id, "deck.pptx")
    assert media.endswith("presentationml.presentation")
    prs = Presentation(BytesIO(path.read_bytes()))
    assert len(prs.slides) == deck.slide_count and prs.slides[0].notes_slide.notes_text_frame.text
    with pytest.raises(LookupError):
        studio.asset(db, uuid.uuid4(), deck.id, "deck.pdf")
    with pytest.raises(LookupError):
        studio.asset(db, user.id, deck.id, "../secret")

    video = studio.create(db, user.id, col.id, "video", llm=HeuristicMockLLMProvider(), embedder=EMB, tts=MockTTS())
    assert "video.mp4" in video.assets and video.audio_seconds and len(video.audio_starts) == video.slide_count
    studio.delete(db, user.id, video.id)
    assert not (tmp_path / "studio" / str(video.id)).exists()


def test_deck_rules_and_every_layout_is_valid_svg():
    from xml.etree import ElementTree

    from app.core import slides as deck_rules
    from app.schemas import DeckGen, SlideGen, SlidePointGen
    bad = DeckGen(title="t", slides=[SlideGen(layout="compare", heading="h", points=[SlidePointGen(text="a", refs=["S1"], label="X")])])
    assert "두 가지" in deck_rules.problem(bad, 3)
    bad = DeckGen(title="t", slides=[SlideGen(layout="stat", heading="h", points=[SlidePointGen(text="a", refs=["S1"])])])
    assert "label" in deck_rules.problem(bad, 3)
    bad = DeckGen(title="t", slides=[SlideGen(layout="bullets", heading="h", points=[SlidePointGen(text="a", refs=["S7"])])])
    assert "S1~S3" in deck_rules.problem(bad, 3)
    assert deck_rules.settle({"layout": "compare", "points": [{"text": "a", "label": "X"}]})["layout"] == "bullets"
    assert deck_rules.settle({"layout": "flow", "points": []}) is None
    pts = [{"text": "가중합에 편향을 더한 뒤 활성화 함수를 통과 <b>&", "label": "ReLU"}, {"text": "x", "label": "시그모이드"}]
    for lay in ("title", "bullets", "agenda", "summary", "flow", "compare", "stat"):
        ElementTree.fromstring(deck_rules.render_svg({"layout": lay, "heading": "신경망 & 활성화", "icon": "brain", "points": pts}, 2, 9, "추천"))


@pytest.mark.skipif(not TOOLS, reason="ffmpeg·rsvg-convert 필요")
def test_infographic_is_one_svg_poster_with_png(db, notebook, monkeypatch, tmp_path):
    """인포그래픽(11-30, 3단계) — 묶음마다 칸 하나 → 세로 포스터 SVG·PNG. 칸 줄은 원문 쪽 링크를 그대로 갖는다."""
    from xml.etree import ElementTree
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    user, col = notebook
    out = studio.create(db, user.id, col.id, "infographic", llm=HeuristicMockLLMProvider(), embedder=EMB)
    assert set(out.assets) == {"poster.svg", "poster.png"}
    svg, media = studio.asset(db, user.id, out.id, "poster.svg")
    assert media == "image/svg+xml" and ElementTree.fromstring(svg.read_text()).tag.endswith("svg")
    assert studio.asset(db, user.id, out.id, "poster.png")[0].read_bytes()[:4] == b"\x89PNG"
    assert all(ln.page for s in out.sections for ln in s.lines)

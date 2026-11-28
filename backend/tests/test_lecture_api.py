"""노트북 수업 화면 API(alembic 0024) — 녹음 조각 전사(mock STT)·도우미 메모·원문 위 필기·쪽 메모·주차, 남의 것은 404."""
import pytest

from app.agents import lecture
from app.config import get_settings
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.stt import MOCK_LINES, MockSTT
from tests.test_collections_api import _consent, _doc, _login, client  # noqa: F401 — 픽스처 재사용

pytestmark = pytest.mark.db


@pytest.fixture
def mock_stt(monkeypatch):
    monkeypatch.setattr(get_settings(), "stt_provider", "mock")


def _notebook(client, h):
    return client.post("/collections", json={"name": "운영체제"}, headers=h).json()


def test_recording_chunks_are_transcribed_in_order_with_page(db, client, mock_stt):
    h, me = _login(client, db)
    nb0 = _notebook(client, h)
    rec0 = client.post("/recordings", json={"collection_id": nb0["id"]}, headers=h).json()
    assert client.post(f"/recordings/{rec0['id']}/chunks", headers=h, files={"file": ("c.webm", b"x", "audio/webm")},
                       data={"t_start_ms": 0, "t_end_ms": 15000}).status_code == 403   # 외부 전사 전송은 동의 뒤에만
    _consent(client, h)
    nb, doc = _notebook(client, h), _doc(db, me, "os.pdf")
    rec = client.post("/recordings", json={"collection_id": nb["id"], "source_id": str(doc.id)}, headers=h).json()
    assert rec["status"] == "recording" and rec["title"] == "녹음 1"
    for i, audio in enumerate([b"aaa", b"bbbb"]):
        seg = client.post(f"/recordings/{rec['id']}/chunks", headers=h, files={"file": ("c.webm", audio, "audio/webm")},
                          data={"t_start_ms": i * 15000, "t_end_ms": (i + 1) * 15000, "page": 12}).json()
        assert seg["seq"] == i + 1 and seg["page"] == 12 and seg["text"] in MOCK_LINES
    done = client.post(f"/recordings/{rec['id']}/stop", json={"duration_ms": 31000}, headers=h).json()
    assert done["status"] == "stopped" and done["duration_ms"] == 31000 and done["segment_count"] == 2
    full = client.get(f"/recordings/{rec['id']}", headers=h).json()
    assert [s["seq"] for s in full["segments"]] == [1, 2]
    assert len(client.get(f"/recordings?collection={nb['id']}", headers=h).json()) == 1


def test_agent_note_quotes_the_recording(db, client, mock_stt):
    h, me = _login(client, db)
    _consent(client, h)
    nb, doc = _notebook(client, h), _doc(db, me, "os.pdf")
    rec = client.post("/recordings", json={"collection_id": nb["id"]}, headers=h).json()
    client.post(f"/recordings/{rec['id']}/chunks", headers=h, files={"file": ("c.webm", b"x", "audio/webm")},
                data={"t_start_ms": 0, "t_end_ms": 15000})
    note = lecture.suggest_note(db, me.id, rec["id"], doc.id, 3, llm=HeuristicMockLLMProvider())
    assert note.kind == "agent" and note.page == 3 and note.text.startswith("강조:") and note.t_ms == 15000
    assert MockSTT().transcribe(b"x", "audio/webm").split(".")[0] in note.text
    assert note.quote and note.quote in MockSTT().transcribe(b"x", "audio/webm")


def test_ink_and_notes_round_trip_and_are_private(db, client):
    h, me = _login(client, db)
    other_h, _other = _login(client, db)
    doc = _doc(db, me, "os.pdf")
    stroke = {"tool": "pen", "color": "#185FA5", "size": 2, "points": [[0.1, 0.2, 0.5], [0.15, 0.22, 0.6]]}
    assert client.put(f"/ink/{doc.id}/12", json={"strokes": [stroke]}, headers=h).status_code == 204
    assert client.get(f"/ink/{doc.id}/12", headers=h).json()["strokes"] == [stroke]
    assert client.get(f"/ink/{doc.id}/12", headers=other_h).status_code == 404
    n = client.post("/notes", json={"source_id": str(doc.id), "page": 12, "x": 0.5, "y": 0.4, "text": "시험!"}, headers=h).json()
    assert client.patch(f"/notes/{n['id']}", json={"x": 0.6}, headers=h).json()["x"] == 0.6
    assert client.patch(f"/notes/{n['id']}", json={"x": 0.1}, headers=other_h).status_code == 404
    assert [x["text"] for x in client.get(f"/notes?source={doc.id}&page=12", headers=h).json()] == ["시험!"]
    assert client.delete(f"/notes/{n['id']}", headers=h).status_code == 204
    assert client.put(f"/documents/{doc.id}/week", json={"week": 7}, headers=h).status_code == 204
    db.refresh(doc)
    assert doc.week == 7


def test_recordings_need_own_notebook(db, client):
    h, _me = _login(client, db)
    other_h, _o = _login(client, db)
    nb = _notebook(client, h)
    assert client.post("/recordings", json={"collection_id": nb["id"]}, headers=other_h).status_code == 404
    rec = client.post("/recordings", json={"collection_id": nb["id"]}, headers=h).json()
    assert client.get(f"/recordings/{rec['id']}", headers=other_h).status_code == 404


def test_parse_transcript_formats():
    from app.agents.lecture import parse_transcript

    ts = parse_transcript("[00:10] 오늘은 스케줄링을 봅니다 (p.3)\n[00:25] 라운드 로빈은 시험에 나옵니다\n이어지는 말")
    assert [(a, b, p) for a, b, _t, p in ts] == [(10000, 25000, 3), (25000, ts[1][1], 3)]
    assert ts[1][2].endswith("이어지는 말")
    srt = parse_transcript("1\n00:00:01,000 --> 00:00:04,000\n첫 문장\n\n2\n00:00:04,500 --> 00:00:08,000\n둘째 문장")
    assert [(a, b, t) for a, b, t, _p in srt] == [(1000, 4000, "첫 문장"), (4500, 8000, "둘째 문장")]
    clova = parse_transcript("참석자 1 / 00:00\nPut data into any model right\n\n참석자 2 / 00:39\n두 번째 사람 말\n이어지는 줄")
    assert [(a, b, t) for a, b, t, _p in clova] == [(0, 39000, "Put data into any model right"), (39000, clova[1][1], "두 번째 사람 말 이어지는 줄")]
    plain = parse_transcript("[p.1] " + "가나다라마바사아자차. " * 20 + "\n[p.2] 다음 쪽 이야기입니다.")
    assert plain[0][3] == 1 and plain[-1][3] == 2 and all(b > a for a, b, _t, _p in plain)


def test_import_transcript_and_note_upto_seq(db, client):
    h, me = _login(client, db)
    nb, doc = _notebook(client, h), _doc(db, me, "os.pdf")
    rec = client.post("/recordings/import", headers=h, json={"collection_id": nb["id"], "source_id": str(doc.id),
                      "text": "[00:00] 첫째 이야기입니다 (p.2)\n[00:15] 이건 시험에 꼭 나옵니다\n[00:30] 마지막 정리입니다"}).json()
    assert rec["status"] == "stopped" and [s["page"] for s in rec["segments"]] == [2, 2, 2]
    note = lecture.suggest_note(db, me.id, rec["id"], doc.id, 2, llm=HeuristicMockLLMProvider(), upto_seq=2)
    assert "시험" in note.text and note.t_ms == 30000
    assert client.post("/recordings/import", headers=h, json={"collection_id": nb["id"], "text": "   "}).status_code == 422


def test_quote_check_allows_small_rewording_but_not_invention():
    from app.agents.lecture import quote_in

    heard = "스레드 수를 코어 수보다 많이 늘리면 오히려 느려질 수 있어요"
    assert quote_in("스레드 수를 코어 수보다 많이 늘리면 오히려 느려질 수 있다", heard)
    assert not quote_in("세마포어는 정수 변수다", heard)


def test_note_cues_and_checks():
    """ 실측에서 고친 것 — 'example'은 단서가 아니고, 긴 조각은 단서 주변만 짚으며, 긴 메모는 다시 쓰게 한다."""
    from app.agents.lecture import CUES, cue_spans, note_problem
    from app.schemas import LectureNoteOut

    assert not CUES.search("so for example if you look at this")
    assert CUES.search("the task of the assignment will be") and CUES.search("과제는 다음 주에 공지합니다")
    long = "가" * 300 + " 장점은 처음 보는 조합도 맞힌다는 거예요 " + "나" * 300
    span = cue_spans(long)
    assert "장점은" in span and len(span) < 260
    assert cue_spans("단서가 없는 말") == "단서가 없는 말"
    heard = "과제는 다음 주 화요일에 공지합니다"
    assert note_problem(LectureNoteOut(note="과제 공지: 다음 주 화요일", quote="과제는 다음 주 화요일에"), heard) is None
    assert note_problem(LectureNoteOut(note="가" * 120, quote=""), heard)
    assert note_problem(LectureNoteOut(note="x", quote="전혀 없는 말을 지어냄"), heard)
    assert note_problem(LectureNoteOut(note="과제 공지", quote=""), heard)   # 빈 quote는 근거 확인을 건너뛰었다(11-16 검토)


def test_note_sees_slide_and_anchor_must_be_on_slide(db, client, monkeypatch):
    """메모가 지금 쪽 슬라이드 글을 보고(되풀이 금지·자리 잡기), anchor는 슬라이드에 실제로 있는 줄만 넘긴다(11-16 검토)."""
    from app.core.mock_llm import HeuristicMockLLMProvider as Mock
    from app.models import DocumentPage
    from app.schemas import LectureNoteOut

    h, me = _login(client, db)
    nb, doc = _notebook(client, h), _doc(db, me, "rec.pdf")
    db.add(DocumentPage(source_id=doc.id, page=4, user_id=me.id, reason="scanned", model="test",
                        text_md="Negative Sampling\n- sample k negatives per positive pair"))
    db.commit()
    rec = client.post("/recordings/import", headers=h, json={"collection_id": nb["id"], "source_id": str(doc.id),
                      "text": "[00:00] negative sampling is important for the assignment"}).json()
    seen: list[str] = []
    real = Mock.structured

    def spy(self, schema, *, system, user, **kw):
        seen.append(user)
        return real(self, schema, system=system, user=user, **kw)

    monkeypatch.setattr(Mock, "structured", spy)
    note = lecture.suggest_note(db, me.id, rec["id"], doc.id, 5, llm=Mock())   # 화면 5쪽 = 0-기준 4쪽
    assert "## 지금 쪽 슬라이드\nNegative Sampling" in seen[0]
    assert note.anchor == "Negative Sampling"
    monkeypatch.setattr(Mock, "structured", lambda self, schema, **kw: type("R", (), {
        "parsed": LectureNoteOut(note="과제 공지", quote="negative sampling is important", anchor="지어낸 줄"),
        "usage": None, "attempts": 1})())
    assert lecture.suggest_note(db, me.id, rec["id"], doc.id, 5, llm=Mock()).anchor is None
    assert lecture.slide_text(db, doc, 9) == ""   # 비전 쪽도 PDF도 없으면 빈 글 — 메모는 그대로 만든다


def test_week_shows_in_list_and_documents_can_be_reordered(db, client):
    """주차를 바꿔도 목록에 week가 없어 화면이 그대로였다(2026-11-01) — 목록에 week·position, 끌어 정한 순서 저장."""
    h, me = _login(client, db)
    other_h, _ = _login(client, db)
    a, b = _doc(db, me, "a.pdf"), _doc(db, me, "b.pdf")
    assert client.put(f"/documents/{a.id}/week", json={"week": 3}, headers=h).status_code == 204
    assert client.put("/documents/order", json={"source_ids": [str(b.id), str(a.id)]}, headers=h).status_code == 204
    rows = {d["filename"]: d for d in client.get("/documents", headers=h).json()}
    assert rows["a.pdf"]["week"] == 3 and rows["b.pdf"]["position"] == 0 and rows["a.pdf"]["position"] == 1
    assert client.put("/documents/order", json={"source_ids": [str(a.id)]}, headers=other_h).status_code == 404

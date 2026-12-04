"""노트북 수업 화면 — 녹음 조각 전사, 원문 위 필기·쪽 메모, 녹음을 보고 쪽에 메모 붙이기.

모든 조회·쓰기는 user_id로 거른다 — 남의 노트북·자료·녹음 id는 LookupError(→ 404).
전사는 STT 포트(core/stt), 메모는 bulk 역할 LLM 1회(구조화 출력, 녹음에 있는 말만 — quote가 전사에 있어야 한다).
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    default_stt_provider,
    llm_call_row,
    observed_embedding_provider,
)
from app.agents.usage import ensure_budget
from app.config import get_settings
from app.core import slide_match
from app.core.guard import DATA_RULE
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider
from app.core.stt import STTProvider, segment_lang
from app.models import (
    AtomicDocument,
    Collection,
    DocumentPage,
    InkPage,
    PageNote,
    Recording,
    SourceDocument,
    TranscriptSegment,
)
from app.schemas import (
    LectureNoteOut,
    PageNoteOut,
    RecordingOut,
    SegmentOut,
    SegmentTranslateOut,
    TranslateGen,
)

log = logging.getLogger(__name__)

AGENT = "lecture"
PROMPT_TAIL_CHARS = 300        # 다음 조각 전사에 넣는 직전 글(용어 표기 유지)
STT_MAX_CLAIMED_SEC = 600      # 화면이 보낸 조각 길이(t_end-t_start)는 믿되 이 이상은 자른다
STT_MIN_BYTES_PER_SEC = 4000   # 오디오 크기로 본 하한 길이(≈32kbps opus) — 길이를 작게 속여도 크기만큼은 센다


def stt_cost_usd(n_bytes: int, t_start_ms: int, t_end_ms: int) -> float:
    """조각 하나의 전사 비용(분 단가). 길이 = max(화면이 보낸 길이, 크기로 본 하한) — 한도·하루 상한이 이 값을 센다."""
    claimed = min(max(t_end_ms - t_start_ms, 0) / 1000, STT_MAX_CLAIMED_SEC)
    seconds = max(claimed, n_bytes / STT_MIN_BYTES_PER_SEC)
    return seconds / 60 * get_settings().stt_usd_per_min
NOTE_CONTEXT_SEGMENTS = 4      # 메모를 만들 때 보는 최근 조각 수
MAX_INK_BYTES = 2_000_000
SLIDE_CHARS = 1500             # 메모 프롬프트에 넣는 지금 쪽 글자 상한

NOTE_SYSTEM_PROMPT = (
    "너는 수업을 같이 듣는 조교다. 아래 '최근 녹음'(교수님 말)을 보고, 학생이 보는 쪽 여백에 붙일 메모 하나를 쓴다.\n"
    "- '강조한 말'이 주어지면 그 말이 가리키는 내용에 대해 쓴다(그 앞뒤 설명에서 답을 찾는다). 녹음 전체를 요약하지 않는다.\n"
    "- 우선순위: 과제·시험·공지(날짜, 범위, 제출, 권장·금지 사항) > 교수님이 강조한 정의·핵심·장단점 > 그 밖의 덧붙인 설명.\n"
    "- note: 한국어, 80자 이내 한두 마디. '지금 쪽 슬라이드'에 이미 적힌 말을 되풀이하지 않는다 — 교수님이 덧붙인 것만.\n"
    "- quote: 그 근거가 된 녹음 문장을 그대로 짧게(바꾸지 않는다, 녹음 언어 그대로). 비우지 않는다.\n"
    "- anchor: 메모가 가리키는 '지금 쪽 슬라이드'의 줄 하나를 그대로(슬라이드 언어 그대로). 맞는 줄이 없거나 슬라이드가 없으면 빈칸.\n"
    "- 녹음에 없는 내용을 지어내지 않는다."
)
NOTE_MAX_CHARS = 100        # 80자를 부탁하고, 이보다 길면 다시 쓰게 한다(실측: 95자 메모)


def _own_collection(db: Session, user_id: UUID, collection_id: UUID) -> Collection:
    c = db.get(Collection, collection_id)
    if c is None or c.user_id != user_id:
        raise LookupError("collection")
    return c


def _own_source(db: Session, user_id: UUID, source_id: UUID) -> SourceDocument:
    s = db.get(SourceDocument, source_id)
    if s is None or s.user_id != user_id:
        raise LookupError("document")
    return s


def _own_recording(db: Session, user_id: UUID, recording_id: UUID) -> Recording:
    r = db.get(Recording, recording_id)
    if r is None or r.user_id != user_id:
        raise LookupError("recording")
    return r


def _seg_out(s: TranscriptSegment) -> SegmentOut:
    return SegmentOut(id=s.id, seq=s.seq, t_start_ms=s.t_start_ms, t_end_ms=s.t_end_ms, text=s.text, page=s.page,
                      source_id=s.source_id, page_by=s.page_by, lang=segment_lang(s.text))


def _rec_out(db: Session, r: Recording, *, with_segments: bool = False) -> RecordingOut:
    segs = list(db.scalars(select(TranscriptSegment).where(TranscriptSegment.recording_id == r.id).order_by(TranscriptSegment.seq))) \
        if with_segments else []
    n = len(segs) if with_segments else db.scalar(
        select(func.count()).select_from(TranscriptSegment).where(TranscriptSegment.recording_id == r.id)) or 0
    return RecordingOut(id=r.id, collection_id=r.collection_id, source_id=r.source_id, title=r.title, status=r.status,
                        duration_ms=r.duration_ms, started_at=r.started_at, ended_at=r.ended_at, segment_count=n,
                        segments=[_seg_out(s) for s in segs], course_info_at=r.course_info_at)


# --- 녹음 ---------------------------------------------------------------------------------------------

def start(db: Session, user_id: UUID, collection_id: UUID, source_id: UUID | None, title: str) -> RecordingOut:
    _own_collection(db, user_id, collection_id)
    if source_id is not None:
        _own_source(db, user_id, source_id)
    n = db.scalar(select(func.count()).select_from(Recording).where(Recording.user_id == user_id,
                                                                      Recording.collection_id == collection_id)) or 0
    r = Recording(user_id=user_id, collection_id=collection_id, source_id=source_id, title=title.strip() or f"녹음 {n + 1}")
    db.add(r)
    db.commit()
    db.refresh(r)
    return _rec_out(db, r)


def list_recordings(db: Session, user_id: UUID, collection_id: UUID) -> list[RecordingOut]:
    _own_collection(db, user_id, collection_id)
    rows = db.scalars(select(Recording).where(Recording.user_id == user_id, Recording.collection_id == collection_id)
                      .order_by(Recording.started_at.desc()))
    return [_rec_out(db, r) for r in rows]


def get(db: Session, user_id: UUID, recording_id: UUID) -> RecordingOut:
    return _rec_out(db, _own_recording(db, user_id, recording_id), with_segments=True)


def add_chunk(db: Session, user_id: UUID, recording_id: UUID, audio: bytes, mime: str, *, t_start_ms: int, t_end_ms: int,
              page: int | None, source_id: UUID | None = None, stt: STTProvider | None = None,
              embedder: EmbeddingProvider | None = None, follow: bool = False) -> SegmentOut | None:
    """조각 하나를 전사해 이어 붙인다. 글이 없으면(무음·STT 끔) None — 녹음은 계속된다.
    page·source_id = 학생이 그때 보던 쪽·자료(없으면 녹음의 자료). 조각이 가리키는 쪽은 _locate가 말 내용으로 다시 찾는다."""
    r = _own_recording(db, user_id, recording_id)
    stt = stt or default_stt_provider()
    if stt.name != "none":
        ensure_budget(db, user_id)   # 전사도 과금 — 한도면 UsageLimitError(화면은 그 조각만 버리고 녹음은 계속)
    if get_settings().stt_keep_audio:
        _keep_audio(r.id, audio, mime, t_start_ms, t_end_ms, page)
    tail = " ".join(db.scalars(select(TranscriptSegment.text).where(TranscriptSegment.recording_id == r.id)
                               .order_by(TranscriptSegment.seq.desc()).limit(3)))[-PROMPT_TAIL_CHARS:]
    # 한·영 섞인 강의의 용어 표기(12-04): 보던 쪽 슬라이드의 영어 용어를 앞에 붙인다 — 'negative sampling'을 '네거티브 샘플링'·
    # 'nagative sampling'으로 흔들리지 않게. 전사기는 힌트 끝 400자만 보므로 용어는 짧게, 직전 글을 뒤에
    tail = (f"{terms} · {tail}" if (terms := _slide_terms(db, source_id or r.source_id, page)) else tail)
    t0 = time.monotonic()
    error = None
    try:
        text = stt.transcribe(audio, mime, prompt=tail)
    except Exception as exc:  # noqa: BLE001 — 전사 실패는 그 조각만 버린다(녹음은 계속)
        text, error = "", f"{type(exc).__name__}: {exc}"[:500]
    if stt.name != "none":
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="stt", model=getattr(stt, "model", stt.name),
                            latency_ms=int((time.monotonic() - t0) * 1000), ok=error is None, error=error,
                            cost_usd=stt_cost_usd(len(audio), t_start_ms, t_end_ms) if stt.name == "openrouter" and error is None else None))
    r.duration_ms = max(r.duration_ms, t_end_ms)
    if not text:
        db.commit()
        return None
    seq = (db.scalar(select(func.max(TranscriptSegment.seq)).where(TranscriptSegment.recording_id == r.id)) or 0) + 1
    if source_id is not None:
        _own_source(db, user_id, source_id)
    src, pg, by = _locate(db, r, text, source_id, page, embedder, follow=follow)
    seg = TranscriptSegment(recording_id=r.id, user_id=user_id, seq=seq, t_start_ms=t_start_ms, t_end_ms=t_end_ms,
                            text=text, page=pg, source_id=src, page_by=by)
    db.add(seg)
    db.commit()
    return _seg_out(seg)


def _locate(db: Session, r: Recording, text: str, viewed_source: UUID | None, viewed_page: int | None,
            embedder: EmbeddingProvider | None, *, follow: bool = False) -> tuple[UUID | None, int | None, str | None]:
    """이 조각이 가리키는 (자료, 쪽, 근거) — core/slide_match. 직전 조각과 합친 말을 임베딩해 그 자료의 쪽마다 유사도를 받는다.
    자료가 없거나 쪽 앵커·임베딩이 없거나 호출이 실패하면 보던 쪽(정밀도 우선 — 모르면 옮기지 않는다)."""
    src = viewed_source or r.source_id
    fallback = (src, viewed_page, "view") if viewed_page else (src, None, None)
    if src is None or not (follow or get_settings().slide_follow):   # 기본 끔(12-03) — 화면의 '쪽 따라가기'를 켰을 때만
        return fallback
    n_pages = db.scalar(select(SourceDocument.page_count).where(SourceDocument.id == src))
    if not n_pages:
        return fallback
    prev = db.scalar(select(TranscriptSegment.text).where(TranscriptSegment.recording_id == r.id)
                     .order_by(TranscriptSegment.seq.desc()).limit(1)) or ""
    try:
        emb = observed_embedding_provider(db, r.user_id, AGENT, embedder or default_embedding_provider(), source_id=src)
        [q] = emb.embed([f"{prev} {text}".strip()])
    except Exception:
        log.warning("slide match embed failed", exc_info=True)
        return fallback
    sim = 1 - AtomicDocument.dense.cosine_distance(q)
    rows = db.execute(select(AtomicDocument.page_start, func.max(sim))
                      .where(AtomicDocument.source_id == src, AtomicDocument.user_id == r.user_id,
                             AtomicDocument.page_start.is_not(None), AtomicDocument.dense.is_not(None))
                      .group_by(AtomicDocument.page_start)).all()
    if not rows:
        return fallback
    floor = min(float(s) for _, s in rows)   # 글이 없는 쪽(그림만)은 가장 낮은 유사도로 — 0이면 확률이 0이 되어 영영 못 간다
    sims = [floor] * n_pages
    for p0, s in rows:
        if 0 <= p0 < n_pages:
            sims[p0] = float(s)
    state = r.slide_state if r.slide_state and r.slide_state.get("source_id") == str(src) else None
    belief = slide_match.step(state["belief"] if state else None, sims)
    r.slide_state = {"source_id": str(src), "belief": [round(b, 5) for b in belief]}
    page, by = slide_match.decide(belief, viewed_page)
    return src, page, by


def _keep_audio(recording_id: UUID, audio: bytes, mime: str, t_start_ms: int, t_end_ms: int, page: int | None) -> None:
    """개발용 — 조각 오디오와 시각을 남긴다(STT 모델 비교). 파일 이름 = 시작 ms(정렬 순서)."""
    d = Path(get_settings().storage_dir) / "recordings" / str(recording_id)
    d.mkdir(parents=True, exist_ok=True)
    ext = "mp4" if "mp4" in mime else "ogg" if "ogg" in mime else "webm"
    name = f"{t_start_ms:09d}"
    (d / f"{name}.{ext}").write_bytes(audio)
    (d / f"{name}.json").write_text(json.dumps({"t_start_ms": t_start_ms, "t_end_ms": t_end_ms, "page": page, "mime": mime}))


def stop(db: Session, user_id: UUID, recording_id: UUID, duration_ms: int) -> RecordingOut:
    r = _own_recording(db, user_id, recording_id)
    r.status, r.duration_ms = "stopped", max(r.duration_ms, duration_ms)
    r.ended_at = func.now()
    db.commit()
    db.refresh(r)
    return _rec_out(db, r)


# --- 원문 위 필기·쪽 메모 -------------------------------------------------------------------------------

def get_ink(db: Session, user_id: UUID, source_id: UUID, page: int) -> list[dict]:
    _own_source(db, user_id, source_id)
    row = db.get(InkPage, (user_id, source_id, page))
    return list(row.strokes) if row else []


def put_ink(db: Session, user_id: UUID, source_id: UUID, page: int, strokes: list[dict]) -> None:
    _own_source(db, user_id, source_id)
    if len(str(strokes)) > MAX_INK_BYTES:
        raise ValueError("ink too large")
    row = db.get(InkPage, (user_id, source_id, page))
    if not strokes:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(InkPage(user_id=user_id, source_id=source_id, page=page, strokes=strokes))
    else:
        row.strokes = strokes
    db.commit()


def _note_out(n: PageNote) -> PageNoteOut:
    return PageNoteOut(id=n.id, source_id=n.source_id, page=n.page, x=n.x, y=n.y, text=n.text, kind=n.kind,
                       recording_id=n.recording_id, t_ms=n.t_ms)


def list_notes(db: Session, user_id: UUID, source_id: UUID, page: int | None = None) -> list[PageNoteOut]:
    _own_source(db, user_id, source_id)
    q = select(PageNote).where(PageNote.user_id == user_id, PageNote.source_id == source_id)
    if page is not None:
        q = q.where(PageNote.page == page)
    return [_note_out(n) for n in db.scalars(q.order_by(PageNote.page, PageNote.created_at))]


def add_note(db: Session, user_id: UUID, source_id: UUID, page: int, x: float, y: float, text: str, *, kind: str = "user",
             recording_id: UUID | None = None, t_ms: int | None = None) -> PageNoteOut:
    _own_source(db, user_id, source_id)
    n = PageNote(user_id=user_id, source_id=source_id, page=page, x=x, y=y, text=text.strip(), kind=kind,
                 recording_id=recording_id, t_ms=t_ms)
    db.add(n)
    db.commit()
    return _note_out(n)


def update_note(db: Session, user_id: UUID, note_id: UUID, *, x: float | None, y: float | None, text: str | None) -> PageNoteOut:
    n = db.get(PageNote, note_id)
    if n is None or n.user_id != user_id:
        raise LookupError("note")
    n.x, n.y, n.text = (x if x is not None else n.x), (y if y is not None else n.y), (text.strip() if text else n.text)
    db.commit()
    return _note_out(n)


def delete_note(db: Session, user_id: UUID, note_id: UUID) -> None:
    if db.execute(delete(PageNote).where(PageNote.id == note_id, PageNote.user_id == user_id)).rowcount == 0:
        raise LookupError("note")
    db.commit()


def _grams(s: str) -> set[str]:
    t = "".join(ch for ch in s.lower() if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def quote_in(quote: str, heard: str, threshold: float = 0.7) -> bool:
    """메모의 근거 말이 녹음에 있는가 — 글자 그대로가 아니어도 된다(모델이 띄어쓰기·조사를 바꿨다, 실측: 정확 일치만 받다가
    메모가 두 번 다 거절됐다). quote의 2글자 조각 중 threshold 이상이 녹음에 있어야 한다 — 지어낸 말은 여전히 막는다."""
    q = _grams(quote)
    return bool(q) and len(q & _grams(heard)) / len(q) >= threshold


# 강조 단서 — frontend/src/lib/lecture-assist.ts CUES와 같게 유지(앱은 그걸로 언제 부를지, 여기선 어느 말을 짚을지 정한다).
# 영어는 낱말 경계로: 'exam'이 'example'에 걸려 '예를 들어'마다 메모가 떴다(실측)
CUES = re.compile(
    r"시험|중요|꼭\s*(?:기억|알아|나와)|핵심|주의|헷갈|자주\s*틀|외워|기억하세요|과제|숙제|정의(?:는|가|를|자체)|장점|단점|한계|차이(?:점|는)"
    r"|\b(?:exams?|midterm|final exam|important|key point|assignment|homework|definition|advantage|limitation|make sure|remember)\b",
    re.IGNORECASE)
CUE_BEFORE, CUE_AFTER = 40, 160    # 단서 앞뒤로 짚을 글자 수(설명은 단서 뒤에 온다)


def cue_spans(text: str) -> str:
    """조각에서 단서 주변 말만 — 긴 조각을 통째로 주면 모델이 다른 얘기를 요약한다(과제 공지를 놓침)."""
    spans: list[list[int]] = []
    for m in CUES.finditer(text):
        a, b = max(0, m.start() - CUE_BEFORE), min(len(text), m.end() + CUE_AFTER)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    return " … ".join(text[a:b].strip() for a, b in spans) or text


def note_prompt(title: str, page: int | str, heard: str, cue: str | None = None, slide: str = "") -> str:
    cue_part = f"## 강조한 말\n{cue_spans(cue)}\n\n" if cue else ""
    slide_part = f"## 지금 쪽 슬라이드\n{slide.strip()[:SLIDE_CHARS]}\n\n" if slide.strip() else ""
    return f"자료: {title} · 지금 보는 쪽: {page}\n\n{slide_part}{cue_part}## 최근 녹음\n{heard}\n\n메모를 JSON으로 쓰세요."


_TERM = re.compile(r"[A-Za-z][A-Za-z0-9+\-]{2,}(?:\s+[A-Za-z][A-Za-z0-9+\-]{2,})?")
_TERMS_CACHE: dict[tuple[UUID, int], str] = {}
TERMS_MAX_CHARS = 120


def _slide_terms(db: Session, source_id: UUID | None, page: int | None) -> str:
    """보던 쪽 슬라이드의 영어 용어(최대 120자) — 전사 힌트용. 같은 쪽은 한 번만 읽는다(15초마다 PDF를 다시 열지 않게)."""
    if source_id is None or not page:
        return ""
    key = (source_id, page)
    if key not in _TERMS_CACHE:
        src = db.get(SourceDocument, source_id)
        words: list[str] = []
        for m in _TERM.findall(slide_text(db, src, page) if src else ""):
            if m.lower() not in {w.lower() for w in words}:
                words.append(m)
        out = ""
        for w in words:
            if len(out) + len(w) + 2 > TERMS_MAX_CHARS:
                break
            out = f"{out}, {w}" if out else w
        if len(_TERMS_CACHE) > 500:
            _TERMS_CACHE.clear()
        _TERMS_CACHE[key] = out
    return _TERMS_CACHE[key]


def slide_text(db: Session, src: SourceDocument, page: int) -> str:
    """지금 쪽(1-기준) 슬라이드 글 — 메모가 슬라이드를 되풀이하지 않고, 화면이 메모를 그 줄 옆에 붙이게(11-16 검토: 메모가
    슬라이드를 못 봐 한국어 메모가 영어 슬라이드 줄을 찾지 못하고 모두 기본 자리에 쌓였다). 비전 전사 쪽이 있으면 그것, 없으면 PDF 글자.
    읽지 못하면 빈 글(메모는 그대로 만든다)."""
    i = page - 1
    vision = db.scalar(select(DocumentPage.text_md).where(DocumentPage.source_id == src.id, DocumentPage.page == i))
    if vision:
        return vision
    if src.file_type != "pdf" or not src.storage_path:
        return ""
    try:
        from app.agents.source_anchor import page_texts  # 지연 import — 파서는 PDF 메모를 만들 때만 필요
        return next((t for p, t in page_texts(Path(src.storage_path)) if p == i), "")
    except Exception as exc:  # noqa: BLE001 — 파일이 없거나 깨져도 메모는 만든다
        log.info("lecture: 슬라이드 글을 읽지 못함 %s: %s", src.id, exc)
        return ""


def note_problem(o: LectureNoteOut, heard: str) -> str | None:
    """구조화 출력 검사 — 문제가 있으면 모델에게 돌려줄 말."""
    if not o.note.strip():
        return "note를 비우지 마라."
    if len(o.note) > NOTE_MAX_CHARS:
        return "note를 80자 이내로 줄여라."
    if not o.quote.strip():
        return "quote에 근거가 된 녹음 말을 써라."
    if not quote_in(o.quote, heard):
        return "quote는 '최근 녹음'에 있는 말을 거의 그대로 써라."
    return None


def suggest_note(db: Session, user_id: UUID, recording_id: UUID, source_id: UUID, page: int,
                 llm: LLMProvider | None = None, upto_seq: int | None = None, cue_seq: int | None = None) -> PageNoteOut | None:
    """최근 녹음 조각 → 지금 쪽에 붙일 메모 하나(도우미 메모). quote가 녹음에 없으면 다시 쓰게 하고, 그래도 없으면 None.
    cue_seq = 자동 메모가 강조 단서를 들은 조각 — 그 말을 따로 짚어 준다(창 전체를 요약하던 문제)."""
    r = _own_recording(db, user_id, recording_id)
    src = _own_source(db, user_id, source_id)
    q = select(TranscriptSegment).where(TranscriptSegment.recording_id == r.id)
    if upto_seq is not None:
        q = q.where(TranscriptSegment.seq <= upto_seq)
    segs = list(db.scalars(q.order_by(TranscriptSegment.seq.desc()).limit(NOTE_CONTEXT_SEGMENTS)))[::-1]
    if not segs:
        return None
    heard = " ".join(s.text for s in segs)
    cue = next((s.text for s in segs if s.seq == cue_seq), None)
    ensure_budget(db, user_id)   # 자동 메모는 녹음 중 계속 불린다 — 한도면 UsageLimitError
    llm = llm or default_llm_provider("bulk")
    slide = slide_text(db, src, page)
    user = note_prompt(src.filename, page, heard, cue, slide)
    t0 = time.monotonic()
    try:
        res = llm.structured(LectureNoteOut, system=NOTE_SYSTEM_PROMPT, user=user,
                             check=lambda o: note_problem(o, heard))
    except StructuredOutputError as exc:
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="lecture_note", model=getattr(llm, "model", "?"),
                            latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
        db.commit()
        return None
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="lecture_note", model=getattr(llm, "model", "?"),
                        usage=res.usage, latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
    k = db.scalar(select(func.count()).select_from(PageNote).where(PageNote.user_id == user_id, PageNote.source_id == source_id,
                                                                    PageNote.page == page, PageNote.kind == "agent")) or 0
    out = add_note(db, user_id, source_id, page, 0.68, min(0.9, 0.06 + 0.12 * k), res.parsed.note[:200], kind="agent",
                   recording_id=r.id, t_ms=segs[-1].t_end_ms)
    out.quote = res.parsed.quote.strip() or segs[-1].text   # 자리 잡기용 — 녹음에서 그대로 온 말
    anchor = res.parsed.anchor.strip()
    # 슬라이드에 실제로 있는 줄만 넘긴다(지어낸 줄이면 화면이 엉뚱한 데 붙인다) — 없으면 화면은 quote로 찾는다
    out.anchor = anchor if anchor and slide and quote_in(anchor, slide, 0.8) else None
    return out


# --- 전사 가져오기 — 강의 녹음이 없을 때 전사 글을 '녹음'으로 넣어 실시간처럼 재생한다 ---------------------------

_TS = re.compile(r"^\s*\[?(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,]\d+)?\]?\s*")
_SRT = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d+)\s*-->\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d+)")
# 클로바노트 등 회의록 앱 형식: "참석자 1 / 00:39" 한 줄 뒤에 그 사람의 말(말한 사람은 버린다 — 지금은 쓰지 않음)
_SPEAKER_TS = re.compile(r"^.{1,40}?\s*/\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*$")
_PAGE = re.compile(r"[(\[]\s*p\.?\s*(\d{1,4})\s*[)\]]", re.IGNORECASE)
CHARS_PER_SEC = 5.0       # 한국어 강의 말 속도 어림(타임스탬프가 없을 때 시각을 매긴다)
CHUNK_S = 15              # 앱 녹음 조각과 같은 길이


def _ms(h: str | None, m: str, s: str) -> int:
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000


def parse_transcript(text: str) -> list[tuple[int, int, str, int | None]]:
    """전사 글 → [(시작 ms, 끝 ms, 글, 쪽)]. 타임스탬프가 있으면 그 시각, 없으면 말 속도로 CHUNK_S초씩 묶는다."""
    lines = [ln.strip() for ln in text.replace("\r", "").split("\n")]
    page: int | None = None
    timed: list[list] = []
    plain: list[tuple[str, int | None]] = []
    pending_srt: tuple[int, int] | None = None
    for ln in lines:
        if not ln or ln.upper() == "WEBVTT" or ln.isdigit():
            continue
        m = _SRT.search(ln)
        if m:
            frac = lambda x: int(x[:3].ljust(3, "0"))   # 밀리초 자리
            pending_srt = (_ms(m[1], m[2], m[3]) + frac(m[4]), _ms(m[5], m[6], m[7]) + frac(m[8]))
            continue
        pm = _PAGE.search(ln)
        if pm:
            page = int(pm[1])
            ln = _PAGE.sub("", ln).strip()
        if pending_srt:
            timed.append([pending_srt[0], pending_srt[1], ln, page])
            pending_srt = None
            continue
        sp = _SPEAKER_TS.match(ln)
        if sp:
            t0 = _ms(sp[1], sp[2], sp[3])
            if timed and timed[-1][1] is None:
                timed[-1][1] = t0
            timed.append([t0, None, "", page])
            continue
        tm = _TS.match(ln)
        if tm and (tm[1] or ":" in ln[: tm.end()]):
            t0 = _ms(tm[1], tm[2], tm[3])
            if timed and timed[-1][1] is None:
                timed[-1][1] = t0
            timed.append([t0, None, ln[tm.end():].strip(), page])
            continue
        if timed:
            timed[-1][2] = f"{timed[-1][2]} {ln}".strip()
        elif ln:
            plain.append((ln, page))
    if timed:
        for i, t in enumerate(timed):
            if t[1] is None:
                t[1] = timed[i + 1][0] if i + 1 < len(timed) else t[0] + int(len(t[2]) / CHARS_PER_SEC * 1000)
        return [(a, max(b, a + 1000), c, p) for a, b, c, p in timed if c]
    out, t, buf, buf_page = [], 0, "", None
    for sentence, p in ((s.strip(), p) for ln, p in plain for s in re.split(r"(?<=[.!?。다요])\s+", ln)):
        if not sentence:
            continue
        if buf and p != buf_page:
            dur = int(len(buf) / CHARS_PER_SEC * 1000)
            out.append((t, t + dur, buf, buf_page))
            t, buf = t + dur, ""
        buf, buf_page = f"{buf} {sentence}".strip(), p
        if len(buf) >= CHARS_PER_SEC * CHUNK_S:
            dur = int(len(buf) / CHARS_PER_SEC * 1000)
            out.append((t, t + dur, buf, buf_page))
            t, buf = t + dur, ""
    if buf:
        out.append((t, t + int(len(buf) / CHARS_PER_SEC * 1000), buf, buf_page))
    return out


TRANSLATE_SYSTEM = ("대학 강의 녹음 전사 조각을 자연스러운 한국어로 옮긴다. 전사 오류로 보이는 말은 문맥에 맞게 바로잡되 내용을 더하지 않는다. "
                    "전문 용어는 한국어 + 원어 괄호(예: 손실 함수(loss function)). 이미 한국어인 부분은 그대로 둔다.")


_EN_NUM = {w: i for i, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"])}
_EN_NUM |= {w: i for i, w in enumerate(["_", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]) if i}
_EN_NUM |= {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
_EN_WORD = re.compile(r"\b(" + "|".join(_EN_NUM) + r")\b", re.IGNORECASE)


def _translate_problem(ko: str, src: str) -> str | None:
    """번역 검사(12-04) — 비우지 않고, 원문에 없는 수를 만들지 않는다(숫자는 그대로 옮긴다).
    말로 한 수("part two" → "2부")는 원문의 수로 본다(12-05 리허설: 첫 영어 조각이 번역 실패)."""
    from app.core.tools import numbers_supported
    if not ko.strip():
        return "ko를 비우지 마라."
    words = " ".join(str(_EN_NUM[m.lower()]) for m in _EN_WORD.findall(src))
    if not numbers_supported(ko, [src, words]):
        return "원문에 없는 숫자를 쓰지 마라 — 숫자는 원문 그대로 옮긴다."
    return None


def translate_segment(db: Session, user_id: UUID, recording_id: UUID, seq: int, *, llm: LLMProvider | None = None) -> SegmentTranslateOut:
    """영어(섞인) 조각 하나를 한국어로 — 누를 때만, 대량 모델 1회, 저장하지 않는다(12-03). 앞뒤 조각은 문맥으로만 준다."""
    r = _own_recording(db, user_id, recording_id)
    segs = {s.seq: s for s in db.scalars(select(TranscriptSegment).where(
        TranscriptSegment.recording_id == r.id, TranscriptSegment.seq.between(seq - 1, seq + 1)))}
    if seq not in segs:
        raise LookupError("segment")
    ensure_budget(db, user_id)
    llm = llm or default_llm_provider("bulk")
    ctx = " ".join(segs[k].text for k in (seq - 1, seq + 1) if k in segs)[:1200]
    user = f"## 앞뒤 문맥(옮기지 말 것)\n{ctx}\n\n## 옮길 조각\n{segs[seq].text}\n\nJSON으로 쓰세요."
    t0 = time.monotonic()
    try:
        res = llm.structured(TranslateGen, system=TRANSLATE_SYSTEM, user=user, max_tokens=800,
                             check=lambda o: _translate_problem(o.ko, segs[seq].text))
    except StructuredOutputError as exc:
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="transcript_translate", model=getattr(llm, "model", "?"),
                            latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
        db.commit()
        raise RuntimeError("translate failed") from exc
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="transcript_translate", model=getattr(llm, "model", "?"),
                        usage=res.usage, latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
    db.commit()
    return SegmentTranslateOut(seq=seq, text=res.parsed.ko.strip())


def import_transcript(db: Session, user_id: UUID, collection_id: UUID, source_id: UUID | None, title: str, text: str) -> RecordingOut:
    _own_collection(db, user_id, collection_id)
    if source_id is not None:
        _own_source(db, user_id, source_id)
    parts = parse_transcript(text)
    if not parts:
        raise ValueError("empty transcript")
    r = Recording(user_id=user_id, collection_id=collection_id, source_id=source_id, title=title.strip() or "가져온 전사",
                  status="stopped", duration_ms=parts[-1][1], ended_at=func.now())
    db.add(r)
    db.flush()
    for i, (a, b, t, p) in enumerate(parts, start=1):
        db.add(TranscriptSegment(recording_id=r.id, user_id=user_id, seq=i, t_start_ms=a, t_end_ms=b, text=t[:4000], page=p))
    db.commit()
    db.refresh(r)
    return _rec_out(db, r, with_segments=True)


def set_week(db: Session, user_id: UUID, source_id: UUID, week: int | None) -> None:
    _own_source(db, user_id, source_id).week = week
    db.commit()


def set_order(db: Session, user_id: UUID, source_ids: list[UUID]) -> None:
    """노트북 자료 순서(끌어 놓기) — 받은 순서대로 0, 1, 2 … 남의 자료가 섞이면 LookupError."""
    docs = {d.id: d for d in db.scalars(select(SourceDocument).where(SourceDocument.id.in_(source_ids)))}
    if len(docs) != len(set(source_ids)) or any(d.user_id != user_id for d in docs.values()):
        raise LookupError("document")
    for i, sid in enumerate(source_ids):
        docs[sid].position = i
    db.commit()

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
NOTE_SYSTEM_PROMPT = NOTE_SYSTEM_PROMPT + DATA_RULE
TRANSLATE_SYSTEM = TRANSLATE_SYSTEM + DATA_RULE

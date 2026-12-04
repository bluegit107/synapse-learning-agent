"""스튜디오 결과물(alembic 0037, -7) — 학습 가이드·브리핑·인포그래픽·오디오 개요·영상 개요. 화면 배치용 mock을 대체.

노트북 원자문서를 고르게 골라(퀴즈와 같은 spread) bulk 모델 1회 → 줄마다 인용 검증(코사인 0.62) → 통과한 줄만 저장.
커리큘럼(단원·개념 이름)은 구성 참고로만 준다(근거 아님). 오디오는 OpenRouter 음성 합성으로 mp3(11-30, core/tts),
영상의 소리는 아직 화면이 브라우저 음성 합성으로 읽는다.
생성 전에 사용량 한도. 규칙·프롬프트는 core/studio.
"""
from __future__ import annotations

import logging
import shutil
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import doc_map, slides
from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    default_tts_provider,
    llm_call_row,
)
from app.agents.cards import make_similarity_fn
from app.agents.quizzes import _atoms, _own_collection
from app.agents.usage import ensure_budget
from app.config import get_settings
from app.core import citation
from app.core import quiz as quiz_rules
from app.core import studio as rules
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider
from app.core.tts import TTSProvider, assemble, has_ffmpeg
from app.models import AtomicDocument, StudioDoc
from app.schemas import StudioDocOut, StudioGen, StudioLineOut, StudioSectionOut

log = logging.getLogger(__name__)
AGENT = "studio"
TTS_WORKERS = 8    # 대사 줄을 동시에 합성하는 수
DEEP_WORKERS = 6   # 깊은 문서 묶음을 동시에 쓰는 수 — NotebookLM과 같은 1~2분 안에(묶음 24개 ≈ 4바퀴)
TITLES = {"guide": "학습 가이드", "briefing": "브리핑", "infographic": "인포그래픽", "audio": "오디오 개요", "video": "영상 개요",
          "slides": "슬라이드"}


def _outline(db: Session, user_id: UUID, collection_id: UUID) -> list[str]:
    out = []
    for ch in doc_map.notebook_curriculum(db, user_id, collection_id).chapters:
        stem = ch.map.filename.rsplit(".", 1)[0]
        for g in ch.map.groups:
            names = [c.name for c in g.concepts][:8]
            if names:
                out.append(f"{stem} · {g.label or '기초'}: {', '.join(names)}")
    return out


def _verify(kind: str, gen: StudioGen, picked: Sequence[quiz_rules.Atom], embedder: EmbeddingProvider | None) -> tuple[list[dict], int]:
    """인용 검증 — 줄마다 근거 조각과 대조. 통과한 줄만, 오디오의 짧은 연결 말은 근거 없이 둔다(작업 스레드에서도 부른다 — DB 없음)."""
    claims = []
    for s in gen.sections:
        for ln in s.lines:
            if ln.refs:
                claims.append(citation.Claim(ln.text.strip(), tuple(picked[rules.ref_index(r)].id for r in ln.refs)))
    verified = citation.verify(claims, {a.id: a.body for a in picked},
                               similarity_fn=make_similarity_fn(embedder or default_embedding_provider()), lang_fn=detect_language)
    ok = {(c.claim.text, c.claim.source_ids) for c in verified.claims if c.is_publishable}
    sections, dropped = [], 0
    for s in gen.sections:
        lines = []
        for ln in s.lines:
            text = ln.text.strip()
            if ln.refs:
                ids = tuple(picked[rules.ref_index(r)].id for r in ln.refs)
                if (text, ids) not in ok:
                    dropped += 1
                    continue
                lines.append({"text": text, "label": ln.label, "speaker": ln.speaker, "atomic_id": str(ids[0])})
            elif rules.is_talk(kind, text, ln.refs):
                lines.append({"text": text, "label": ln.label, "speaker": ln.speaker})
            else:
                dropped += 1
        if lines:
            sections.append({"heading": s.heading.strip(), "lines": lines})
    return sections, dropped


def _create_deep(db: Session, user_id: UUID, col, kind: str, atoms: Sequence[quiz_rules.Atom], llm: LLMProvider,
                 embedder: EmbeddingProvider | None, tts: TTSProvider | None = None) -> StudioDocOut:
    """학습 가이드·브리핑 — 노트북 원자문서 전부를 묶음으로 나눠 병렬로 쓰고(묶음마다 인용 검증), 통과한 요약 줄로 개요를 쓴다."""
    chunks = rules.chunk_atoms(atoms, rules.AUDIO_PARTS if kind == "audio" else rules.MAX_CHUNKS)
    model = getattr(llm, "model", "?")

    def work(i: int, part: list[quiz_rules.Atom]):
        t0 = time.monotonic()
        n = len(part)
        try:
            res = llm.structured(StudioGen, system=rules.SYSTEM_PROMPT,
                                 user=rules.build_deep_prompt(kind, col.name, i + 1, len(chunks), part),
                                 check=lambda o: rules.problem(o, kind, n), max_tokens=rules.DEEP_MAX_TOKENS)
        except StructuredOutputError as exc:
            return i, [], 0, None, int((time.monotonic() - t0) * 1000), 0, str(exc)[:500]
        sections, dropped = _verify(kind, res.parsed, part, embedder)
        return i, sections, dropped, res.usage, int((time.monotonic() - t0) * 1000), res.attempts, None

    with ThreadPoolExecutor(max_workers=DEEP_WORKERS) as pool:
        results = sorted(pool.map(lambda a: work(*a), enumerate(chunks)), key=lambda r: r[0])
    parts, dropped = [], 0
    for _i, sections, dr, usage, ms, attempts, err in results:   # DB 기록은 이 스레드에서만(세션은 스레드 간에 나누지 않는다)
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose=f"studio_{kind}", model=model, usage=usage,
                            latency_ms=ms, attempts=attempts or 1, ok=err is None, error=err))
        parts.append(sections)
        dropped += dr
    merged = rules.merge_deep(kind, parts)
    if not merged:
        db.commit()
        raise RuntimeError("nothing verified")

    # 한눈에 보기 — 통과한 소단원 줄만 근거(L#)로. 검증은 그 줄의 원자문서와 대조
    by_id = {str(a.id): a for a in atoms}
    pool_lines = [ln for s in merged if s["heading"] not in (rules.GLOSSARY, rules.QUESTIONS) for ln in s["lines"]
                  if ln.get("atomic_id") in by_id][:60] if kind != "audio" else []   # 오디오는 대화 그대로(개요 없음)
    overview: list[dict] = []
    if pool_lines:
        t0 = time.monotonic()
        try:
            res = llm.structured(StudioGen, system=rules.OVERVIEW_SYSTEM,
                                 user=rules.build_overview_prompt(col.name, [ln["text"] for ln in pool_lines]),
                                 max_tokens=1200)
            db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose=f"studio_{kind}", model=model, usage=res.usage,
                                latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))
            refs = [by_id[ln["atomic_id"]] for ln in pool_lines]
            gen = StudioGen(title=res.parsed.title, sections=[
                s.model_copy(update={"lines": [ln.model_copy(update={"refs": [r.replace("L", "S", 1) for r in ln.refs]})
                                               for ln in s.lines]}) for s in res.parsed.sections])
            if rules.problem(gen, kind, len(refs)) is None:
                ov, dr = _verify(kind, gen, refs, embedder)
                dropped += dr
                overview = [{"heading": "한눈에 보기", "lines": [ln for s in ov for ln in s["lines"]]}] if ov else []
        except StructuredOutputError as exc:
            db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose=f"studio_{kind}", model=model,
                                latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
    sections = overview + merged
    doc = StudioDoc(user_id=user_id, collection_id=col.id, kind=kind, title=f"{col.name} {TITLES[kind]}",
                    content={"sections": sections, "dropped": dropped, "gen_title": f"{col.name} {TITLES[kind]}",
                             "chunks": len(chunks)}, model=model)
    db.add(doc)
    db.flush()
    if kind == "audio":
        _voice_over(db, user_id, doc, tts)
    db.commit()
    return get(db, user_id, doc.id)


def audio_path(doc_id: UUID) -> Path:
    return Path(get_settings().storage_dir) / "studio" / f"{doc_id}.mp3"


def _voice_over(db: Session, user_id: UUID, doc: StudioDoc, tts: TTSProvider | None) -> None:
    """오디오 대본을 줄마다 합성(병렬) → mp3 하나. 실패해도 대본은 남긴다(화면이 브라우저 음성으로 읽는다) — 실패 사유는 content에."""
    s = get_settings()
    tts = tts or default_tts_provider()
    lines = [ln for sec in doc.content["sections"] for ln in sec["lines"]]
    if tts.name == "none" or not lines or not has_ffmpeg():
        return
    voices = dict(zip(("A", "B"), [v.strip() for v in s.tts_voices.split(",")][:2], strict=False))

    def say(ln: dict) -> bytes | None:
        for _ in range(2):   # 한 번 더 — 줄 하나 때문에 전체를 잃지 않게
            try:
                return tts.synth(ln["text"], voices.get(ln.get("speaker") or "A", "sohee"))
            except Exception as exc:  # noqa: BLE001 — 줄 단위 실패는 세고 넘어간다
                log.warning("tts line failed: %s", str(exc)[:200])
        return None

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=TTS_WORKERS) as pool:
        parts = list(pool.map(say, lines))
    failed = sum(p is None for p in parts)
    chars = sum(len(ln["text"]) for ln, p in zip(lines, parts, strict=True) if p is not None)
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="studio_audio_tts", model=getattr(tts, "model", tts.name),
                        latency_ms=int((time.monotonic() - t0) * 1000), ok=failed < len(lines), error=f"{failed} lines failed" if failed else None,
                        cost_usd=round(chars * s.tts_usd_per_char, 6) if tts.name == "openrouter" else 0.0))
    try:
        mp3, starts, seconds = assemble([p or b"" for p in parts])
    except Exception as exc:  # noqa: BLE001
        doc.content = {**doc.content, "audio_error": str(exc)[:200]}
        return
    if not mp3:
        doc.content = {**doc.content, "audio_error": "no audio"}
        return
    path = audio_path(doc.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mp3)
    doc.content = {**doc.content, "audio": {"starts": starts, "seconds": seconds, "failed": failed, "chars": chars,
                                            "voices": voices, "model": getattr(tts, "model", tts.name)}}


def to_docx(db: Session, user_id: UUID, doc_id: UUID) -> tuple[str, bytes]:
    """글 결과물(학습 가이드·브리핑 등)을 Word 파일로 — 제목·칸·줄 그대로, 줄마다 원문 쪽(있으면)."""
    from io import BytesIO

    from docx import Document

    out = get(db, user_id, doc_id)
    d = Document()
    d.add_heading(out.title, level=0)
    for s in out.sections:
        d.add_heading(s.heading, level=1)
        for ln in s.lines:
            p = d.add_paragraph(style="List Bullet")
            if ln.label:
                p.add_run(f"{ln.label}  ").bold = True
            p.add_run(ln.text)
            if ln.page:
                p.add_run(f"  (p.{ln.page})").italic = True
    buf = BytesIO()
    d.save(buf)
    return out.title, buf.getvalue()


def _create_slides(db: Session, user_id: UUID, col, kind: str, atoms: Sequence[quiz_rules.Atom], llm: LLMProvider,
                   embedder: EmbeddingProvider | None, tts: TTSProvider | None) -> StudioDocOut:
    """슬라이드 덱(벡터 템플릿 → SVG·PDF·PPTX), 영상은 같은 덱 + 내레이션 음성 → mp4(agents/slides)."""
    deck, dropped, chunks = slides.build_deck(db, user_id, col.name, atoms, llm, embedder, f"studio_{kind}")
    if not deck:
        db.commit()
        raise RuntimeError("nothing verified")
    doc = StudioDoc(user_id=user_id, collection_id=col.id, kind=kind, title=f"{col.name} {TITLES[kind]}",
                    content={"sections": slides.deck_sections(deck), "slides": deck, "dropped": dropped, "chunks": chunks,
                             "gen_title": f"{col.name} {TITLES[kind]}"}, model=getattr(llm, "model", None))
    db.add(doc)
    db.flush()
    assets = slides.render(doc.id, deck, col.name)
    extra: dict = {}
    if kind == "video" and (video := slides.make_video(db, user_id, doc, deck, tts)):
        assets.append("video.mp4")
        extra["video"] = video
    doc.content = {**doc.content, **extra, "assets": assets}
    db.commit()
    return get(db, user_id, doc.id)


def _create_infographic(db: Session, user_id: UUID, col, atoms: Sequence[quiz_rules.Atom], sources: int, llm: LLMProvider,
                        embedder: EmbeddingProvider | None) -> StudioDocOut:
    """인포그래픽(11-30, 3단계) — 묶음마다 칸 하나(배치가 다르게) → 세로 포스터 SVG·PNG(벡터 템플릿, 이미지 생성 없음)."""
    blocks, dropped, chunks = slides.build_infographic(db, user_id, col.name, atoms, llm, embedder, "studio_infographic")
    if not blocks:
        db.commit()
        raise RuntimeError("nothing verified")
    doc = StudioDoc(user_id=user_id, collection_id=col.id, kind="infographic", title=f"{col.name} {TITLES['infographic']}",
                    content={"sections": slides.deck_sections(blocks), "blocks": blocks, "dropped": dropped, "chunks": chunks,
                             "gen_title": f"{col.name} {TITLES['infographic']}"}, model=getattr(llm, "model", None))
    db.add(doc)
    db.flush()
    doc.content = {**doc.content, "assets": slides.render_poster(doc.id, blocks, col.name, sources)}
    db.commit()
    return get(db, user_id, doc.id)


def create(db: Session, user_id: UUID, collection_id: UUID, kind: str, *,
           llm: LLMProvider | None = None, embedder: EmbeddingProvider | None = None, tts: TTSProvider | None = None) -> StudioDocOut:
    col = _own_collection(db, user_id, collection_id)
    atoms, _docs = _atoms(db, user_id, collection_id)
    if kind == "infographic":
        if not atoms:
            raise ValueError("no material")
        ensure_budget(db, user_id)
        return _create_infographic(db, user_id, col, atoms, len(_docs), llm or default_llm_provider("bulk"), embedder)
    if kind in ("slides", "video"):
        if not atoms:
            raise ValueError("no material")
        ensure_budget(db, user_id)
        return _create_slides(db, user_id, col, kind, atoms, llm or default_llm_provider("bulk"), embedder, tts)
    if kind in rules.DEEP_KINDS or kind == "audio":
        if not atoms:
            raise ValueError("no material")
        ensure_budget(db, user_id)
        return _create_deep(db, user_id, col, kind, atoms, llm or default_llm_provider("bulk"), embedder, tts)
    picked = quiz_rules.spread(atoms, rules.ATOMS[kind])
    if not picked:
        raise ValueError("no material")
    ensure_budget(db, user_id)
    llm = llm or default_llm_provider("bulk")
    n = len(picked)
    t0 = time.monotonic()
    try:
        res = llm.structured(StudioGen, system=rules.SYSTEM_PROMPT, user=rules.build_prompt(kind, col.name, _outline(db, user_id, col.id), picked),
                             check=lambda o: rules.problem(o, kind, n), max_tokens=rules.MAX_OUTPUT_TOKENS)
    except StructuredOutputError as exc:
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose=f"studio_{kind}", model=getattr(llm, "model", "?"),
                            latency_ms=int((time.monotonic() - t0) * 1000), ok=False, error=str(exc)[:500]))
        db.commit()
        raise RuntimeError("studio generation failed") from exc
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose=f"studio_{kind}", model=getattr(llm, "model", "?"), usage=res.usage,
                        latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts))

    sections, dropped = _verify(kind, res.parsed, picked, embedder)
    if not sections:
        db.commit()
        raise RuntimeError("nothing verified")
    doc = StudioDoc(user_id=user_id, collection_id=col.id, kind=kind, title=f"{col.name} {TITLES[kind]}",
                    content={"sections": sections, "dropped": dropped, "gen_title": res.parsed.title.strip()}, model=getattr(llm, "model", None))
    db.add(doc)
    db.commit()
    return get(db, user_id, doc.id)


def _own(db: Session, user_id: UUID, doc_id: UUID) -> StudioDoc:
    d = db.get(StudioDoc, doc_id)
    if d is None or d.user_id != user_id:
        raise LookupError("studio doc")
    return d


def _out(db: Session, d: StudioDoc, with_body: bool) -> StudioDocOut:
    audio = d.content.get("audio")
    out = StudioDocOut(id=d.id, collection_id=d.collection_id, kind=d.kind, title=d.title, created_at=d.created_at,
                       dropped=int(d.content.get("dropped", 0)), audio_seconds=audio["seconds"] if audio else None,
                       slide_count=len(d.content["slides"]) if d.content.get("slides") else None,
                       assets=list(d.content.get("assets", [])))
    if with_body:
        ids = [UUID(ln["atomic_id"]) for s in d.content.get("sections", []) for ln in s["lines"] if ln.get("atomic_id")]
        atoms = {a.id: a for a in db.scalars(select(AtomicDocument).where(AtomicDocument.id.in_(ids)))} if ids else {}

        def line(ln: dict) -> StudioLineOut:
            a = atoms.get(UUID(ln["atomic_id"])) if ln.get("atomic_id") else None
            return StudioLineOut(text=ln["text"], label=ln.get("label"), speaker=ln.get("speaker"),
                                 source_id=a.source_id if a else None,
                                 page=a.page_start + 1 if a and a.page_start is not None else None)
        out.sections = [StudioSectionOut(heading=s["heading"], lines=[line(ln) for ln in s["lines"]])
                        for s in d.content.get("sections", [])]
        out.audio_starts = audio["starts"] if audio else None
        out.slides = d.content.get("slides")
        if video := d.content.get("video"):
            out.audio_seconds, out.audio_starts = video["seconds"], video["starts"]
    return out


def get(db: Session, user_id: UUID, doc_id: UUID) -> StudioDocOut:
    return _out(db, _own(db, user_id, doc_id), with_body=True)


def list_docs(db: Session, user_id: UUID, collection_id: UUID) -> list[StudioDocOut]:
    _own_collection(db, user_id, collection_id)
    ds = db.scalars(select(StudioDoc).where(StudioDoc.user_id == user_id, StudioDoc.collection_id == collection_id)
                    .order_by(StudioDoc.created_at.desc()))
    return [_out(db, d, with_body=False) for d in ds]


def delete(db: Session, user_id: UUID, doc_id: UUID) -> None:
    db.delete(_own(db, user_id, doc_id))
    db.commit()
    audio_path(doc_id).unlink(missing_ok=True)
    shutil.rmtree(slides.asset_dir(doc_id), ignore_errors=True)


def slide_svg(db: Session, user_id: UUID, doc_id: UUID, n: int) -> Path:
    d = _own(db, user_id, doc_id)
    path = slides.asset_dir(d.id) / f"slide-{n:02d}.svg"
    if not 1 <= n <= len(d.content.get("slides") or []) or not path.exists():
        raise LookupError("slide")
    return path


def asset(db: Session, user_id: UUID, doc_id: UUID, name: str) -> tuple[Path, str]:
    """내려받기 파일(PDF·PPTX·mp4) — 정해 둔 이름만, 주인만."""
    d = _own(db, user_id, doc_id)
    path = slides.asset_dir(d.id) / name
    if name not in slides.ASSETS or name not in d.content.get("assets", []) or not path.exists():
        raise LookupError("asset")
    return path, slides.ASSETS[name]


def audio_file(db: Session, user_id: UUID, doc_id: UUID) -> Path:
    """합성한 mp3 — 주인만. 없으면 LookupError."""
    d = _own(db, user_id, doc_id)
    path = audio_path(d.id)
    if not d.content.get("audio") or not path.exists():
        raise LookupError("audio")
    return path

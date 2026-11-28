"""스튜디오 결과물(alembic 0037, -7) — 학습 가이드·브리핑·인포그래픽·오디오 개요·영상 개요. 화면 배치용 mock을 대체.

노트북 원자문서를 고르게 골라(퀴즈와 같은 spread) bulk 모델 1회 → 줄마다 인용 검증(코사인 0.62) → 통과한 줄만 저장.
커리큘럼(단원·개념 이름)은 구성 참고로만 준다(근거 아님). 오디오·영상의 소리는 화면이 브라우저 음성 합성으로 읽는다(추가 비용 0).
생성 전에 사용량 한도. 규칙·프롬프트는 core/studio.
"""
from __future__ import annotations

import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import doc_map
from app.agents._shared import default_embedding_provider, default_llm_provider, llm_call_row
from app.agents.cards import make_similarity_fn
from app.agents.quizzes import _atoms, _own_collection
from app.agents.usage import ensure_budget
from app.core import citation
from app.core import quiz as quiz_rules
from app.core import studio as rules
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider
from app.models import AtomicDocument, StudioDoc
from app.schemas import StudioDocOut, StudioGen, StudioLineOut, StudioSectionOut

AGENT = "studio"
TITLES = {"guide": "학습 가이드", "briefing": "브리핑", "infographic": "인포그래픽", "audio": "오디오 개요", "video": "영상 개요"}


def _outline(db: Session, user_id: UUID, collection_id: UUID) -> list[str]:
    out = []
    for ch in doc_map.notebook_curriculum(db, user_id, collection_id).chapters:
        stem = ch.map.filename.rsplit(".", 1)[0]
        for g in ch.map.groups:
            names = [c.name for c in g.concepts][:8]
            if names:
                out.append(f"{stem} · {g.label or '기초'}: {', '.join(names)}")
    return out


def create(db: Session, user_id: UUID, collection_id: UUID, kind: str, *,
           llm: LLMProvider | None = None, embedder: EmbeddingProvider | None = None) -> StudioDocOut:
    col = _own_collection(db, user_id, collection_id)
    atoms, _docs = _atoms(db, user_id, collection_id)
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

    # 인용 검증 — 줄마다 근거 조각과 대조. 통과한 줄만, 오디오의 짧은 연결 말은 근거 없이 둔다
    gen = res.parsed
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
    if not sections:
        db.commit()
        raise RuntimeError("nothing verified")
    doc = StudioDoc(user_id=user_id, collection_id=col.id, kind=kind, title=f"{col.name} {TITLES[kind]}",
                    content={"sections": sections, "dropped": dropped, "gen_title": gen.title.strip()}, model=getattr(llm, "model", None))
    db.add(doc)
    db.commit()
    return get(db, user_id, doc.id)


def _own(db: Session, user_id: UUID, doc_id: UUID) -> StudioDoc:
    d = db.get(StudioDoc, doc_id)
    if d is None or d.user_id != user_id:
        raise LookupError("studio doc")
    return d


def _out(db: Session, d: StudioDoc, with_body: bool) -> StudioDocOut:
    out = StudioDocOut(id=d.id, collection_id=d.collection_id, kind=d.kind, title=d.title, created_at=d.created_at,
                       dropped=int(d.content.get("dropped", 0)))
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

"""학습 카드 생성(DECISIONS 0054) — 문서 처리가 'ready'가 된 뒤 따로 도는 단계(agents/ingestion._enrich_stage)가 부른다.

- 개념 지도 자료: 개념 1개 = 호출 1회 → 카드 core 2·support 1장(core/concept_cards). 카드는 그 개념(entity_id)을 가리킨다.
  문서 안에서 답이 거의 같은 카드는 거른다(개념끼리 근거를 나누면 같은 카드가 두 번 나왔다).
- 언어 표현 자료: 표현의 근거 원자문서 1개 = 카드 1장(개념 없음, entity_id NULL) — 이 경로만 원자문서 단위다.

카드는 verify_generated_card(근거 대조)를 통과한 것만 DB에 남긴다 — 실패한 카드를 저장하는 경로는 없다.
make_similarity_fn은 인용 검증(core/citation)의 유사도 함수 — 학습 도우미·개념 설명·골격도 같은 것을 쓴다.
(2026-11-16 전에는 옛 질의응답 경로 agents/qa.py에 같이 있었다 — 그 경로를 지우며 옮겼다.)
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    llm_call_row,
    llm_slot,
    observed_embedding_provider,
)
from app.config import get_settings
from app.core import citation
from app.core import concept_cards as cc
from app.core.doc_profile import brief as doc_brief
from app.core.fsrs_service import CardState
from app.core.generation import CARD_SYSTEM_PROMPT, build_card_prompt, card_spec_for
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider
from app.core.resolve import cosine_similarity
from app.db import SessionLocal
from app.models import AtomicDocument, Card, DocumentSkeleton, LLMCall, SourceDocument
from app.schemas import ConceptCardGen, ConceptCardsGen, GeneratedCardDraft, GeneratedCardOut


@dataclass
class AtomicCardDraft:
    """원자문서 1개로 만든 카드 초안과 검증 결과(저장 전) — 언어 표현 자료만."""
    draft: GeneratedCardDraft | None
    verified: bool
    result: object | None          # LLMResult — 토큰·시도 수
    latency_ms: int
    error: str | None = None
    translate_to: str | None = None


def draft_card_for_atomic(atomic: AtomicDocument, llm: LLMProvider, embedder: EmbeddingProvider) -> AtomicCardDraft:
    """언어 표현의 근거 원자문서 1개 → 카드 초안 1장 + 근거 대조(verify_generated_card). DB에 쓰지 않는다.
    source_ids를 코드가 [atomic.id]로 고정하므로 GROUNDING은 늘 통과하고, 실제 검증은 ENTAILMENT(임베딩 유사도)다."""
    t0 = time.monotonic()
    # 카드 유형은 분해 단계의 기능 태그로 정한다. 원문 언어가 표시 언어와 다르면 표시용 번역을 같은
    # 호출에서 따로 받는다 — 원문 필드만 아래 검증을 거치고, 번역은 display_translation에만 저장한다.
    wanted, focus = card_spec_for(atomic.function_tag, atomic.order_in_source)
    target = get_settings().card_translation_lang
    translate_to = target if target and atomic.lang and atomic.lang != target else None
    try:
        with llm_slot():
            result = llm.structured(
                GeneratedCardDraft, system=CARD_SYSTEM_PROMPT,
                user=build_card_prompt(atomic.title, atomic.body_md, wanted, atomic.lang, focus, translate_to,
                                       brief=doc_brief(atomic.source.doc_profile)),
            )
    except StructuredOutputError as exc:
        return AtomicCardDraft(None, False, None, _elapsed_ms(t0), str(exc)[:500], translate_to)
    latency = _elapsed_ms(t0)
    draft = result.parsed
    # 객관식인데 오답 보기가 3개가 안 되면(정답과 같은 문장 포함) 보기 화면이 성립하지 않는다 → 단답형으로 낮춘다
    distractors = [d for d in dict.fromkeys(draft.distractors or []) if d.strip() and d != draft.answer]
    if draft.type == "mcq" and len(distractors) >= 3:
        draft = draft.model_copy(update={"distractors": distractors[:3]})
    else:
        draft = draft.model_copy(update={"type": "recall" if draft.type == "mcq" else draft.type, "distractors": None})
    # 본문 벡터는 인제스천 때 이미 계산했다(원자문서당 임베딩 1회) — 검증은 답 문장만 새로 임베딩한다.
    known = {atomic.body_md: list(atomic.dense)} if atomic.dense is not None else {}
    checked = citation.verify_generated_card(
        draft.answer, [atomic.id], {atomic.id: atomic.body_md}, similarity_fn=make_similarity_fn(embedder, known),
    )
    return AtomicCardDraft(draft, checked.is_publishable, result, latency, None, translate_to)


def generate_expression_card(
    atomic_id: UUID,
    user_id: UUID,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    meter=None,
) -> list[GeneratedCardOut]:
    """언어 표현 자료의 원자문서 1개 → 카드 최대 1장(draft_card_for_atomic, 개념 없음). 검증을 통과한 카드만 저장한다.

    카드는 병합 제안과 달리 그래프 구조를 오염시키지 않으므로(I3는 엔티티 병합·위키링크·
    프로젝트엣지에만 적용) 승인 큐 없이 바로 생성한다. 대신 answer-source 검증은 반드시 통과해야 한다."""
    owns_db = db is None
    db = db or SessionLocal()
    llm = llm or default_llm_provider("bulk")
    try:
        atomic = db.get(AtomicDocument, atomic_id)
        if atomic is None or atomic.user_id != user_id:
            return []
        embedder = observed_embedding_provider(db, user_id, "cards", embedder or default_embedding_provider(),
                                               source_id=atomic.source_id)
        # LLM 호출(수 초) 동안 DB 커넥션을 쥐고 있지 않게 트랜잭션을 끝낸다(expire_on_commit=False라
        # atomic 속성은 그대로 쓸 수 있다). 카드 생성은 병렬로 돌아서 쥐고 있으면 커넥션 풀이 바닥난다.
        db.commit()
        out = draft_card_for_atomic(atomic, llm, embedder)
        db.add(_llm_call_row(user_id, llm, "generate_card", out.result, out.error, out.latency_ms, source_id=atomic.source_id))
        if out.result is not None and meter is not None:  # 인제스천의 문서당 런타임 비용 상한(agents/ingestion.CostMeter)
            meter.add(getattr(llm, "model", "unknown"), out.result.usage.prompt_tokens, out.result.usage.completion_tokens)
        if out.draft is None or not out.verified:
            db.commit()
            return []
        draft, translate_to = out.draft, out.translate_to
        state = CardState.new()
        translation = None
        if translate_to and draft.translation is not None and draft.translation.question.strip():
            translation = {
                "lang": translate_to, "question": draft.translation.question, "answer": draft.translation.answer,
                "distractors": (draft.translation.distractors or [])[:3] if draft.type == "mcq" else None,
                "machine": True, "verified": False,
            }
        card = Card(
            user_id=user_id, atomic_id=atomic.id, card_type=draft.type,
            question=draft.question, answer=draft.answer,
            distractors=draft.distractors, source_ids=[atomic.id],
            due=state.due, stability=state.stability, difficulty=state.difficulty,
            step=state.step, state=state.state, last_review=state.last_review,
            display_translation=translation,
        )
        db.add(card)
        db.commit()
        return [GeneratedCardOut(
            type=draft.type, question=draft.question, answer=draft.answer,
            source_ids=[atomic.id], distractors=draft.distractors,
        )]
    finally:
        if owns_db:
            db.close()


# --- 개념마다 카드 -----------------------------------------------------------------------------

def concepts_for_source(db: Session, source_id: UUID) -> list[cc.ConceptIn]:
    """개념 지도의 개념(뺀 것 제외) — 이름·별칭·검증된 정의·중요도·근거 원자문서(지도 순서)·노드 id."""
    sk = db.get(DocumentSkeleton, source_id)
    if sk is None or sk.mode != "concepts" or sk.applied_at is None:
        return []
    atoms = {str(a.id): a for a in db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == source_id))}
    out = []
    for t in sk.topics:
        for c in t.get("concepts", []):
            if c.get("removed") or not c.get("entity_id"):
                continue
            ev = [atoms[x] for x in c.get("evidence_atomic_ids", []) if x in atoms]
            out.append(cc.ConceptIn(
                name=c["name"], importance=c.get("importance", "core"), aliases=c.get("aliases", []),
                definition=c.get("user_definition") or (c.get("definition", "") if c.get("definition_ok") else ""),
                entity_id=UUID(c["entity_id"]),
                evidence=[cc.EvidenceAtom(a.id, a.title, a.body_md, a.page_start + 1 if a.page_start is not None else None,
                                          list(a.dense) if a.dense is not None else None) for a in ev]))
    return out


@dataclass
class ConceptCardsDraft:
    """개념 하나로 만든 카드 초안과 검증 결과(저장 전). skipped = 부르지 않은 이유(근거가 얇음)."""
    concept: cc.ConceptIn
    cards: list[tuple[ConceptCardGen, cc.EvidenceAtom, bool]] = field(default_factory=list)   # (카드, 근거, 검증 통과)
    result: object | None = None
    latency_ms: int = 0
    error: str | None = None
    skipped: str | None = None


def draft_cards_for_concept(c: cc.ConceptIn, llm: LLMProvider, embedder: EmbeddingProvider, *, lang: str | None,
                            translate_to: str | None, brief: str = "") -> ConceptCardsDraft:
    """개념 1개 → 카드 초안(호출 1회) + 카드마다 고른 근거 원자문서와 대조. DB에 쓰지 않는다."""
    ev, why = cc.pick_evidence(c)
    if why:
        return ConceptCardsDraft(c, skipped=why)
    t0 = time.monotonic()
    try:
        with llm_slot():
            res = llm.structured(ConceptCardsGen, system=cc.CARDS_SYSTEM_PROMPT,
                                 user=cc.build_cards_prompt(c, ev, lang=lang, translate_to=translate_to, brief=brief),
                                 check=lambda o: cc.cards_problem(o, c.n_cards, len(ev)), max_tokens=cc.MAX_OUTPUT_TOKENS)
    except StructuredOutputError as exc:
        return ConceptCardsDraft(c, latency_ms=_elapsed_ms(t0), error=str(exc)[:500])
    out = ConceptCardsDraft(c, result=res, latency_ms=_elapsed_ms(t0))
    for k in res.parsed.cards:
        k = cc.normalize_card(k)
        atom = ev[k.ref - 1]
        known = {atom.body: atom.dense} if atom.dense is not None else {}
        ok = citation.verify_generated_card(k.answer, [atom.atomic_id], {atom.atomic_id: atom.body},
                                            similarity_fn=make_similarity_fn(embedder, known)).is_publishable
        out.cards.append((k, atom, ok))
    return out


def save_concept_cards(db: Session, user_id: UUID, draft: ConceptCardsDraft, answers: list[str],
                       translate_to: str | None) -> int:
    """검증을 통과하고 문서 안 다른 카드와 답이 겹치지 않는 카드만 저장한다. answers = 이 문서에 이미 있는 카드의 답(늘어난다)."""
    saved = 0
    for k, atom, ok in draft.cards:
        if not ok or cc.is_near_duplicate(k.answer, answers):
            continue
        translation = None
        if translate_to and k.translation is not None and k.translation.question.strip():
            translation = {"lang": translate_to, "question": k.translation.question, "answer": k.translation.answer,
                           "distractors": (k.translation.distractors or [])[:3] if k.type == "mcq" else None,
                           "machine": True, "verified": False}
        state = CardState.new()
        db.add(Card(user_id=user_id, atomic_id=atom.atomic_id, entity_id=draft.concept.entity_id, card_type=k.type,
                    question=k.question, answer=k.answer, distractors=k.distractors, source_ids=[atom.atomic_id],
                    due=state.due, stability=state.stability, difficulty=state.difficulty, step=state.step,
                    state=state.state, last_review=state.last_review, display_translation=translation))
        answers.append(k.answer)
        saved += 1
    return saved


def card_language(db: Session, source_id: UUID) -> tuple[str | None, str | None]:
    """(카드 언어 = 원문 언어, 표시 번역 언어 — 원문과 다를 때만)."""
    src = db.get(SourceDocument, source_id)
    lang = src.lang if src else None
    target = get_settings().card_translation_lang
    return lang, (target if target and lang and lang != target else None)


def make_similarity_fn(embedder: EmbeddingProvider, known: dict[str, list[float]] | None = None) -> citation.SimilarityFn:
    """known: 이미 계산된 텍스트 → 벡터(인제스천 때 저장한 원자문서 dense). 없는 텍스트만 한 번에 임베딩한다."""
    known = known or {}

    def _fn(text: str, evidence: list[str]) -> list[float]:
        if not evidence:
            return []
        missing = [t for t in [text, *evidence] if t not in known]
        fresh = dict(zip(missing, embedder.embed(missing), strict=True)) if missing else {}
        vec = {**known, **fresh}
        return [cosine_similarity(vec[text], vec[ev]) for ev in evidence]
    return _fn


def _elapsed_ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def _llm_call_row(user_id: UUID, llm: LLMProvider, purpose: str, result, error: str | None, latency_ms: int,
                  *, source_id: UUID | None = None) -> LLMCall:
    if result is not None:
        return llm_call_row(
            user_id=user_id, agent="cards", purpose=purpose, model=getattr(llm, "model", "unknown"),
            usage=result.usage,
            latency_ms=latency_ms, attempts=result.attempts, ok=True, source_id=source_id,
        )
    return llm_call_row(
        user_id=user_id, agent="cards", purpose=purpose, model=getattr(llm, "model", "unknown"),
        latency_ms=latency_ms, attempts=0, ok=False, error=error, source_id=source_id,
    )

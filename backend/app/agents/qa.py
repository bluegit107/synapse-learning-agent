"""질의응답·문제생성 런타임 에이전트.

파이프라인 순서는 고정이다(4.2~4.4):
    검색 3채널 → RRF → 재랭커 → 구조화 생성 → citation.verify → render

카드 생성은 verify_generated_card를 통과한 것만 DB에 남긴다 — 실패한 카드를 저장하는
경로는 없다(4.4).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import _retrieval
from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    default_rerank_provider,
    llm_call_row,
    llm_slot,
    observed_embedding_provider,
    observed_rerank_provider,
)
from app.config import get_settings
from app.core import citation
from app.core.doc_profile import brief as doc_brief
from app.core.fsrs_service import CardState
from app.core.fusion import reciprocal_rank_fusion
from app.core.generation import (
    ANSWER_SYSTEM_PROMPT,
    CARD_SYSTEM_PROMPT,
    build_answer_prompt,
    build_card_prompt,
    card_spec_for,
)
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider, RerankProvider
from app.core.resolve import cosine_similarity
from app.db import SessionLocal
from app.models import AtomicDocument, Card, DocumentSection, LLMCall, Mention, NodeMetric, SourceDocument
from app.schemas import AnswerOut, GeneratedCardDraft, GeneratedCardOut, QAClaimOut, QAResponse, QASourceOut

log = logging.getLogger(__name__)


class ProviderUnavailable(RuntimeError):
    """임베딩 등 필수 외부 프로바이더에 닿지 못했다 — API는 503으로 돌려준다(500이 아니라)."""

NO_GROUNDING_MESSAGE = "제공된 문서에서 근거를 찾지 못했습니다."


@dataclass
class AnswerTrace:
    """answer()의 내부 경과 — 평가 러너(eval/run.py)가 검색 재현율·인용 정밀도를 재려고 쓴다. API로 내보내지 않는다."""
    response: QAResponse
    candidate_ids: list[UUID] = field(default_factory=list)   # RRF 상위(재랭킹 전) — Answer Recall@k 기준
    context_ids: list[UUID] = field(default_factory=list)     # 실제로 LLM 컨텍스트에 들어간 것
    verification: citation.VerificationResult | None = None


def answer(
    question: str,
    user_id: UUID,
    top_k: int = 8,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    reranker: RerankProvider | None = None,
) -> QAResponse:
    """검증을 통과한 문장만 반환한다(answer_detailed의 응답 부분)."""
    return answer_detailed(
        question, user_id, top_k, db=db, llm=llm, embedder=embedder, reranker=reranker,
    ).response


def answer_detailed(
    question: str,
    user_id: UUID,
    top_k: int = 8,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    reranker: RerankProvider | None = None,
) -> AnswerTrace:
    """검증을 통과한 문장만 반환한다.

    citation.verify에 넘기는 retrieved는 **이번 턴에 검색된 것만**이어야 한다 — 재랭킹 후
    실제로 컨텍스트에 들어간 top_k개로 한정한다. 전체 코퍼스를 넘기면 UNKNOWN_SOURCE 검사가
    무력화된다.
    """
    owns_db = db is None
    db = db or SessionLocal()
    #: 답변 생성은 정확도가 중요해 primary(고급) 모델을 쓴다 — 분해·추출·카드생성과
    # 다른 결정이다. 실측 리뷰로 이 구분이 빠져 있던 걸 발견해서 고쳤다(세션기록 참조).
    llm = llm or default_llm_provider("judge")
    embedder = observed_embedding_provider(db, user_id, "qa", embedder or default_embedding_provider())
    reranker = observed_rerank_provider(db, user_id, "qa", reranker or default_rerank_provider())
    try:
        try:
            query_vector = embedder.embed([question])[0]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            db.commit()  # 실패한 embed 호출의 llm_calls 행은 남긴다(관측성)
            raise ProviderUnavailable(f"embedding provider unavailable: {exc}") from exc
        dense_ids = _retrieval.dense_search(db, user_id, query_vector)
        sparse_ids = _retrieval.sparse_search(db, user_id, question)
        graph_ids = _retrieval.graph_search(db, user_id, question)

        fused = reciprocal_rank_fusion([dense_ids, sparse_ids, graph_ids], weights=[1.0, 1.0, 0.5], top_n=20)
        candidate_ids = [cid for cid, _score in fused]
        if not candidate_ids:
            return AnswerTrace(QAResponse(answer=NO_GROUNDING_MESSAGE, citations=[], rejected_count=0, grounded=False))

        bodies = _retrieval.fetch_bodies(db, candidate_ids)
        texts = [bodies[cid] for cid in candidate_ids]
        try:
            ranked = reranker.rerank(question, texts, top_k)
        except (httpx.HTTPError, ValueError, KeyError):
            # 재랭커는 선택 단계다(NoOpReranker와 같은 취급) — 설정 오류·장애로 답변 전체를 죽이지 않고
            # RRF 순서로 진행한다. 실패는 llm_calls(ok=False)와 로그에 남는다.
            log.warning("rerank failed — falling back to RRF order", exc_info=True)
            ranked = []
        top_ids = [candidate_ids[i] for i, _score in ranked] if ranked else candidate_ids[:top_k]
        contexts = [(cid, bodies[cid]) for cid in top_ids]
        retrieved = dict(contexts)

        t0 = time.monotonic()
        try:
            result = llm.structured(
                AnswerOut, system=ANSWER_SYSTEM_PROMPT, user=build_answer_prompt(question, contexts),
            )
        except StructuredOutputError as exc:
            db.add(_llm_call_row(user_id, llm, "answer", None, str(exc)[:500], _elapsed_ms(t0)))
            db.commit()
            return AnswerTrace(
                QAResponse(answer=NO_GROUNDING_MESSAGE, citations=[], rejected_count=0, grounded=False),
                candidate_ids, top_ids,
            )
        db.add(_llm_call_row(user_id, llm, "answer", result, None, _elapsed_ms(t0)))
        db.commit()

        claims = [
            citation.Claim(text=c.text, source_ids=tuple(c.source_ids)) for c in result.parsed.claims
        ]
        #: 설정이 grounding_only면 언어가 확실히 다른 문장은 ENTAILMENT 대신 GROUNDING만(기본은 check)
        lang_fn = detect_language if get_settings().cross_lingual_entailment == "grounding_only" else None
        verification = citation.verify(
            claims, retrieved, similarity_fn=_make_similarity_fn(embedder), lang_fn=lang_fn,
        )

        if not verification.publishable:
            return AnswerTrace(QAResponse(
                answer=NO_GROUNDING_MESSAGE, citations=[],
                rejected_count=len(verification.rejected), grounded=False,
            ), candidate_ids, top_ids, verification)

        used = sorted({sid for c in verification.publishable for sid in c.claim.source_ids}, key=str)
        return AnswerTrace(QAResponse(
            answer=verification.render(), citations=list(used),
            rejected_count=len(verification.rejected), grounded=True,
            claims=[QAClaimOut(text=c.claim.text, source_ids=list(c.claim.source_ids)) for c in verification.publishable],
            sources=_cited_sources(db, user_id, verification.publishable),
        ), candidate_ids, top_ids, verification)
    finally:
        if owns_db:
            db.close()


def _cited_sources(db: Session, user_id: UUID, publishable) -> list[QASourceOut]:
    """검증을 통과한 문장들이 인용한 원자문서를 첫 인용 순으로 — 화면의 [1], [2] 번호가 이 순서다."""
    order: list[UUID] = []
    for c in publishable:
        for sid in c.claim.source_ids:
            if sid not in order:
                order.append(sid)
    if not order:
        return []
    rows = {
        r.id: r for r in db.execute(
            select(AtomicDocument.id, AtomicDocument.title, AtomicDocument.source_id,
                   SourceDocument.filename, DocumentSection.path, AtomicDocument.page_start, AtomicDocument.anchor_text)
            .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
            .outerjoin(DocumentSection, DocumentSection.id == AtomicDocument.section_id)
            .where(AtomicDocument.id.in_(order), AtomicDocument.user_id == user_id)
        ).all()
    }
    top_entity: dict[UUID, UUID] = {}
    for atomic_id, entity_id, _pr in db.execute(
        select(Mention.atomic_id, Mention.entity_id, NodeMetric.pagerank)
        .join(NodeMetric, (NodeMetric.node_id == Mention.entity_id) & (NodeMetric.node_kind == "entity"))
        .where(Mention.atomic_id.in_(order), NodeMetric.user_id == user_id)
        .order_by(Mention.atomic_id, NodeMetric.pagerank.desc())
    ).all():
        top_entity.setdefault(atomic_id, entity_id)
    return [
        QASourceOut(
            id=i, title=rows[i].title, source_id=rows[i].source_id, source_filename=rows[i].filename,
            section_path=list(rows[i].path or []), entity_id=top_entity.get(i),
            page=None if rows[i].page_start is None else rows[i].page_start + 1, anchor_text=rows[i].anchor_text,
        )
        for i in order if i in rows
    ]


def generate_cards_for_atomic(
    atomic_id: UUID,
    user_id: UUID,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    meter=None,
) -> list[GeneratedCardOut]:
    """원자문서 1개 → 카드 최대 1장. verify_generated_card를 통과 못 하면 저장하지 않는다.

    카드는 병합 제안과 달리 그래프 구조를 오염시키지 않으므로(I3는 엔티티 병합·위키링크·
    프로젝트엣지에만 적용) 승인 큐 없이 바로 생성한다. 대신 answer-source 검증은 반드시 통과해야
    한다(4.5 "절대 아끼면 안 되는 지점") — source_ids를 코드가 [atomic.id]로 고정해서
    GROUNDING은 항상 자동 통과이므로, 실제 검증은 ENTAILMENT(임베딩 유사도)가 담당한다.
    """
    owns_db = db is None
    db = db or SessionLocal()
    llm = llm or default_llm_provider("bulk")
    try:
        atomic = db.get(AtomicDocument, atomic_id)
        if atomic is None or atomic.user_id != user_id:
            return []
        embedder = observed_embedding_provider(db, user_id, "qa", embedder or default_embedding_provider(),
                                               source_id=atomic.source_id)
        # LLM 호출(수 초) 동안 DB 커넥션을 쥐고 있지 않게 트랜잭션을 끝낸다(expire_on_commit=False라
        # atomic 속성은 그대로 쓸 수 있다). 카드 생성은 병렬로 돌아서 쥐고 있으면 커넥션 풀이 바닥난다.
        db.commit()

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
            db.add(_llm_call_row(user_id, llm, "generate_card", None, str(exc)[:500], _elapsed_ms(t0), source_id=atomic.source_id))
            db.commit()
            return []
        db.add(_llm_call_row(user_id, llm, "generate_card", result, None, _elapsed_ms(t0), source_id=atomic.source_id))
        if meter is not None:  # 인제스천의 문서당 런타임 비용 상한(agents/ingestion.CostMeter)
            meter.add(getattr(llm, "model", "unknown"), result.usage.prompt_tokens, result.usage.completion_tokens)

        draft = result.parsed
        # 객관식인데 오답 보기가 3개가 안 되면(정답과 같은 문장 포함) 보기 화면이 성립하지 않는다 → 단답형으로 낮춘다
        distractors = [d for d in dict.fromkeys(draft.distractors or []) if d.strip() and d != draft.answer]
        if draft.type == "mcq" and len(distractors) >= 3:
            draft = draft.model_copy(update={"distractors": distractors[:3]})
        else:
            draft = draft.model_copy(update={"type": "recall" if draft.type == "mcq" else draft.type, "distractors": None})
        retrieved = {atomic.id: atomic.body_md}
        # 본문 벡터는 인제스천 때 이미 계산했다(원자문서당 임베딩 1회) — 검증은 답 문장만 새로 임베딩한다.
        # 같은 모델·같은 텍스트라 값이 같다. 검증 규칙(citation.py)은 그대로다.
        known = {atomic.body_md: list(atomic.dense)} if atomic.dense is not None else {}
        checked = citation.verify_generated_card(
            draft.answer, [atomic.id], retrieved, similarity_fn=_make_similarity_fn(embedder, known),
        )
        if not checked.is_publishable:
            db.commit()
            return []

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


def _make_similarity_fn(embedder: EmbeddingProvider, known: dict[str, list[float]] | None = None) -> citation.SimilarityFn:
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
            user_id=user_id, agent="qa", purpose=purpose, model=getattr(llm, "model", "unknown"),
            usage=result.usage,
            latency_ms=latency_ms, attempts=result.attempts, ok=True, source_id=source_id,
        )
    return llm_call_row(
        user_id=user_id, agent="qa", purpose=purpose, model=getattr(llm, "model", "unknown"),
        latency_ms=latency_ms, attempts=0, ok=False, error=error, source_id=source_id,
    )

"""인제스천 런타임 에이전트 — 구조 우선 + 승격 게이트(2단계 위에 얹음).

계약(5.2): 원문을 호출자에게 반환하지 않는다. 요약 통계만 돌려준다.

단계(문서 상태 status=indexing일 때 stage로 세분화 — UI 진행 표시 "구조 확인됨 → 핵심 개념 추출 중 → 관계·카드 생성 중"):
  1) prepare_document — 구조 파싱(LLM 없음, 수 초): 파싱 → 스캔본 밀도 검사 → 언어감지 → 목차(document_sections)
     → 청킹 → 과금 전 비용 추정. 확인이 필요하면 awaiting_confirmation에서 멈춘다(사용자가 계속/취소).
  2) run_document —
     a. 핵심 개념 추출 중(stage=concepts): 청크별 원자 분해(LLM) + 원자문서당 임베딩 1회. **청크가 끝나는 대로**
        짧은 트랜잭션으로 원자문서를 기록한다 — 검색(QA)에는 바로 나타나고, 재시작하면 끝난 청크는 건너뛴다.
     b. 후보 집계·승격 게이트(LLM 없음): 통계 키프레이즈 + 분해 단계 tag_candidates → 표기 정규화 → 사용자 코퍼스
        전체의 원자문서 빈도 → DF ≥ 임계치 OR 제목·목차 OR 수동 지정만 entities로 승격. 승격 안 된 후보는
        concept_candidates에만 남는다(병합 제안 대상 아님, P8).
     c. 관계·카드 생성 중(stage=relations): 승격 개념 쌍 배치 관계 판정(LLM) + PART_OF 방향 검증 + 승격 개념의
        기준 원자문서에만 카드. 배치·카드가 끝나는 대로 기록하고 그래프 지표를 주기적으로 다시 계산한다(점진 표시).
LLM/임베딩 프로바이더는 주입 가능하다 — 테스트는 MockLLMProvider로 네트워크 없이 전체를 돈다.

엔티티 병합(merge_suggestions) 동일성 최종 판정은 여기서 하지 않는다 — 후보 생성(임베딩 유사도)까지만.
표기만 다른 이름("memory leaks"/"memory leak")은 승격 전에 정규화 키로 한 개념이 된다 — 의미 판단이 아니라
추출 전처리다.
"""
from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.agents import metrics, qa
from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    llm_call_row,
    llm_slot,
    lock_user,
    observed_embedding_provider,
)
from app.config import get_settings
from app.core import cost as cost_core
from app.core.anchoring import chunk_anchors, exact_span_anchor, heading_pages, refine_to_page
from app.core.backmatter import strip_back_matter
from app.core.chunking import Chunk, split_markdown
from app.core.concept_map import estimate_tokens as concept_map_tokens
from app.core.decompose import SYSTEM_PROMPT as DECOMPOSE_SYSTEM_PROMPT
from app.core.decompose import build_user_prompt as decompose_build_user_prompt
from app.core.doc_profile import SYSTEM_PROMPT as PROFILE_SYSTEM_PROMPT
from app.core.doc_profile import DocumentProfileOut, brief, profile_problem
from app.core.doc_profile import build_user_prompt as profile_build_user_prompt
from app.core.doc_profile import clean as clean_profile
from app.core.lang import detect_language
from app.core.llm import (
    ImageInput,
    LLMProvider,
    LLMTransportError,
    MockLLMProvider,
    OpenRouterClient,
    StructuredOutputError,
)
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.normalize import ngram_keys, tokens
from app.core.outline import restore_structure
from app.core.page_diagnosis import summarize as summarize_pages
from app.core.page_render import render_pages
from app.core.parsing import parse_source_detailed
from app.core.profiles import classify as classify_profile
from app.core.promotion import (
    DEFAULT_PROMOTION_THRESHOLD,
    MAX_TERM_WORDS,
    AtomInput,
    Candidate,
    Promoted,
    card_targets,
    collect_candidates,
    effective_threshold,
    gate_outcome,
    outcome_curve,
    promote,
    title_key_sets,
)
from app.core.providers import EmbeddingProvider
from app.core.relations import (
    Batch,
    ConceptOccurrence,
    Placement,
    check_part_of,
    cooccurring_pairs,
    make_batches,
    orient,
)
from app.core.resolve import EntityVector, cosine_similarity, find_merge_candidates
from app.core.spans import split_spans
from app.core.structure import Section, assign_section, build_sections, text_density
from app.core.triples import SYSTEM_PROMPT as RELATE_SYSTEM_PROMPT
from app.core.triples import build_user_prompt as relate_build_user_prompt
from app.core.vision import SYSTEM_PROMPT as VISION_SYSTEM_PROMPT
from app.core.vision import PageTranscriptOut, transcript_problem
from app.core.vision import build_user_prompt as vision_build_user_prompt
from app.core.workflows import route as route_workflow
from app.db import SessionLocal
from app.models import (
    AtomicDocument,
    AtomicDocumentTag,
    Card,
    ConceptCandidate,
    DocumentPage,
    DocumentSection,
    DocumentSkeleton,
    Entity,
    LLMCall,
    Mention,
    MergeSuggestion,
    Relation,
    SourceDocument,
    Tag,
)
from app.schemas import AtomicDecomposeOut, IngestionSummary, RelationBatchOut

log = logging.getLogger(__name__)

# 한 문서 안에서 LLM 호출(청크 분해·관계 배치·카드)을 동시에 몇 개까지 보낼지. 전역 상한은 _shared.llm_slot.
INGEST_CONCURRENCY = 4
# 추출된 글자(문자, 숫자·기호 제외)가 이보다 적으면 읽을 수 있는 텍스트가 없는 문서로 본다(스캔본 → 실패)
MIN_EXTRACTED_LETTERS = 3
# 같은 문서 안에서 이 유사도 이상인 원자문서는 반복 슬라이드로 보고 하나만 남긴다(문서 간에는 적용하지 않는다)
DUPLICATE_ATOM_SIMILARITY = 0.97
# 청크 i의 j번째 원자문서 순서 = i * ORDER_STRIDE + j. 청크가 끝나는 순서와 무관하게 문서 순서가 유지된다.
ORDER_STRIDE = 1000
# 비용 상한 맞추기에서 시도할 임계치 범위(기본 임계치부터)
THRESHOLD_SPAN = 25
# 관계·카드 단계에서 그래프 지표를 다시 계산하는 최소 간격(초) — 점진 표시용
METRICS_REFRESH_SEC = 20.0


class CostMeter:
    """문서 1건 처리 중 실제로 쓴 LLM 비용(토큰 × 단가) 누적 — 런타임 상한(2026-09-26).

    사전 추정(core/cost)은 첫 실측에서 실제의 62%였다 — 추정만으로는 상한을 지킬 수 없다. 그래서 호출이 끝날 때마다
    실제 토큰으로 누적하고, 상한에 닿으면 처리를 멈춘다(추정은 보정 정보로만 쓴다). 임베딩은 토큰을 기록하지 않아
    제외한다(단가 $0.01/1M — 문서당 1센트 미만). 스레드 안전.
    """

    def __init__(self, cap_usd: float | None, prices: dict[str, tuple[float, float]], spent_usd: float = 0.0) -> None:
        self.cap_usd = cap_usd
        self.prices = prices
        self.spent_usd = spent_usd
        self._lock = threading.Lock()

    def add(self, model: str, prompt_tokens: int | None, completion_tokens: int | None) -> None:
        if not prompt_tokens and not completion_tokens:
            return
        usd = cost_core.call_cost((prompt_tokens or 0, completion_tokens or 0), model, self.prices)
        with self._lock:
            self.spent_usd += usd

    @property
    def exceeded(self) -> bool:
        return self.cap_usd is not None and self.spent_usd >= self.cap_usd


class CostCapReached(Exception):
    """문서당 비용 상한에 닿아 처리를 멈췄다. 끝난 부분은 기록돼 있고, 확인하면 이어서 한다."""


class _CallSink:
    """스레드들이 만드는 llm_calls 행을 모아뒀다가 메인 스레드의 기록 트랜잭션에서 한꺼번에 쓴다.
    SQLAlchemy Session은 스레드 안전하지 않다 — observed_embedding_provider가 요구하는 `.add()`만 흉내낸다.
    meter가 있으면 행을 받을 때마다 실제 비용을 누적한다. source_id가 있으면 모든 행을 그 문서의 호출로 표시한다."""

    def __init__(self, meter: CostMeter | None = None, source_id: UUID | None = None) -> None:
        self.rows: list[LLMCall] = []
        self._lock = threading.Lock()
        self.meter = meter
        self.source_id = source_id

    def add(self, row: LLMCall) -> None:
        if row.source_id is None:
            row.source_id = self.source_id
        if self.meter is not None:
            self.meter.add(row.model, row.prompt_tokens, row.completion_tokens)
        with self._lock:
            self.rows.append(row)

    def drain(self) -> list[LLMCall]:
        with self._lock:
            rows, self.rows = self.rows, []
        return rows


class Cancelled(Exception):
    """사용자가 처리를 취소했다(status=cancelled). 이미 기록한 부분 결과는 남는다."""


# =====================================================================================
# 1) 구조 파싱 (LLM 없음)
# =====================================================================================

def prepare_document(source_id: UUID, *, db: Session | None = None, force_continue: bool = False) -> str:
    """구조 스켈레톤 + 과금 전 추정. 반환: 다음 상태("awaiting_confirmation" | "indexing" | "failed").

    force_continue=True면 확인 없이 진행한다(테스트·시드·재개). 스캔본 경고와 상한 초과는 그래도 기록한다.
    """
    owns_db = db is None
    db = db or SessionLocal()
    settings = get_settings()
    try:
        source = db.get(SourceDocument, source_id)
        if source is None:
            raise ValueError(f"source_document not found: {source_id}")
        try:
            parsed = parse_source_detailed(Path(source.storage_path).read_bytes(), source.file_type,
                                           _page_texts(db, source.id))
            pages = summarize_pages(list(parsed.page_diagnoses)) if parsed.page_diagnoses else None
            if sum(ch.isalpha() for ch in parsed.text) < MIN_EXTRACTED_LETTERS and not (
                    pages and pages["vision"] and settings.vision_route()):
                # 스캔본·이미지 위주 PDF인데 쪽 비전 전사를 못 쓰는 설정(온프레미스에 vision 주소 없음 등) — 실패로 남긴다
                raise ValueError(
                    "문서에서 텍스트를 거의 추출하지 못했습니다 — 스캔본·이미지 위주 PDF는 쪽 비전 읽기가 켜진 설정에서만 처리합니다"
                )
        except Exception as exc:  # noqa: BLE001 — 파서마다 던지는 예외가 제각각이라 전부 실패 사유로 남긴다
            source.status, source.error = "failed", str(exc)[:500]
            db.commit()
            return "failed"

        # 참고문헌·감사의 글 등은 분해·개념 추출에서 뺀다(원문·쪽 경계는 그대로 — 원문 뷰어). N1
        body_text, excluded = strip_back_matter(parsed.text)
        body_text, outline_stats = restore_structure(body_text)   # 본문 목차 → 제목, 잡음 제목 내리기(S0)
        sections = build_sections(body_text)
        chunks = split_markdown(body_text)
        _persist_sections(db, source, sections, heading_pages(parsed.text, parsed.page_spans))
        source.lang = detect_language(parsed.text)
        source.page_count = len(parsed.page_letters) if parsed.page_letters is not None else None
        if source.profile_source != "user":          # 사용자가 고른 유형은 덮어쓰지 않는다
            prof = classify_profile(body_text)
            source.profile, source.profile_confidence, source.profile_source = prof.profile, prof.confidence, "auto"
            source.profile_signals = {**prof.signals, "secondary": prof.secondary}

        density = text_density(parsed.page_letters) if parsed.page_letters is not None else None
        warning = "scanned_suspect" if density is not None and density.looks_scanned else None
        threshold = source.promotion_threshold or settings.promotion_threshold
        estimate = _estimate(db, source.user_id, body_text, sections, chunks, threshold, settings)
        _add_vision_estimate(estimate, pages, settings)
        _adjust_v2_estimate(estimate, settings, len(body_text))
        source.estimate = estimate
        # 저장하는 임계치는 설정값 또는 상한 때문에 올린 값뿐이다. 작은 코퍼스 보정(effective_threshold)은 게이트 시점에
        # 그때의 코퍼스 크기로 다시 계산한다 — 보정값을 저장하면 그 문서에 영구히 고정된다(1차 재실측 버그).
        source.promotion_threshold = estimate["raised_to"] or threshold
        source.warning = warning or (None if estimate["fits_cap"] else "over_cap")
        source.stage = "structure"
        source.progress = {
            **(source.progress or {}), "chunks_total": len(chunks), "sections_total": len(sections),
            "excluded_sections": excluded, "outline": outline_stats,
        }
        if pages:
            # 비전으로 다시 읽을 쪽 — 확인 뒤 비전 단계(_vision_stage)가 이 목록만 읽는다. 못 읽는 설정이면 route=None
            source.progress = {**source.progress, "pages": {**pages, "route": settings.vision_route()}}
        source.error = None
        needs_confirmation = settings.ingest_require_confirmation or warning is not None or not estimate["fits_cap"]
        source.status = "awaiting_confirmation" if needs_confirmation and not force_continue else "indexing"
        db.commit()
        return source.status
    finally:
        if owns_db:
            db.close()


def _persist_sections(
    db: Session, source: SourceDocument, sections: list[Section], pages: dict[str, int] | None = None,
) -> None:
    """목차를 document_sections로. 재실행(재개)해도 같은 결과 — 이미 있으면 건드리지 않는다."""
    exists = db.scalar(select(func.count()).select_from(DocumentSection).where(DocumentSection.source_id == source.id))
    if exists:
        return
    by_path: dict[tuple[str, ...], DocumentSection] = {}
    for s in sections:
        if not s.path:
            continue
        row = DocumentSection(
            user_id=source.user_id, source_id=source.id, title=s.title, level=s.level,
            order_in_source=s.order, path=list(s.path), page=(pages or {}).get(s.title),
            parent_id=by_path[s.path[:-1]].id if s.path[:-1] in by_path else None,
        )
        db.add(row)
        db.flush()
        by_path[s.path] = row


def _history(db: Session) -> tuple[dict[str, tuple[float, float]], float | None]:
    """llm_calls의 과거 처리 실측 평균(비용 추정) + 섹션당 원자문서 수. 기록이 없으면 기본값."""
    rows = db.execute(
        select(LLMCall.purpose, func.avg(LLMCall.prompt_tokens), func.avg(LLMCall.completion_tokens), func.count())
        .where(LLMCall.ok.is_(True), LLMCall.purpose.in_(("decompose", "relate", "generate_card")),
               LLMCall.prompt_tokens.is_not(None))
        .group_by(LLMCall.purpose)
    ).all()
    hist = {p: (float(i), float(o)) for p, i, o, n in rows if n >= 5}
    # 섹션당 원자문서 수 = 구조 우선 파이프라인으로 끝난 문서들의 (원자문서 수 / 섹션 수)
    done_sources = select(SourceDocument.id).where(SourceDocument.status == "ready", SourceDocument.stage == "done")
    atoms_done = db.scalar(select(func.count(AtomicDocument.id)).where(AtomicDocument.source_id.in_(done_sources))) or 0
    sections_done = db.scalar(select(func.count(DocumentSection.id)).where(DocumentSection.source_id.in_(done_sources))) or 0
    ratio = atoms_done / sections_done if sections_done >= 30 else None
    return hist, ratio


def _pseudo_atoms(text: str) -> list[AtomInput]:
    """추정용 가짜 원자문서 — 섹션 안 문단·문장을 CHARS_PER_ATOM 안팎으로 묶는다(실측 원자문서 1개 ≈ 190~430자)."""
    from app.core.chunking import _split_by_heading

    out: list[AtomInput] = []
    for path, body in _split_by_heading(text):
        buf = ""
        for piece in re.split(r"(?<=[.!?。다])\s+|\n+", body):
            piece = piece.strip()
            if not piece:
                continue
            buf = f"{buf} {piece}".strip()
            if len(buf) >= cost_core.CHARS_PER_ATOM:
                out.append(AtomInput(len(out), path[-1] if path else "", buf, path))
                buf = ""
        if len(buf) >= cost_core.CHARS_PER_ATOM // 3 or (buf and not out):
            out.append(AtomInput(len(out), path[-1] if path else "", buf, path))
    return out


def _estimate(
    db: Session, user_id: UUID, text: str, sections: list[Section], chunks: list[Chunk], threshold: int, settings,
) -> dict:
    """과금 전 추정. 원자문서는 아직 없으므로 본문을 원자문서 크기(cost_core.CHARS_PER_ATOM)로 잘라 대용으로 쓴다.

    2026-10-07 수정: 이전에는 "섹션 수 × 섹션당 원자문서"로 셌다 — 목차·제목이 없는 조밀한 문서는 섹션이 1개라
    원자문서를 2개로 추정했고(실제 148~422개) 비용이 3.8배 낮게 나왔다. 글자 수 기반이면 제목 유무와 무관하다.
    """
    pseudo = _pseudo_atoms(text)
    est_atoms = max(1, len(pseudo))
    existing_atoms = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.user_id == user_id)) or 0
    threshold = effective_threshold(threshold, existing_atoms + est_atoms)
    cands = collect_candidates(pseudo, [s.title for s in sections if s.title])
    curve = outcome_curve(cands, range(threshold, threshold + THRESHOLD_SPAN), len(pseudo), title_key_sets(pseudo))
    history, _ = _history(db)
    unit = cost_core.unit_costs(settings.llm_model_bulk, settings.embedding_model, history, settings.llm_prices())
    plan = cost_core.fit_to_cap(len(chunks), est_atoms, curve, unit, threshold, settings.ingest_cost_cap_usd)
    return {
        **plan.as_dict(), "cap_usd": settings.ingest_cost_cap_usd, "basis": "history" if history else "default",
        "raised_to": plan.threshold if plan.raised_from is not None else None,
    }


def _add_vision_estimate(estimate: dict, pages: dict | None, settings) -> None:
    """쪽 비전 전사 비용을 추정에 더한다 — 표시된 쪽 수 × 쪽당 단가(로컬·mock 주소면 단가표가 0원)."""
    n = len(pages["vision"]) if pages and settings.vision_route() else 0
    estimate["vision_pages"] = n
    if not n:
        return
    usd = n * cost_core.call_cost(cost_core.DEFAULT_TOKENS["vision_page"], settings.llm_model_vision, settings.llm_prices())
    estimate["breakdown"] = {**estimate.get("breakdown", {}), "vision": round(usd, 4)}
    estimate["usd"] = round(estimate["usd"] + usd, 4)
    estimate["fits_cap"] = estimate["usd"] <= estimate["cap_usd"]


def _adjust_v2_estimate(estimate: dict, settings, body_chars: int = 0) -> None:
    """문서 처리 v2 단계의 비용: 원문 구간 원자문서면 분해 호출이 없고(0원), 문서 프로필은 judge 1회."""
    bd = dict(estimate.get("breakdown", {}))
    if settings.ingest_atomize == "spans" and bd.get("decompose"):
        estimate["usd"] = round(estimate["usd"] - bd["decompose"], 4)
        bd["decompose"] = 0.0
    judge = (settings.llm_model_judge, settings.llm_prices())
    if settings.ingest_doc_profile:
        bd["profile"] = round(cost_core.call_cost(cost_core.DEFAULT_TOKENS["doc_profile"], *judge), 4)
        estimate["usd"] = round(estimate["usd"] + bd["profile"], 4)
    if settings.skeleton_stage and settings.ingest_concepts == "map" and body_chars:
        # 개념 지도 맵-리듀스 + 관계 1회(judge) — 원문 전문을 한 번 읽는다(core/concept_map.estimate_tokens)
        tokens = concept_map_tokens(body_chars)
        bd["concepts"] = round(cost_core.call_cost(tokens, *judge)
                               + cost_core.call_cost(cost_core.DEFAULT_TOKENS["skeleton_relations"], *judge), 4)
        estimate["usd"] = round(estimate["usd"] + bd["concepts"], 4)
    estimate["breakdown"] = bd
    estimate["fits_cap"] = estimate["cap_usd"] is None or estimate["usd"] <= estimate["cap_usd"]


def _page_texts(db: Session, source_id: UUID) -> dict[int, str]:
    """비전 전사가 끝난 쪽 {쪽: 마크다운} — 파서가 그 쪽은 추출 글자 대신 이것을 쓴다."""
    return {p: t for p, t in db.execute(
        select(DocumentPage.page, DocumentPage.text_md).where(DocumentPage.source_id == source_id))}


# =====================================================================================
# 2) 심층 처리
# =====================================================================================

@dataclass
class _AtomRow:
    id: UUID
    index: int                      # 이 문서 안 순번(0..) — core 함수들의 원자문서 번호
    order: int
    title: str
    body: str
    path: tuple[str, ...]
    tags: tuple[str, ...]


def run_document(
    source_id: UUID,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    concurrency: int = INGEST_CONCURRENCY,
    vision_llm: LLMProvider | None = None,
    judge_llm: LLMProvider | None = None,
) -> IngestionSummary:
    """확인 뒤(또는 재개 시) 쪽 비전 전사 → 분해 → 승격 → 관계·카드. 각 단계는 멱등이다(끝난 쪽·청크·배치·카드는 건너뛴다)."""
    owns_db = db is None
    db = db or SessionLocal()
    # 호출부가 llm을 직접 줬으면(테스트·시드) 프로필도 그것으로 — 기본 judge(실제 과금 경로)로 새지 않게
    judge_llm = judge_llm or llm or default_llm_provider("judge")
    llm = llm or default_llm_provider("bulk")
    embedder = embedder or default_embedding_provider()
    source = db.get(SourceDocument, source_id)
    if source is None:
        raise ValueError(f"source_document not found: {source_id}")
    settings = get_settings()
    # 사용자가 상한 도달을 확인하고 계속하기로 했으면(cost_cap_confirmed) 이 문서는 상한 없이 끝까지 간다
    cap = None if source.warning == "cost_cap_confirmed" else settings.ingest_cost_cap_usd
    meter = CostMeter(cap, settings.llm_prices(), float((source.progress or {}).get("spent_usd", 0.0)))
    sink = _CallSink(meter, source_id)
    user_id = source.user_id
    try:
        source.status, source.error = "indexing", None
        db.commit()
        observed = observed_embedding_provider(sink, user_id, "ingestion", embedder)  # type: ignore[arg-type]

        _set_stage(db, source_id, "concepts")
        _vision_stage(db, source_id, user_id, vision_llm, sink)
        _profile_stage(db, source_id, user_id, judge_llm, sink)
        _decompose_all(db, source_id, user_id, llm, observed, sink, concurrency)
        atoms = _load_atoms(db, source_id)
        promoted, new_entities, merges = _gate(db, source_id, user_id, atoms, observed, sink)
        if promoted is None:  # 상한 초과 — 재확인 대기
            return _summary(db, source_id, len(atoms), 0, 0, failed=False)

        _set_stage(db, source_id, "relations")
        use_skeleton = _skeleton_enabled(settings, judge_llm)
        _relations_and_cards(db, source_id, user_id, atoms, promoted, llm, embedder, sink, concurrency,
                             relations=not use_skeleton)
        if use_skeleton and not _structure_stage(db, source_id, judge_llm, embedder):
            # 골격 단계 실패 — 예전 방식(공출현 관계 판정)으로 관계를 만든다. 카드는 이미 끝나 건너뛴다
            _relations_and_cards(db, source_id, user_id, atoms, promoted, llm, embedder, sink, concurrency)

        _refresh_metrics(db, user_id)
        source = db.get(SourceDocument, source_id)
        db.refresh(source)
        _check_cancel(source)   # 골격·표현 단계(수 분) 동안 취소됐으면 'ready'로 덮어쓰지 않는다(코드 리뷰 2026-10-12)
        source.status, source.stage = "ready", "done"
        db.commit()
        return _summary(db, source_id, len(atoms), new_entities, merges)
    except Cancelled:
        db.rollback()
        _flush_calls(db, sink)
        db.commit()
        return _summary(db, source_id, None, 0, 0, failed=True, error="cancelled")
    except CostCapReached:
        # 끝난 청크·배치·카드는 이미 기록됐다. 사용자에게 알리고(awaiting_confirmation) 확인을 기다린다
        db.rollback()
        source = db.get(SourceDocument, source_id)
        source.status, source.warning = "awaiting_confirmation", "cost_cap_reached"
        _progress_update(source, spent_usd=round(meter.spent_usd, 6))
        _flush_calls(db, sink)
        db.commit()
        log.warning("cost cap reached for source %s: $%.4f >= $%s", source_id, meter.spent_usd, meter.cap_usd)
        return _summary(db, source_id, None, 0, 0, failed=False, error="cost_cap_reached")
    except Exception as exc:
        log.exception("ingestion failed for source %s", source_id)
        db.rollback()
        source = db.get(SourceDocument, source_id)
        source.status, source.error = "failed", str(exc)[:500]
        _flush_calls(db, sink)
        db.commit()
        return IngestionSummary(
            source_id=source_id, atomic_count=0, tag_count=0, entity_candidate_count=0,
            pending_merge_count=0, failed=True, error=str(exc)[:500],
        )
    finally:
        if owns_db:
            db.close()


def run_ingestion(
    source_id: UUID,
    *,
    db: Session | None = None,
    llm: LLMProvider | None = None,
    embedder: EmbeddingProvider | None = None,
    concurrency: int = INGEST_CONCURRENCY,
    mark_ready: bool = True,
) -> IngestionSummary:
    """확인 없이 끝까지 처리한다(테스트·시드·스크립트용). 업로드 경로는 pipeline.process_upload가 확인 단계를 둔다."""
    owns_db = db is None
    db = db or SessionLocal()
    try:
        state = prepare_document(source_id, db=db, force_continue=True)
        if state == "failed":
            source = db.get(SourceDocument, source_id)
            return IngestionSummary(
                source_id=source_id, atomic_count=0, tag_count=0, entity_candidate_count=0,
                pending_merge_count=0, failed=True, error=source.error,
            )
        return run_document(source_id, db=db, llm=llm, embedder=embedder, concurrency=concurrency)
    finally:
        if owns_db:
            db.close()


def _summary(db, source_id, atom_count, entities, merges, *, failed=False, error=None) -> IngestionSummary:
    if atom_count is None:
        atom_count = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source_id))
    tag_count = db.scalar(
        select(func.count()).select_from(AtomicDocumentTag)
        .join(AtomicDocument, AtomicDocument.id == AtomicDocumentTag.atomic_id)
        .where(AtomicDocument.source_id == source_id)
    ) or 0
    return IngestionSummary(
        source_id=source_id, atomic_count=atom_count, tag_count=tag_count,
        entity_candidate_count=entities, pending_merge_count=merges, failed=failed, error=error,
    )


def _set_stage(db: Session, source_id: UUID, stage: str) -> None:
    source = db.get(SourceDocument, source_id)
    db.refresh(source)   # expire_on_commit=False라 db.get은 캐시를 준다 — API가 커밋한 '취소'를 보려면 다시 읽어야 한다
    _check_cancel(source)
    source.stage = stage
    db.commit()


def _check_cancel(source: SourceDocument) -> None:
    if source.status == "cancelled":
        raise Cancelled()


def _flush_calls(db: Session, sink: _CallSink) -> None:
    for row in sink.drain():
        db.add(row)


def _spent(sink: _CallSink) -> dict:
    return {"spent_usd": round(sink.meter.spent_usd, 6)} if sink.meter is not None else {}


def _progress_update(source: SourceDocument, **changes) -> None:
    p = dict(source.progress or {})
    p.update(changes)
    source.progress = p  # JSONB는 새 객체를 대입해야 변경이 감지된다


# --- 0. 쪽 비전 전사 (쪽이 끝나는 대로 기록) ------------------------------------------

VISION_RENDER_BATCH = 8   # 한 번에 그려 두는 쪽 수 — 큰 문서에서 PNG를 전부 메모리에 들지 않게


def _vision_stage(db: Session, source_id: UUID, user_id: UUID, vision_llm: LLMProvider | None, sink: _CallSink) -> int:
    """쪽 진단이 고른 쪽만 그려 vision 역할로 다시 읽고 document_pages에 남긴다. 반환: 이번에 새로 읽은 쪽 수.

    이미 읽은 쪽은 다시 부르지 않는다(재개·재처리에도 과금 1회). 읽지 못한 쪽은 추출 글자로 남는다(문서를 멈추지 않는다).
    모델 서버에 닿지 못하면(일시적) 그 쪽을 끝난 것으로 적지 않고 문서를 멈춘다 — 재시도하면 그 쪽부터."""
    settings = get_settings()
    source = db.get(SourceDocument, source_id)
    info = (source.progress or {}).get("pages") or {}
    if source.file_type != "pdf" or not info.get("vision") or settings.vision_route() is None:
        return 0
    done = set(db.scalars(select(DocumentPage.page).where(DocumentPage.source_id == source_id)))
    todo = [p for p in info["vision"] if p not in done]
    if not todo:
        return 0
    llm = vision_llm or default_llm_provider("vision")
    content = Path(source.storage_path).read_bytes()
    parsed = parse_source_detailed(content, "pdf")
    extracted = {p: parsed.text[s:e] for p, s, e in parsed.page_spans}
    reasons = {d.page: d.reason for d in parsed.page_diagnoses}
    new = 0
    for k in range(0, len(todo), VISION_RENDER_BATCH):
        batch = todo[k:k + VISION_RENDER_BATCH]
        images = render_pages(content, batch)
        for p in batch:
            _check_cancel(db.get(SourceDocument, source_id))
            if p not in images:
                continue
            hint = extracted.get(p, "")
            result, error, latency_ms, transient = _call_llm(
                llm, PageTranscriptOut, system=VISION_SYSTEM_PROMPT,
                user=vision_build_user_prompt(p, reasons.get(p) or "vision", hint),
                images=[ImageInput(images[p])], check=lambda out, h=hint: transcript_problem(out, h),
            )
            sink.add(_llm_call_row(user_id, llm, "vision_page", result, error, latency_ms))
            if transient:
                _flush_calls(db, sink)
                db.commit()
                raise LLMTransportError(error or "transport error")
            if result is not None:
                db.add(DocumentPage(source_id=source_id, page=p, user_id=user_id, reason=reasons.get(p) or "vision",
                                    text_md=result.parsed.text_md, figures=[f.model_dump() for f in result.parsed.figures],
                                    model=getattr(llm, "model", "unknown")))
                new += 1
            _flush_calls(db, sink)
            source = db.get(SourceDocument, source_id)
            _progress_update(source, pages_done=len(done) + new, **_spent(sink))
            db.commit()
    if new and not db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.source_id == source_id)):
        _rebuild_sections(db, db.get(SourceDocument, source_id))
    return new


def _rebuild_sections(db: Session, source: SourceDocument) -> None:
    """전사로 본문이 바뀐 문서의 목차를 다시 만든다(원자문서가 아직 없을 때만 — 원자문서가 목차 행을 가리킨다)."""
    db.execute(delete(DocumentSection).where(DocumentSection.source_id == source.id))
    parsed = parse_source_detailed(Path(source.storage_path).read_bytes(), source.file_type, _page_texts(db, source.id))
    body_text, _ = restore_structure(strip_back_matter(parsed.text)[0])
    _persist_sections(db, source, build_sections(body_text), heading_pages(parsed.text, parsed.page_spans))
    db.commit()


# --- 0'. 문서 프로필 (judge 1회) ----------------------------------------------------

def _profile_stage(db: Session, source_id: UUID, user_id: UUID, llm: LLMProvider, sink: _CallSink) -> None:
    """분야·수준·대상·가르치는 방식·용어집·학습 목표를 한 번 만든다(있으면 건너뛴다). 실패해도 문서를 멈추지 않는다 —
    프로필은 이후 프롬프트의 보조 맥락일 뿐이다(없으면 예전 프롬프트 그대로). 일시적 실패만 멈춘다(재시도하면 여기부터)."""
    source = db.get(SourceDocument, source_id)
    if not get_settings().ingest_doc_profile or source.doc_profile:
        return
    parsed = parse_source_detailed(Path(source.storage_path).read_bytes(), source.file_type, _page_texts(db, source_id))
    body = restore_structure(strip_back_matter(parsed.text)[0])[0]
    outline = list(db.scalars(select(DocumentSection.title).where(DocumentSection.source_id == source_id, DocumentSection.level <= 2)
                              .order_by(DocumentSection.order_in_source)))
    result, error, latency_ms, transient = _call_llm(
        llm, DocumentProfileOut, system=PROFILE_SYSTEM_PROMPT,
        user=profile_build_user_prompt(source.filename, outline, body, lang=source.lang),
        check=lambda out: profile_problem(out, body),
    )
    sink.add(_llm_call_row(user_id, llm, "doc_profile", result, error, latency_ms))
    _flush_calls(db, sink)
    if transient:
        db.commit()
        raise LLMTransportError(error or "transport error")
    if result is None:
        log.warning("doc profile failed for %s: %s", source_id, error)
    else:
        source.doc_profile = clean_profile(result.parsed)
    _progress_update(source, **_spent(sink))
    db.commit()


# --- a. 원자 분해 (청크가 끝나는 대로 기록) -------------------------------------------------------

def _decompose_all(
    db: Session, source_id: UUID, user_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider,
    sink: _CallSink, concurrency: int,
) -> None:
    source = db.get(SourceDocument, source_id)
    parsed = parse_source_detailed(Path(source.storage_path).read_bytes(), source.file_type, _page_texts(db, source_id))
    # prepare_document와 같은 규칙 — 청크 순서가 같아야 한다
    chunks = split_markdown(restore_structure(strip_back_matter(parsed.text)[0])[0])
    anchors = chunk_anchors(parsed.text, chunks, parsed.page_spans)  # 원문 쪽 — LLM 없음
    spans = get_settings().ingest_atomize == "spans"

    def anchor_for(chunk: Chunk, atom) -> tuple | None:
        rng = anchors.get(chunk.order)
        if rng is None:
            return None
        if spans:   # 본문이 원문 그대로 — 정확한 쪽 범위(여러 쪽에 걸치면 시작~끝)
            exact = exact_span_anchor(parsed.text, parsed.page_spans, atom.body_md,
                                      next((s for p, s, _ in parsed.page_spans if p == rng[0]), 0))
            if exact is not None:
                return exact
        return refine_to_page(parsed.text, parsed.page_spans, rng, set(tokens(f"{atom.title} {atom.body_md}")), tokens)
    done = set(source.progress.get("chunks_done", []))
    todo = [c for c in chunks if c.order not in done]
    _progress_update(source, chunks_total=len(chunks))
    db.commit()
    if not todo:
        return
    lang = source.lang
    section_ids = {
        tuple(r.path): r.id
        for r in db.scalars(select(DocumentSection).where(DocumentSection.source_id == source_id))
    }
    doc_brief = brief(source.doc_profile)

    def decompose(chunk: Chunk):
        if spans:   # 원문 구간 그대로 — LLM 호출 없음, 임베딩만
            atoms = [a for a, _, _ in split_spans(chunk.text, chunk.heading_path)]
            return chunk, atoms, embedder.embed([a.body_md for a in atoms]) if atoms else []
        result, error, latency_ms, transient = _call_llm(
            llm, AtomicDecomposeOut, system=DECOMPOSE_SYSTEM_PROMPT,
            user=decompose_build_user_prompt(chunk.text, chunk.heading_path, brief=doc_brief),
        )
        sink.add(_llm_call_row(user_id, llm, "decompose", result, error, latency_ms))
        if transient:   # 이 청크는 끝난 것으로 기록하지 않는다 — 문서를 멈추고, 재시도하면 이 청크부터
            raise LLMTransportError(error or "transport error")
        atoms = result.parsed.atoms if result is not None else []  # 실패한 청크는 건너뛴다(끝난 것으로 기록)
        vectors = embedder.embed([a.body_md for a in atoms]) if atoms else []  # 원자문서당 임베딩 1회(검색용 dense)
        return chunk, atoms, vectors

    stopping = False
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        pending: set[Future] = {pool.submit(decompose, c) for c in todo}
        try:
            while pending:
                finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                for fut in finished:
                    chunk, atoms, vectors = fut.result()
                    source = db.get(SourceDocument, source_id)
                    db.refresh(source)
                    if source.status == "cancelled":
                        raise Cancelled()
                    _persist_chunk(db, source, chunk, atoms, vectors, lang, section_ids, sink, anchor_for)
                if not stopping and _over_cap(sink):
                    stopping, pending = True, _cancel_not_started(pending)
        except BaseException:
            # 예외(임베딩 오류·일시적 실패·취소)로 빠져나갈 때도 아직 시작 안 한 호출은 취소한다 — 안 하면 with 블록의
            # shutdown(wait=True)이 큐에 남은 청크를 전부 LLM에 보내 놓고 결과를 버린다(코드 리뷰 2026-10-12)
            _cancel_not_started(pending)
            raise
    if stopping:
        raise CostCapReached()


def _over_cap(sink: _CallSink) -> bool:
    return sink.meter is not None and sink.meter.exceeded


def _cancel_not_started(pending: set[Future]) -> set[Future]:
    """아직 시작 안 한 호출은 취소하고, 이미 요청이 나간 호출(과금됨)은 남겨 결과를 받아 기록한다."""
    return {f for f in pending if not f.cancel()}


def _persist_chunk(
    db, source, chunk: Chunk, atoms, vectors, lang, section_ids, sink: _CallSink, anchor_for=None,
) -> None:
    """청크 하나의 원자문서를 짧은 트랜잭션으로 기록 + 진행 표시. 사용자 잠금은 태그 check-then-insert 경쟁 방지용."""
    lock_user(db, source.user_id)
    prev = db.execute(
        select(AtomicDocument.title, AtomicDocument.body_md, AtomicDocument.dense)
        .where(AtomicDocument.source_id == source.id)
    ).all()
    for j, (atom, vector) in enumerate(zip(atoms, vectors, strict=True)):
        # 같은 문서 안에서 거의 같은 내용이 또 나오면 버린다 — 강의 슬라이드는 목차·요약 슬라이드를 반복한다(실측)
        if any(_is_repeat(atom.title, atom.body_md, vector, t, b, d) for t, b, d in prev):
            continue
        path = assign_section(atom.title, atom.body_md, chunk.sections or (chunk.heading_path,))
        row = AtomicDocument(
            user_id=source.user_id, source_id=source.id, title=atom.title, body_md=atom.body_md,
            order_in_source=chunk.order * ORDER_STRIDE + j, dense=vector,
            lang=detect_language(atom.body_md) or lang, section_id=section_ids.get(path),
            function_tag=atom.function_tag,
        )
        anchor = anchor_for(chunk, atom) if anchor_for else None
        if anchor:
            row.page_start, row.page_end, row.anchor_text = anchor
        db.add(row)
        db.flush()
        for tag_name in dict.fromkeys(t.strip() for t in atom.tag_candidates if t.strip()):
            tag = _get_or_create_tag(db, source.user_id, tag_name)
            db.add(AtomicDocumentTag(atomic_id=row.id, tag_id=tag.id, confidence=1.0, approved=False))
        prev.append((atom.title, atom.body_md, vector))
    done = sorted(set(source.progress.get("chunks_done", [])) | {chunk.order})
    _progress_update(source, chunks_done=done, **_spent(sink))
    _flush_calls(db, sink)
    db.commit()


def _is_repeat(title: str, body: str, vector, prev_title: str, prev_body: str, prev_vector) -> bool:
    """반복 슬라이드 판정 — 임베딩이 거의 같고(≥0.97) 제목이나 본문 텍스트도 같을 때만."""
    same_text = title.strip().lower() == prev_title.strip().lower() or " ".join(body.split()) == " ".join(prev_body.split())
    return same_text and prev_vector is not None and cosine_similarity(vector, list(prev_vector)) >= DUPLICATE_ATOM_SIMILARITY


def _load_atoms(db: Session, source_id: UUID) -> list[_AtomRow]:
    rows = db.execute(
        select(AtomicDocument.id, AtomicDocument.order_in_source, AtomicDocument.title, AtomicDocument.body_md,
               DocumentSection.path)
        .outerjoin(DocumentSection, DocumentSection.id == AtomicDocument.section_id)
        .where(AtomicDocument.source_id == source_id)
        .order_by(AtomicDocument.order_in_source)
    ).all()
    tags: dict[UUID, list[str]] = {}
    if rows:
        for atomic_id, name in db.execute(
            select(AtomicDocumentTag.atomic_id, Tag.name).join(Tag, Tag.id == AtomicDocumentTag.tag_id)
            .where(AtomicDocumentTag.atomic_id.in_([r.id for r in rows]))
        ).all():
            tags.setdefault(atomic_id, []).append(name)
    return [
        _AtomRow(r.id, i, r.order_in_source, r.title, r.body_md, tuple(r.path or ()), tuple(tags.get(r.id, ())))
        for i, r in enumerate(rows)
    ]


# --- b. 후보 집계 + 승격 게이트 (LLM 없음) --------------------------------------------------------

def _gate(
    db: Session, source_id: UUID, user_id: UUID, atoms: list[_AtomRow], embedder: EmbeddingProvider, sink: _CallSink,
) -> tuple[list[Promoted] | None, int, int]:
    """이 문서의 후보를 사용자 코퍼스 누적 집계(concept_candidates)에 합치고 게이트를 적용한다.

    반환 (이 문서에 나오는 승격 개념 — 원자문서 번호는 이 문서 기준, 새로 만든 엔티티 수, 새 병합 제안 수).
    상한 초과로 재확인이 필요하면 (None, 0, 0).
    """
    settings = get_settings()
    source = db.get(SourceDocument, source_id)
    headings = list(db.scalars(select(DocumentSection.title).where(DocumentSection.source_id == source_id)))
    inputs = [AtomInput(a.index, a.title, a.body, a.path, a.tags) for a in atoms]
    id_of = {a.index: a.id for a in atoms}

    lock_user(db, user_id)
    stored = {c.norm_key: c for c in db.scalars(
        select(ConceptCandidate).where(ConceptCandidate.user_id == user_id)
    )}
    # 수동 지정 용어는 통계 추출이 못 뽑아도 이 문서에서의 등장을 센다
    local = collect_candidates(inputs, headings, forced=[c.display for c in stored.values() if c.pinned])
    # 누적: 다른 문서에서 이미 센 원자문서 + 이 문서에서 찾은 원자문서
    merged: dict[str, Candidate] = {}
    this_doc_atoms = {a.id for a in atoms}
    # 지난 집계가 가리키는 원자문서 중 지금 남아 있는 것만 — 지운 자료의 원자문서가 남아 있으면 연결이 외래 키 위반으로 실패한다
    prior_all = {i for k in local if (pc := stored.get(k)) for i in (pc.atomic_ids or [])} - this_doc_atoms
    alive = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.id.in_(prior_all)))) if prior_all else set()
    for key, c in local.items():
        prior = stored.get(key)
        prior_ids = [i for i in (prior.atomic_ids if prior else []) if i not in this_doc_atoms and i in alive]
        ids = prior_ids + [id_of[i] for i in c.atom_indices]
        merged[key] = Candidate(key, prior.display if prior else c.display, ids, c.in_heading or bool(prior and prior.in_heading), c.origins)
    pinned = {k for k, c in stored.items() if c.pinned}
    total_atoms = db.scalar(select(func.count()).select_from(AtomicDocument).where(AtomicDocument.user_id == user_id)) or 0

    n_atoms = max(total_atoms, len(atoms))
    threshold = effective_threshold(
        source.promotion_threshold or settings.promotion_threshold or DEFAULT_PROMOTION_THRESHOLD, n_atoms,
    ) if source.estimate is None or not source.estimate.get("user_threshold") else source.promotion_threshold
    title_keys = title_key_sets([AtomInput(a.index, a.title, "", a.path) for a in atoms])

    def local_outcome(t: int) -> cost_core.GateOutcome:
        # 게이트는 누적 빈도로 판정하고, 비용은 이 문서에 나오는 승격 개념만큼 든다
        keys = {p.key for p in promote(merged, threshold=t, pinned=pinned, total_atoms=n_atoms)}
        here = [Promoted(k, local[k].display, tuple(local[k].atom_indices), "", local[k].doc_freq) for k in keys if k in local]
        return gate_outcome(here, title_keys)

    # 실제 원자문서 기준으로 비용을 다시 맞춘다 — 넘으면 임계치를 자동으로 올리고, 그래도 안 되면 재확인
    threshold = _fit_threshold(db, source, threshold, local_outcome, settings)
    if threshold is None:
        db.commit()
        return None, 0, 0

    promoted_all = promote(merged, threshold=threshold, pinned=pinned, total_atoms=max(total_atoms, len(atoms)))
    # 새로 승격되는 개념 이름은 문서당 한 번에 배치 임베딩한다(병합 후보 계산용). 원자문서별 호출이 아니다.
    existing = {e.norm_key: e for e in db.scalars(
        select(Entity).where(Entity.user_id == user_id, Entity.norm_key.in_([p.key for p in promoted_all]))
    )} if promoted_all else {}
    # 승인된 병합으로 흡수된 이름은 후보가 살아남은 엔티티를 가리킨다 — 이름(norm_key)으로만 찾으면 옛 이름으로 엔티티를 새로 만들어
    # 사용자가 승인한 병합이 다음 업로드에서 되돌아간다(코드 리뷰 2026-10-12)
    for p in promoted_all:
        row = stored.get(p.key)
        if p.key not in existing and row is not None and row.entity_id is not None:
            kept = db.get(Entity, row.entity_id)
            if kept is not None and kept.user_id == user_id:
                existing[p.key] = kept
    fresh = [p for p in promoted_all if p.key not in existing]
    vectors = dict(zip([p.key for p in fresh], embedder.embed([p.display for p in fresh]), strict=True)) if fresh else {}
    new_vectors: list[EntityVector] = []
    entity_of: dict[str, Entity] = dict(existing)
    for p in fresh:
        e = _find_entity_by_name(db, user_id, p.display)
        if e is None:
            e = Entity(user_id=user_id, name=p.display, entity_type="concept", dense=vectors[p.key],
                       lang=detect_language(p.display), norm_key=p.key)
            db.add(e)
            db.flush()
            new_vectors.append(EntityVector(e.id, e.entity_type, e.dense))
        elif e.norm_key is None:
            e.norm_key = p.key
        entity_of[p.key] = e

    promoted_keys = {p.key: p for p in promoted_all}
    for key, c in merged.items():
        row = stored.get(key)
        if row is None:
            row = ConceptCandidate(user_id=user_id, norm_key=key, display=c.display)
            db.add(row)
        row.atomic_ids = list(dict.fromkeys(c.atom_indices))
        row.in_heading = c.in_heading
        if key in promoted_keys:
            row.entity_id = entity_of[key].id
            row.promoted_reason = row.promoted_reason or promoted_keys[key].reason
        row.updated_at = func.now()
    db.flush()

    have = set(db.execute(
        select(Mention.atomic_id, Mention.entity_id).where(Mention.entity_id.in_([e.id for e in entity_of.values()]))
    ).all()) if entity_of else set()
    # 학습 구조(골격·표현 목록)가 반영된 다른 문서의 원자문서는 그 구조가 노드 연결을 관리한다 — 누적 승격이 거기에 다시 연결을
    # 붙이면 골격이 걷어 낸 노드가 되살아난다(코드 리뷰 2026-10-12). 이 문서 자신은 뒤의 구조 단계가 다시 정리한다.
    prior_atoms = {i for p in promoted_all for i in merged[p.key].atom_indices} - this_doc_atoms
    managed = set(db.scalars(
        select(AtomicDocument.id)
        .join(DocumentSkeleton, DocumentSkeleton.source_id == AtomicDocument.source_id)
        .where(AtomicDocument.id.in_(prior_atoms), DocumentSkeleton.applied_at.is_not(None))
    )) if prior_atoms else set()
    for p in promoted_all:
        eid = entity_of[p.key].id
        for atomic_id in dict.fromkeys(merged[p.key].atom_indices):
            if atomic_id in managed:
                continue
            if (atomic_id, eid) not in have:
                db.add(Mention(atomic_id=atomic_id, entity_id=eid, confidence=1.0))
                have.add((atomic_id, eid))

    merges = _generate_merge_candidates(db, user_id, new_vectors)
    local_promoted = [
        Promoted(p.key, entity_of[p.key].name, tuple(local[p.key].atom_indices), p.reason, p.doc_freq)
        for p in promoted_all if p.key in local
    ]
    _progress_update(source, concepts=len(local_promoted))
    source.promotion_threshold = threshold
    _flush_calls(db, sink)
    db.commit()
    _refresh_metrics(db, user_id)  # 개념 노드가 그래프에 먼저 나타난다(관계는 이어서 채워진다)
    return local_promoted, len(new_vectors), merges


def _fit_threshold(db, source, threshold: int, local_outcome, settings) -> int | None:
    cap = settings.ingest_cost_cap_usd
    if cap is None:
        return threshold
    history, _ = _history(db)
    unit = cost_core.unit_costs(settings.llm_model_bulk, settings.embedding_model, history, settings.llm_prices())
    curve = {t: local_outcome(t) for t in range(threshold, threshold + THRESHOLD_SPAN)}
    # 분해·임베딩은 이미 끝났다 — 남은 비용(관계·카드)만 상한에서 이미 쓴 추정분을 뺀 예산과 비교한다
    spent = (source.estimate or {}).get("breakdown", {})
    already = spent.get("decompose", 0.0) + spent.get("embed", 0.0)
    plan = cost_core.fit_to_cap(0, 0, curve, unit, threshold, max(0.0, cap - already))
    if plan.fits_cap or source.warning in ("over_cap_confirmed", "cost_cap_confirmed"):
        if plan.raised_from is not None:
            _progress_update(source, threshold_raised_from=plan.raised_from)
        source.estimate = {**(source.estimate or {}), "deep_stage": plan.as_dict()}
        return plan.threshold
    source.status, source.warning = "awaiting_confirmation", "over_cap"
    source.estimate = {**(source.estimate or {}), "deep_stage": plan.as_dict()}
    return None


def _find_entity_by_name(db: Session, user_id: UUID, name: str) -> Entity | None:
    return db.scalar(
        select(Entity).where(Entity.user_id == user_id, func.lower(Entity.name) == name.lower()).order_by(Entity.name).limit(1)
    )


def _get_or_create_tag(db: Session, user_id: UUID, name: str) -> Tag:
    tag = db.scalar(select(Tag).where(Tag.user_id == user_id, Tag.name == name))
    if tag is not None:
        return tag
    tag = Tag(user_id=user_id, name=name)
    db.add(tag)
    db.flush()
    return tag


def _generate_merge_candidates(db: Session, user_id: UUID, new_entities: list[EntityVector]) -> int:
    if not new_entities:
        return 0
    pool_rows = db.scalars(select(Entity).where(Entity.user_id == user_id)).all()
    pool = [EntityVector(r.id, r.entity_type, r.dense) for r in pool_rows if r.dense is not None]
    created = 0
    for c in find_merge_candidates(new_entities, pool):
        exists = db.scalar(
            select(MergeSuggestion).where(
                MergeSuggestion.user_id == user_id,
                (
                    ((MergeSuggestion.entity_a == c.entity_a) & (MergeSuggestion.entity_b == c.entity_b))
                    | ((MergeSuggestion.entity_a == c.entity_b) & (MergeSuggestion.entity_b == c.entity_a))
                ),
            )
        )
        if exists is not None:
            continue
        db.add(MergeSuggestion(user_id=user_id, entity_a=c.entity_a, entity_b=c.entity_b, similarity=c.similarity))
        created += 1
    return created


# --- c. 관계 판정 + 카드 (승격 개념에만, 끝나는 대로 기록) -------------------------------------------

def _relations_and_cards(
    db: Session, source_id: UUID, user_id: UUID, atoms: list[_AtomRow], promoted: list[Promoted],
    llm: LLMProvider, embedder: EmbeddingProvider, sink: _CallSink, concurrency: int, *, relations: bool = True,
) -> None:
    """relations=False면 공출현 관계 판정을 건너뛰고 카드만 — 학습 골격이 관계를 대신 만든다."""
    source = db.get(SourceDocument, source_id)
    names = {p.key: p.display for p in promoted}
    entity_ids = {
        e.norm_key: e.id for e in db.scalars(
            select(Entity).where(Entity.user_id == user_id, Entity.norm_key.in_(list(names)))
        )
    } if names else {}
    occurrences = [ConceptOccurrence(p.key, p.display, tuple(sorted(p.atom_indices))) for p in promoted]
    pairs = cooccurring_pairs(occurrences)
    batches = make_batches(pairs, {a.index: len(a.body) for a in atoms}) if relations else []
    placements = _placements(atoms, promoted, db, source_id)
    texts = {a.index: (a.title, a.body) for a in atoms}
    atom_id = {a.index: a.id for a in atoms}

    inputs = [AtomInput(a.index, a.title, "", a.path) for a in atoms]
    targets = card_targets(promoted, title_key_sets(inputs))
    with_cards = set(db.scalars(select(Card.atomic_id).where(Card.atomic_id.in_([atom_id[i] for i in targets])))) if targets else set()
    card_todo = [atom_id[i] for i in sorted(targets) if atom_id[i] not in with_cards]
    done_batches = set(source.progress.get("relation_batches_done_ids", []))
    _progress_update(
        source, relation_batches_total=len(batches), relation_batches_done=len(done_batches),
        cards_total=len(targets), cards_done=len(targets) - len(card_todo),
    )
    db.commit()

    def judge(n: int, batch: Batch):
        result, error, latency_ms, transient = _call_llm(
            llm, RelationBatchOut, system=RELATE_SYSTEM_PROMPT, user=relate_build_user_prompt(batch, names, texts),
        )
        sink.add(_llm_call_row(user_id, llm, "relate", result, error, latency_ms))
        if transient:
            raise LLMTransportError(error or "transport error")
        return "relate", n, batch, (result.parsed if result is not None else None)

    def card(aid: UUID):
        try:
            qa.generate_cards_for_atomic(aid, user_id, llm=llm, embedder=embedder, meter=sink.meter)
        except Exception:  # 카드 1장 실패가 문서 전체를 막으면 안 된다
            log.exception("card generation failed for atomic %s", aid)
        return "card", aid, None, None

    last_refresh = time.monotonic()
    stopping = False
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        pending: set[Future] = {pool.submit(judge, n, b) for n, b in enumerate(batches) if n not in done_batches}
        pending |= {pool.submit(card, aid) for aid in card_todo}
        try:
            while pending:
                finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                source = db.get(SourceDocument, source_id)
                db.refresh(source)
                if source.status == "cancelled":
                    for f in pending:
                        f.cancel()
                    raise Cancelled()
                for fut in finished:
                    kind, n, batch, parsed = fut.result()
                    if kind == "relate":
                        lock_user(db, user_id)
                        _persist_judgements(db, user_id, batch, parsed, entity_ids, placements, atom_id)
                        ids = sorted(set(source.progress.get("relation_batches_done_ids", [])) | {n})
                        _progress_update(source, relation_batches_done_ids=ids, relation_batches_done=len(ids))
                    else:
                        _progress_update(source, cards_done=int(source.progress.get("cards_done", 0)) + 1)
                _progress_update(source, **_spent(sink))
                _flush_calls(db, sink)
                db.commit()
                if time.monotonic() - last_refresh >= METRICS_REFRESH_SEC:
                    _refresh_metrics(db, user_id)
                    last_refresh = time.monotonic()
                if not stopping and _over_cap(sink):
                    stopping, pending = True, _cancel_not_started(pending)
        except BaseException:
            _cancel_not_started(pending)   # 예외로 빠질 때도 시작 안 한 호출은 보내지 않는다(분해 단계와 같은 이유)
            raise
    if stopping:
        _refresh_metrics(db, user_id)  # 끝난 관계까지는 그래프에 보이게
        raise CostCapReached()


def _skeleton_enabled(settings, llm: LLMProvider) -> bool:
    """골격(개념 지도) 단계를 돌리는가. 규칙 기반 mock(HeuristicMock)은 맵-리듀스 경로의 응답 규칙이 있어 키 없이 돈다.
    캔드 응답만 있는 mock(테스트)은 골격 응답이 없으니 돌리지 않는다."""
    if not getattr(settings, "skeleton_stage", False):
        return False
    if isinstance(llm, HeuristicMockLLMProvider):
        return settings.ingest_concepts == "map"
    return not settings.mock_mode and not isinstance(llm, MockLLMProvider)


def _structure_stage(db: Session, source_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider) -> bool:
    """학습 구조 단계 — 자료 유형 라우터(core/workflows, 코드)가 워크플로를 고른다.
    concepts → 개념 골격, expressions → 언어 습득형(표현·문형). 고른 워크플로는 progress.workflow에 남는다."""
    source = db.get(SourceDocument, source_id)
    reviewed = db.get(DocumentSkeleton, source_id)
    if reviewed is not None and reviewed.reviewed_at is not None and reviewed.mode == "concepts":
        # 사람이 고친 골격(개념 검수) — 다시 뽑지 않고 고친 그대로 다시 반영한다(유형이 바뀌었어도 덮지 않는다)
        _progress_update(source, workflow="concepts")
        db.commit()
        return _skeleton_stage(db, source_id, llm, embedder)
    wf = route_workflow(source.profile)
    _progress_update(source, workflow=wf)
    db.commit()
    if wf == "expressions":
        return _expressions_stage(db, source_id, llm)
    return _skeleton_stage(db, source_id, llm, embedder)


def _expressions_stage(db: Session, source_id: UUID, llm: LLMProvider) -> bool:
    """언어 습득형 워크플로: L1 표현·문형(에이전트) → L2 원문 대조 검증(도구) → 반영(그래프 노드 없음).
    실패하면 False — 호출자가 예전 방식(공출현 관계)으로 되돌아간다(문서 처리 자체는 실패시키지 않는다)."""
    from app.agents import expressions as expressions_agent

    source = db.get(SourceDocument, source_id)
    _progress_update(source, skeleton="running")
    db.commit()
    try:
        sk = expressions_agent.extract(db, source_id, llm=llm)
        result = expressions_agent.apply(db, sk)
        source = db.get(SourceDocument, source_id)
        _progress_update(source, skeleton="done", expressions=result["expressions"])
        db.commit()
        return True
    except Exception:
        log.exception("expressions stage failed for source %s — falling back to co-occurrence relations", source_id)
        db.rollback()
        source = db.get(SourceDocument, source_id)
        _progress_update(source, skeleton="failed")
        db.commit()
        return False


def _skeleton_stage(db: Session, source_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider) -> bool:
    """학습 골격 추출·반영. 관계 단계만 사고 모드를 켠다(로컬 사고 모델 — 유형 오류·허브가 줄었다, 2026-10-09 실측).
    실패하면 False(호출자가 R2로 되돌아간다) — 문서 처리 자체를 실패로 만들지 않는다."""
    # 순환 import 방지(skeleton → metrics → …)
    from app.agents import skeleton as skeleton_agent

    rel_llm = llm
    if isinstance(llm, OpenRouterClient) and not llm.is_openrouter and llm.reasoning_effort:
        rel_llm = dataclasses.replace(llm, reasoning_effort="")
    source = db.get(SourceDocument, source_id)
    _progress_update(source, skeleton="running")
    db.commit()
    try:
        sk = skeleton_agent.extract(db, source_id, llm=llm, rel_llm=rel_llm, embedder=embedder)
        result = skeleton_agent.apply(db, sk, embedder=embedder)
        source = db.get(SourceDocument, source_id)
        _progress_update(source, skeleton="done", skeleton_edges=result["edges"])
        db.commit()
        return True
    except Exception:  # 골격이 실패해도 문서는 예전 방식으로 끝까지 간다
        log.exception("skeleton stage failed for source %s — falling back to co-occurrence relations", source_id)
        db.rollback()
        source = db.get(SourceDocument, source_id)
        _progress_update(source, skeleton="failed")
        db.commit()
        return False


def _placements(atoms: list[_AtomRow], promoted: list[Promoted], db: Session, source_id: UUID) -> dict[str, Placement]:
    sections = db.execute(select(DocumentSection.path).where(DocumentSection.source_id == source_id)).all()
    heading_keys = [(tuple(p), ngram_keys(tokens(p[-1]), MAX_TERM_WORDS)) for (p,) in sections if p]
    by_index = {a.index: a for a in atoms}
    out: dict[str, Placement] = {}
    for p in promoted:
        hp = tuple(path for path, keys in heading_keys if p.key in keys)
        ap = tuple(by_index[i].path for i in p.atom_indices if i in by_index and by_index[i].path)
        out[p.key] = Placement(hp, ap)
    return out


def _persist_judgements(
    db: Session, user_id: UUID, batch: Batch, parsed: RelationBatchOut | None,
    entity_ids: dict[str, UUID], placements: dict[str, Placement], atom_id: dict[int, UUID],
) -> None:
    if parsed is None:
        return
    seen: set[tuple] = set()
    for j in parsed.judgements:
        if j.predicate == "NONE" or not (0 <= j.pair < len(batch.pairs)):
            continue
        pair = batch.pairs[j.pair]
        subj, obj = orient(pair, j.predicate, j.subject == "A")
        check = None
        if j.predicate == "PART_OF":
            check = check_part_of(placements.get(subj, Placement((), ())), placements.get(obj, Placement((), ())))
            if check == "flipped":  # 목차가 반대 방향을 명시한다 — 결정적으로 뒤집는다(방향 반전 버그)
                subj, obj = obj, subj
        s_id, o_id = entity_ids.get(subj), entity_ids.get(obj)
        if s_id is None or o_id is None or s_id == o_id:
            continue
        key = (s_id, o_id, j.predicate)
        if key in seen:
            continue
        seen.add(key)
        evidence = j.evidence if j.evidence in pair.evidence else pair.evidence[0]
        exists = db.scalar(select(Relation).where(
            Relation.subject_id == s_id, Relation.object_id == o_id, Relation.predicate == j.predicate,
        ))
        if exists is not None:
            continue
        db.add(Relation(
            user_id=user_id, subject_id=s_id, object_id=o_id, predicate=j.predicate,
            confidence=j.confidence, evidence_atomic_id=atom_id.get(evidence), direction_check=check,
        ))
    db.flush()


def _refresh_metrics(db: Session, user_id: UUID) -> None:
    try:
        metrics.recompute_node_metrics(db, user_id)
        db.commit()
    except Exception:
        db.rollback()
        log.exception("node_metrics recompute failed for user %s", user_id)


# --- 공통 ---------------------------------------------------------------------------------

def _call_llm(llm: LLMProvider, schema, *, system: str, user: str, **kw):
    """(결과 또는 None, 오류 메시지 또는 None, 지연시간ms, 일시적 실패인가)를 반환한다.
    일시적 실패(모델 서버에 닿지 못함·시간 초과)는 출력이 틀린 것과 다르다 — 호출부가 그 항목을 '끝남'으로 기록하지 않고 멈춘다
    (코드 리뷰 2026-10-12: Ollama가 잠깐 죽은 동안의 청크가 원자 0개로 '끝남' 처리되어 재개해도 다시 안 돌았다)."""
    t0 = time.monotonic()
    try:
        with llm_slot():
            result = llm.structured(schema, system=system, user=user, **kw)
        return result, None, int((time.monotonic() - t0) * 1000), False
    except StructuredOutputError as exc:
        return None, str(exc)[:500], int((time.monotonic() - t0) * 1000), isinstance(exc, LLMTransportError)


def _llm_call_row(
    user_id: UUID, llm: LLMProvider, purpose: str, result, error: str | None, latency_ms: int,
) -> LLMCall:
    """source_id는 _CallSink가 채운다(이 문서의 처리 중 호출)."""
    if result is not None:
        return llm_call_row(
            user_id=user_id, agent="ingestion", purpose=purpose,
            model=getattr(llm, "model", "unknown"),
            usage=result.usage,
            latency_ms=latency_ms, attempts=result.attempts, ok=True,
        )
    return llm_call_row(
        user_id=user_id, agent="ingestion", purpose=purpose,
        model=getattr(llm, "model", "unknown"),
        latency_ms=latency_ms, attempts=0, ok=False, error=error,
    )



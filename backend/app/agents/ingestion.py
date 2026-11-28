"""인제스천 런타임 에이전트 — 구조 우선 + 개념 지도 + 지도 기준 카드.

계약(5.2): 원문을 호출자에게 반환하지 않는다. 요약 통계만 돌려준다.

단계(문서 상태 status=indexing일 때 stage로 세분화 — UI "구조 확인됨 → 원문 나누는 중 → 개념 지도·카드 만드는 중"):
  1) prepare_document — 구조 파싱(LLM 없음, 수 초): 파싱 → 스캔본 밀도 검사 → 언어감지 → 목차(document_sections)
     → 청킹 → 과금 전 비용 추정. 확인이 필요하면 awaiting_confirmation에서 멈춘다(사용자가 계속/취소).
  2) run_document —
     a. 원문 나누기(stage=concepts): 쪽 비전 전사 → 문서 프로필 → 원자문서(원문 구간) + 임베딩. **청크가 끝나는 대로**
        짧은 트랜잭션으로 기록한다 — 검색(QA)에는 바로 나타나고, 재시작하면 끝난 청크는 건너뛴다.
     b. 후보 집계(LLM 없음): 통계 키프레이즈 + 분해 태그 → 표기 정규화 → concept_candidates(개념 검수의 '추가할 개념' 제안용).
        노드를 만들지 않는다 — 노드·간선은 개념 지도만 만든다(2026-11-16, 구형 승격 게이트 제거).
     c. 개념 지도·카드(stage=relations): 자료 유형에 맞는 학습 구조(개념 골격 또는 언어 표현) → 노드·간선 반영 →
        지도의 개념마다 근거 원자문서에 카드(core 2개·support 1개). 지도를 끝내 못 만들면 문서는 실패로 남고
        다시 처리하면 끝난 원자문서는 건너뛴다.
LLM/임베딩 프로바이더는 주입 가능하다 — 테스트는 mock으로 네트워크 없이 전체를 돈다.

엔티티 병합(merge_suggestions) 동일성 최종 판정은 여기서 하지 않는다 — 후보 생성(임베딩 유사도)까지만.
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

from app.agents import cards, metrics
from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    llm_call_row,
    llm_slot,
    lock_user,
    observed_embedding_provider,
)
from app.agents.usage import UsageLimitError
from app.config import get_settings
from app.core import concept_cards
from app.core import cost as cost_core
from app.core.anchoring import chunk_anchors, exact_span_anchor, heading_pages, refine_to_page
from app.core.backmatter import strip_back_matter
from app.core.candidates import AtomInput, collect_candidates
from app.core.chunking import Chunk, split_markdown
from app.core.concept_map import estimate_tokens as concept_map_tokens
from app.core.doc_profile import SYSTEM_PROMPT as PROFILE_SYSTEM_PROMPT
from app.core.doc_profile import DocumentProfileOut, profile_problem
from app.core.doc_profile import brief as doc_brief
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
from app.core.normalize import tokens
from app.core.outline import restore_structure
from app.core.page_diagnosis import summarize as summarize_pages
from app.core.page_render import render_pages
from app.core.parsing import parse_source_detailed
from app.core.profiles import classify as classify_profile
from app.core.providers import EmbeddingProvider
from app.core.resolve import EntityVector, cosine_similarity, find_merge_candidates
from app.core.spans import split_spans
from app.core.structure import Section, assign_section, build_sections, text_density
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
    ConceptExplanation,
    DocumentPage,
    DocumentSection,
    DocumentSkeleton,
    Entity,
    LLMCall,
    MergeSuggestion,
    SourceDocument,
    Tag,
    UserSettings,
)
from app.schemas import IngestionSummary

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
            source.profile_signals = {**prof.signals, "secondary": prof.secondary, "variant": prof.variant}

        density = text_density(parsed.page_letters) if parsed.page_letters is not None else None
        warning = "scanned_suspect" if density is not None and density.looks_scanned else None
        estimate = _estimate(db, body_text, chunks, settings)
        _add_vision_estimate(estimate, pages, settings)
        _adjust_v2_estimate(estimate, settings, len(body_text))
        source.estimate = estimate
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
        .where(LLMCall.ok.is_(True), LLMCall.purpose.in_(("concept_cards", "concept_explain")),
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


def _estimate(db: Session, text: str, chunks: list[Chunk], settings) -> dict:
    """과금 전 추정. 원자문서는 아직 없으므로 본문을 원자문서 크기(cost_core.CHARS_PER_ATOM)로 잘라 대용으로 쓴다.

    2026-10-07 수정: 이전에는 "섹션 수 × 섹션당 원자문서"로 셌다 — 목차·제목이 없는 조밀한 문서는 섹션이 1개라
    원자문서를 2개로 추정했고(실제 148~422개) 비용이 3.8배 낮게 나왔다. 글자 수 기반이면 제목 유무와 무관하다.
    """
    est_atoms = max(1, len(_pseudo_atoms(text)))
    history, _ = _history(db)
    unit = cost_core.unit_costs(settings.llm_model_bulk, settings.embedding_model, history, settings.llm_prices())
    plan = cost_core.plan(len(chunks), est_atoms, unit, settings.ingest_cost_cap_usd)
    return {**plan.as_dict(), "cap_usd": settings.ingest_cost_cap_usd, "basis": "history" if history else "default"}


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
    judge = (settings.llm_model_judge, settings.llm_prices())
    if settings.ingest_doc_profile:
        bd["profile"] = round(cost_core.call_cost(cost_core.DEFAULT_TOKENS["doc_profile"], *judge), 4)
        estimate["usd"] = round(estimate["usd"] + bd["profile"], 4)
    if settings.skeleton_stage and body_chars:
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
        _atomize_all(db, source_id, observed, sink, concurrency)
        atoms = _load_atoms(db, source_id)
        _collect_candidates(db, source_id, user_id, atoms)

        _set_stage(db, source_id, "relations")
        new_entities = merges = 0
        if _skeleton_enabled(settings, judge_llm):
            new_entities, merges = _map_stage(db, source_id, judge_llm, embedder)

        _refresh_metrics(db, user_id)
        source = db.get(SourceDocument, source_id)
        db.refresh(source)
        _check_cancel(source)   # 골격·표현 단계(수 분) 동안 취소됐으면 'ready'로 덮어쓰지 않는다(코드 리뷰 2026-10-12)
        source.status, source.stage = "ready", "done"
        _flush_calls(db, sink)
        db.commit()
        # 카드는 'ready' 뒤에(DECISIONS 0054) — 실패해도 문서는 ready로 남는다(카드 없는 개념은 지도에 그대로)
        try:
            _enrich_stage(db, source_id, user_id, llm, embedder, sink, concurrency)
        except Exception:
            log.exception("card stage failed for source %s", source_id)
            db.rollback()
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


# --- a. 원자문서 (원문 구간 그대로, 청크가 끝나는 대로 기록) ---------------------------------------------

def _atomize_all(db: Session, source_id: UUID, embedder: EmbeddingProvider, sink: _CallSink, concurrency: int) -> None:
    """청크 → 원문 구간 원자문서(LLM 없음) + 임베딩. 예전의 청크마다 LLM 분해(v1 방식)는 2026-11-16에 뺐다 —
    개념은 개념 지도가 원문 전문을 읽고 뽑으므로 분해 단계 LLM이 필요 없고, 원문 그대로라 쪽 범위도 정확하다."""
    source = db.get(SourceDocument, source_id)
    parsed = parse_source_detailed(Path(source.storage_path).read_bytes(), source.file_type, _page_texts(db, source_id))
    # prepare_document와 같은 규칙 — 청크 순서가 같아야 한다
    chunks = split_markdown(restore_structure(strip_back_matter(parsed.text)[0])[0])
    anchors = chunk_anchors(parsed.text, chunks, parsed.page_spans)  # 원문 쪽 — LLM 없음

    def anchor_for(chunk: Chunk, atom) -> tuple | None:
        rng = anchors.get(chunk.order)
        if rng is None:
            return None
        # 본문이 원문 그대로 — 정확한 쪽 범위(여러 쪽에 걸치면 시작~끝)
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
    def atomize(chunk: Chunk):
        atoms = [a for a, _, _ in split_spans(chunk.text, chunk.heading_path)]
        return chunk, atoms, embedder.embed([a.body_md for a in atoms]) if atoms else []

    stopping = False
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        pending: set[Future] = {pool.submit(atomize, c) for c in todo}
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


# --- b. 후보 집계 (LLM 없음) — 개념 검수의 '추가할 개념' 제안용 -------------------------------------------

def _collect_candidates(db: Session, source_id: UUID, user_id: UUID, atoms: list[_AtomRow]) -> None:
    """이 문서의 용어 후보를 사용자 누적 집계(concept_candidates)에 합친다 — 노드는 만들지 않는다.
    개념 검수에서 지도에 없는 자주 나온 용어를 '추가할 개념'으로 보여 줄 때 쓴다(agents/concept_review.suggestions).
    예전 승격 게이트(빈도로 노드를 먼저 만들고, 개념 지도가 곧 걷어 내던 것)는 2026-11-16에 뺐다."""
    headings = list(db.scalars(select(DocumentSection.title).where(DocumentSection.source_id == source_id)))
    lock_user(db, user_id)
    stored = {c.norm_key: c for c in db.scalars(select(ConceptCandidate).where(ConceptCandidate.user_id == user_id))}
    local = collect_candidates([AtomInput(a.index, a.title, a.body, a.path, a.tags) for a in atoms], headings)
    this_doc = {a.id for a in atoms}
    id_of = {a.index: a.id for a in atoms}
    # 지난 집계가 가리키는 원자문서 중 지금 남아 있는 것만 — 지운 자료의 원자문서를 계속 세지 않는다
    prior_all = {i for k in local if (pc := stored.get(k)) for i in (pc.atomic_ids or [])} - this_doc
    alive = set(db.scalars(select(AtomicDocument.id).where(AtomicDocument.id.in_(prior_all)))) if prior_all else set()
    for key, c in local.items():
        row = stored.get(key)
        if row is None:
            row = ConceptCandidate(user_id=user_id, norm_key=key, display=c.display)
            db.add(row)
        prior = [i for i in (row.atomic_ids or []) if i not in this_doc and i in alive]
        row.atomic_ids = list(dict.fromkeys(prior + [id_of[i] for i in c.atom_indices]))
        row.in_heading = c.in_heading or bool(row.in_heading)
        row.updated_at = func.now()
    db.commit()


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


# --- c. 카드 — 첫 처리('ready') 뒤 따로(DECISIONS 0054) -------------------------------------------------

MAX_EXPRESSION_CARDS = 80   # 언어 표현 자료 하나의 카드 상한(비용 상한)


def _expression_card_targets(db: Session, source_id: UUID) -> list[UUID]:
    """언어 표현 자료 → 카드를 만들 원자문서(표현마다 근거 1개). 얇은 원자문서(목차·제목)와 이미 고른 것과 거의 같은
    원자문서(반복 슬라이드)는 건너뛴다. 개념 지도 자료는 개념마다 카드를 만든다(agents/cards — 이 함수를 쓰지 않는다)."""
    sk = db.get(DocumentSkeleton, source_id)
    if sk is None or sk.applied_at is None or sk.mode != "expressions":
        return []
    bodies = {str(i): b for i, b in db.execute(
        select(AtomicDocument.id, AtomicDocument.body_md).where(AtomicDocument.source_id == source_id))}
    picked: list[str] = []
    for it in (it for t in sk.topics for it in t.get("items", [])):
        solid = [x for x in it.get("evidence_atomic_ids", []) if x in bodies and concept_cards.substance(bodies[x]) >= concept_cards.THIN_LETTERS]
        first = next((x for x in solid if x not in picked), None)
        if first is None or any(x in picked for x in solid[:1]):
            continue   # 근거가 얇거나, 다른 표현이 이미 고른 근거로 덮인다
        if concept_cards.is_near_duplicate(bodies[first], [bodies[x] for x in picked]):
            continue
        picked.append(first)
    return [UUID(x) for x in picked][:MAX_EXPRESSION_CARDS]


def _enrich_stage(db: Session, source_id: UUID, user_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider,
                  sink: _CallSink, concurrency: int) -> None:
    """첫 처리('ready') 뒤 카드를 채운다 — 사용자는 그동안 지도·원문·질문을 쓴다(첫 처리 시간·비용을 늘리지 않게).
    멱등: 카드가 이미 있는 개념(언어 표현은 원자문서)은 건너뛴다. 비용 상한에 닿으면 남은 호출을 보내지 않고 멈춘다(문서는 ready 그대로).
    진행은 progress.enrich(running|done|stopped)·cards_total·cards_done."""
    sk = db.get(DocumentSkeleton, source_id)
    if sk is None or sk.applied_at is None:
        return
    source = db.get(SourceDocument, source_id)
    atom_ids = list(db.scalars(select(AtomicDocument.id).where(AtomicDocument.source_id == source_id)))
    observed = observed_embedding_provider(sink, user_id, "cards", embedder, source_id=source_id)  # type: ignore[arg-type]
    if sk.mode == "expressions":
        targets = _expression_card_targets(db, source_id)
        have = set(db.scalars(select(Card.atomic_id).where(Card.atomic_id.in_(targets)))) if targets else set()
        todo: list = [a for a in targets if a not in have]
        total = len(targets)

        def work(aid: UUID):
            return cards.generate_expression_card(aid, user_id, llm=llm, embedder=embedder, meter=sink.meter)
    else:
        concepts = cards.concepts_for_source(db, source_id)
        have = set(db.scalars(select(Card.entity_id).where(Card.atomic_id.in_(atom_ids)))) if atom_ids else set()
        answers = list(db.scalars(select(Card.answer).where(Card.atomic_id.in_(atom_ids)))) if atom_ids else []
        todo = [c for c in concepts if c.entity_id not in have]
        total = len(concepts)
        lang, translate_to = cards.card_language(db, source_id)
        # 문서 요약 + 공부 방식별 문항 방식(11-28 A/B: 근거 대조 통과율 같음, 의도한 꼴 쪽으로 — eval/results/cardmode-*)
        profile = doc_brief(source.doc_profile) + concept_cards.mode_guide(source.profile)

        def work(c):
            return cards.draft_cards_for_concept(c, llm, observed, lang=lang, translate_to=translate_to, brief=profile)
    _progress_update(source, enrich="running", cards_total=total, cards_done=total - len(todo))
    db.commit()

    stopped = False
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = [pool.submit(work, x) for x in todo]     # 지도 순서대로 저장한다(중복 거름이 앞 개념을 남기게)
        try:
            for fut in futures:
                if stopped:
                    fut.cancel()
                    continue
                try:
                    out = fut.result()
                except Exception:  # 개념 하나의 실패가 나머지를 막으면 안 된다
                    log.exception("card generation failed for source %s", source_id)
                    out = None
                if isinstance(out, cards.ConceptCardsDraft) and not out.skipped:
                    res = out.result
                    sink.add(llm_call_row(
                        user_id=user_id, agent="cards", purpose="concept_cards", model=getattr(llm, "model", "unknown"),
                        usage=res.usage if res is not None else None, latency_ms=out.latency_ms,
                        attempts=res.attempts if res is not None else 0, ok=res is not None, error=out.error, source_id=source_id))
                    cards.save_concept_cards(db, user_id, out, answers, translate_to)
                source = db.get(SourceDocument, source_id)
                _progress_update(source, cards_done=int(source.progress.get("cards_done", 0)) + 1, **_spent(sink))
                _flush_calls(db, sink)
                db.commit()
                if _over_cap(sink):
                    stopped = True
                    log.warning("cost cap reached while making cards for %s — stopping", source_id)
        finally:
            for f in futures:
                f.cancel()
    _flush_calls(db, sink)
    db.commit()
    if sk.mode == "concepts" and not stopped:
        stopped = _explain_stage(db, source_id, user_id, llm, embedder, concurrency)
    source = db.get(SourceDocument, source_id)
    _progress_update(source, enrich="stopped" if stopped else "done", **_spent(sink))
    db.commit()


def _explain_stage(db: Session, source_id: UUID, user_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider,
                   concurrency: int) -> bool:
    """모든 개념의 쉬운 설명을 미리(DECISIONS 0054 — 개념당 약 $0.001, 처음 열 때 기다리지 않게). 화면 언어는 사용자 설정.
    근거가 얇은 개념은 만들지 않는다(카드와 같은 규칙). 이미 있는 설명은 건너뛴다. 사용량 한도에 닿으면 멈춘다 → True.
    explain.create가 자기 세션으로 기록하므로 스레드마다 세션을 따로 연다."""
    from app.agents import explain

    lang = db.scalar(select(UserSettings.ui_locale).where(UserSettings.user_id == user_id)) or "ko"
    have = set(db.scalars(select(ConceptExplanation.entity_id).where(ConceptExplanation.user_id == user_id,
                                                                     ConceptExplanation.lang == lang)))
    todo = [c.entity_id for c in cards.concepts_for_source(db, source_id)
            if c.entity_id not in have and not concept_cards.pick_evidence(c)[1]]
    source = db.get(SourceDocument, source_id)
    _progress_update(source, explain_total=len(todo), explain_done=0)
    db.commit()
    blocked = threading.Event()

    def one(entity_id: UUID) -> None:
        if blocked.is_set():
            return
        with SessionLocal() as s:
            try:
                explain.create(s, user_id, entity_id, lang, llm=llm, embedder=embedder)
            except UsageLimitError:
                blocked.set()
            except Exception:  # 설명 하나의 실패가 나머지를 막으면 안 된다 — 개념 패널을 열면 다시 만든다
                log.exception("explanation failed for entity %s", entity_id)

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        for _ in pool.map(one, todo):
            source = db.get(SourceDocument, source_id)
            _progress_update(source, explain_done=int(source.progress.get("explain_done", 0)) + 1)
            db.commit()
    return blocked.is_set()


def _skeleton_enabled(settings, llm: LLMProvider) -> bool:
    """골격(개념 지도) 단계를 돌리는가. 규칙 기반 mock(HeuristicMock)은 맵-리듀스 경로의 응답 규칙이 있어 키 없이 돈다.
    캔드 응답만 있는 mock(테스트)은 골격 응답이 없으니 돌리지 않는다."""
    if not getattr(settings, "skeleton_stage", False):
        return False
    if isinstance(llm, HeuristicMockLLMProvider):
        return True
    return not settings.mock_mode and not isinstance(llm, MockLLMProvider)


MAP_ATTEMPTS = 2   # 지도 단계는 한 번 다시 — 일시적 오류(망·429)로 문서 전체가 지도 없이 끝나지 않게


class MapFailed(RuntimeError):
    """개념 지도를 끝내 못 만들었다 — 문서는 실패로 남는다(원자문서는 남아 검색되고, 다시 처리하면 이어서 한다).
    예전에는 공출현 관계 판정으로 내려가 '완료'로 보였다(11-16 검토: 일시적 오류 한 번에 문서가 조용히 낮은 품질로 끝남)."""


def _map_stage(db: Session, source_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider) -> tuple[int, int]:
    """학습 구조(개념 지도·언어 표현)를 만들고 반영한다. 반환 (새 노드 수, 새 병합 제안 수). 끝내 실패하면 MapFailed."""
    for attempt in range(1, MAP_ATTEMPTS + 1):
        before = set(db.scalars(select(Entity.id).where(Entity.user_id == db.get(SourceDocument, source_id).user_id)))
        if _structure_stage(db, source_id, llm, embedder):
            src = db.get(SourceDocument, source_id)
            fresh = list(db.scalars(select(Entity).where(Entity.user_id == src.user_id, Entity.id.not_in(before),
                                                         Entity.dense.is_not(None))))
            merges = _generate_merge_candidates(db, src.user_id, [EntityVector(e.id, e.entity_type, e.dense) for e in fresh])
            db.commit()
            return len(fresh), merges
        log.warning("map stage attempt %d/%d failed for source %s", attempt, MAP_ATTEMPTS, source_id)
    raise MapFailed("개념 지도를 만들지 못했습니다 — 다시 처리하면 나눈 원문은 그대로 두고 지도부터 다시 만듭니다")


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
    실패하면 False — 호출자(_map_stage)가 한 번 다시 하고, 그래도 안 되면 문서를 실패로 남긴다."""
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
        log.exception("expressions stage failed for source %s", source_id)
        db.rollback()
        source = db.get(SourceDocument, source_id)
        _progress_update(source, skeleton="failed")
        db.commit()
        return False


def _skeleton_stage(db: Session, source_id: UUID, llm: LLMProvider, embedder: EmbeddingProvider) -> bool:
    """학습 골격 추출·반영. 관계 단계만 사고 모드를 켠다(로컬 사고 모델 — 유형 오류·허브가 줄었다, 2026-10-09 실측).
    실패하면 False — 호출자(_map_stage)가 한 번 다시 하고, 그래도 안 되면 문서를 실패로 남긴다."""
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
    except Exception:
        log.exception("skeleton stage failed for source %s", source_id)
        db.rollback()
        source = db.get(SourceDocument, source_id)
        _progress_update(source, skeleton="failed")
        db.commit()
        return False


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



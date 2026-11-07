"""agents/ 모듈 간 공유 헬퍼 — 설정에서 실제 프로바이더를 고른다(0020/0014).

밑줄 프리픽스는 "agents/ 안에서만 쓴다"는 뜻이다. API 계약이 아니다.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.cost import call_cost
from app.core.llm import LLMProvider, build_llm_provider
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.ocr import OCRProvider, build_ocr_provider
from app.core.providers import (
    EmbeddingProvider,
    RerankProvider,
    build_embedding_provider,
    build_rerank_provider,
)
from app.core.stt import STTProvider, build_stt_provider
from app.core.websearch import WebResult, WebSearchProvider, build_web_search_provider
from app.models import LLMCall

# LLM 역할(config.py 참조). 코드는 모델 이름이 아니라 역할로 고른다 —
# 판단(도구 선택·답 작성·문서 구조)은 상위 모델, 양이 많은 단순 작업은 저가 모델, 이미지는 멀티모달 모델.
# 예전에 이 구분 없이 사용자에게 보이는 답변까지 저가 모델로 만들던 회귀가 있었다(tests/test_shared_providers.py).
Role = Literal["judge", "bulk", "vision"]
_ROLE_FIELDS: dict[str, tuple[str, str]] = {
    "judge": ("llm_model_judge", "llm_base_url_judge"),
    "bulk": ("llm_model_bulk", "llm_base_url_bulk"),
    "vision": ("llm_model_vision", "llm_base_url_vision"),
}
# 로컬 서버는 첫 요청에 모델을 올리느라 수십 초~수 분 걸린다(Strata: 첫 로드 1~3분, 3만 토큰당 약 1분)
LOCAL_LLM_TIMEOUT = 600.0


def default_llm_provider(role: Role = "bulk") -> LLMProvider:
    """역할에 맞는 LLM. ollama_local/mock은 프로바이더 자체가 하나뿐이라 역할을 구분하지 않는다."""
    s = get_settings()
    model_field, base_field = _ROLE_FIELDS[role]
    model, base = getattr(s, model_field), getattr(s, base_field)
    # 온프레미스: 그 역할에 로컬 주소가 있으면 OpenAI 호환 로컬 서버로. mock 모드에서는 무시한다
    if base and s.llm_provider != "mock":
        return build_llm_provider(
            "openrouter", api_key=s.local_api_key, model=model,
            endpoint=f"{base.rstrip('/')}/chat/completions", timeout=LOCAL_LLM_TIMEOUT,
            reasoning_effort=s.local_reasoning_effort,
        )
    if s.llm_provider == "openrouter":
        return build_llm_provider("openrouter", api_key=s.openrouter_api_key, model=model,
                                  reasoning_effort=getattr(s, f"llm_reasoning_{role}"))
    if s.llm_provider == "ollama_local":
        return build_llm_provider("ollama_local", model=s.local_llm_model, base_url=s.ollama_base_url)
    # mock: 캔드 응답이 없으면 원문에서 규칙 기반으로 응답한다 — 키 없이 서버를 띄워 E2E로
    # 파이프라인 전체를 확인하는 용도(MOCK_MODE). 품질 검증에는 못 쓴다.
    return HeuristicMockLLMProvider()


def default_embedding_provider() -> EmbeddingProvider:
    s = get_settings()
    if s.embedding_provider == "mock":
        return build_embedding_provider("mock")
    if s.embedding_provider == "openrouter":
        return build_embedding_provider("openrouter", api_key=s.openrouter_api_key, model=s.embedding_model)
    if s.embedding_provider == "local":
        # OpenAI 호환 /v1/embeddings(Ollama·llama.cpp server·vLLM) — 같은 클라이언트에 주소만 바꾼다(차원 1024 검사 유지)
        return build_embedding_provider(
            "openrouter", api_key=s.local_api_key, model=s.embedding_model,
            base_url=s.embedding_base_url.rstrip("/"), timeout=300.0,
        )
    # ollama — 이전 경로. 원가 절감 재검토 시 EMBEDDING_PROVIDER=ollama로 되돌린다.
    return build_embedding_provider("ollama", base_url=s.ollama_base_url, model=s.embedding_model)


def default_rerank_provider() -> RerankProvider:
    s = get_settings()
    if s.rerank_provider == "openrouter":
        return build_rerank_provider("openrouter", api_key=s.openrouter_api_key, model=s.rerank_model)
    if s.rerank_provider == "llamacpp":
        return build_rerank_provider("llamacpp", base_url=s.llamacpp_base_url, model=s.rerank_model)
    return build_rerank_provider("none")


def default_web_search_provider() -> WebSearchProvider:
    s = get_settings()
    if s.web_search_provider == "openrouter":
        return build_web_search_provider("openrouter", api_key=s.openrouter_api_key, model=s.web_search_model or s.llm_model_bulk)
    return build_web_search_provider(s.web_search_provider)


def default_ocr_provider() -> OCRProvider:
    return build_ocr_provider(get_settings().ocr_provider)


def default_stt_provider() -> STTProvider:
    s = get_settings()
    if s.stt_provider == "openrouter":
        return build_stt_provider("openrouter", api_key=s.openrouter_api_key, model=s.stt_model)
    return build_stt_provider(s.stt_provider)


# --- 비용 계량(0.6): llm_calls 행은 전부 여기서 만든다 — 단가 계산을 한곳에 둔다 ---

def llm_call_row(
    *, user_id: UUID | None, agent: str, purpose: str, model: str,
    prompt_tokens: int | None = None, completion_tokens: int | None = None, usage=None,
    latency_ms: int | None = None, attempts: int = 1, ok: bool = True, error: str | None = None,
    source_id: UUID | None = None, run_id: UUID | None = None,
) -> LLMCall:
    """llm_calls 한 행. cost_usd는 기록 시점 단가(Settings.llm_prices — 로컬 서버로 가는 역할은 0원)로 계산한다.
    토큰을 모르면(실패·재랭커·웹 검색) 비용도 비운다 — 0으로 적으면 '공짜였다'로 읽힌다.
    usage(core.llm.Usage)를 넘기면 토큰 세 가지(입력·출력·사고)를 거기서 읽는다."""
    reasoning = None
    if usage is not None:
        prompt_tokens, completion_tokens = usage.prompt_tokens, usage.completion_tokens
        reasoning = getattr(usage, "reasoning_tokens", 0) or None
    cost = None
    if prompt_tokens is not None or completion_tokens is not None:
        cost = round(call_cost((prompt_tokens or 0, completion_tokens or 0), model, get_settings().llm_prices()), 6)
    return LLMCall(
        user_id=user_id, agent=agent, purpose=purpose, model=model, prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens, reasoning_tokens=reasoning, latency_ms=latency_ms, attempts=attempts,
        ok=ok, error=error, cost_usd=cost, source_id=source_id, run_id=run_id,
    )


# --- 관측성: 임베딩·재랭킹 호출도 llm_calls에 적재한다 ---
# 이제 임베딩 호출도 전부 유료(OpenRouter 과금)라 로컬 무료 경로가 사라졌다 — 비용 대시보드가
# 처음부터 전체 그림을 봐야 한다. core/providers.py는 DB를 모르므로(계층 규칙), 여기 agents/
# 계층에서 얇게 감싼다 — EmbeddingProvider/RerankProvider 프로토콜은 바뀌지 않는다(구조적 타이핑).


@dataclass
class _ObservedEmbedding:
    inner: EmbeddingProvider
    db: Session
    user_id: UUID | None
    agent: str
    source_id: UUID | None = None
    run_id: UUID | None = None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        t0 = time.monotonic()
        tokens = None
        try:
            # 공급자가 토큰 수를 알려 주면(OpenRouter usage) 그것으로 비용을 낸다. 모르는 구현은 embed()만 있다
            if hasattr(self.inner, "embed_with_usage"):
                vectors, tokens = self.inner.embed_with_usage(texts)
            else:
                vectors = self.inner.embed(texts)
        except Exception as exc:
            self._log(t0, ok=False, error=str(exc)[:500])
            raise
        self._log(t0, ok=True, tokens=tokens)
        return vectors

    def _log(self, t0: float, *, ok: bool, error: str | None = None, tokens: int | None = None) -> None:
        self.db.add(llm_call_row(
            user_id=self.user_id, agent=self.agent, purpose="embed",
            model=getattr(self.inner, "model", "unknown"), prompt_tokens=tokens,
            latency_ms=int((time.monotonic() - t0) * 1000), attempts=1 if ok else 0,
            ok=ok, error=error, source_id=self.source_id, run_id=self.run_id,
        ))


@dataclass
class _ObservedRerank:
    inner: RerankProvider
    db: Session
    user_id: UUID | None
    agent: str

    def rerank(self, query: str, documents: Sequence[str], top_n: int) -> list[tuple[int, float]]:
        if not documents:
            return []
        t0 = time.monotonic()
        try:
            pairs = self.inner.rerank(query, documents, top_n)
        except Exception as exc:
            self._log(t0, ok=False, error=str(exc)[:500])
            raise
        self._log(t0, ok=True)
        return pairs

    def _log(self, t0: float, *, ok: bool, error: str | None = None) -> None:
        # 재랭커는 토큰이 아니라 검색 단위로 과금된다 — 단가표가 토큰 기준이라 비용은 비워 둔다
        self.db.add(llm_call_row(
            user_id=self.user_id, agent=self.agent, purpose="rerank",
            model=getattr(self.inner, "model", "unknown"),
            latency_ms=int((time.monotonic() - t0) * 1000), attempts=1 if ok else 0,
            ok=ok, error=error,
        ))


def observed_embedding_provider(
    db: Session, user_id: UUID | None, agent: str, embedder: EmbeddingProvider,
    *, source_id: UUID | None = None, run_id: UUID | None = None,
) -> EmbeddingProvider:
    """embedder.embed() 호출마다 llm_calls에 한 행씩 남기는 래퍼로 감싼다.

    호출부(ingestion/qa)가 이미 고른 embedder(기본 또는 테스트 주입 Fake)를 그대로 감싸므로,
    프로바이더 선택 로직과는 독립적이다.
    """
    return _ObservedEmbedding(inner=embedder, db=db, user_id=user_id, agent=agent, source_id=source_id, run_id=run_id)


def observed_rerank_provider(
    db: Session, user_id: UUID | None, agent: str, reranker: RerankProvider,
) -> RerankProvider:
    return _ObservedRerank(inner=reranker, db=db, user_id=user_id, agent=agent)


@dataclass
class _ObservedWebSearch:
    """웹 검색도 외부 호출이라 llm_calls에 남긴다(비용·지연·실패를 한곳에서 본다)."""
    inner: WebSearchProvider
    db: Session
    user_id: UUID | None
    agent: str
    run_id: UUID | None = None

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]:
        t0 = time.monotonic()
        try:
            results = self.inner.search(query, max_results=max_results)
        except Exception as exc:
            self._log(t0, ok=False, error=str(exc)[:500])
            raise
        self._log(t0, ok=True)
        return results

    def _log(self, t0: float, *, ok: bool, error: str | None = None) -> None:
        # 비용은 공급자가 아는 만큼(OpenRouter = 응답의 usage.cost, 검색 단가 + 토큰). 모르면 비운다(0이면 '공짜'로 읽힌다)
        row = llm_call_row(
            user_id=self.user_id, agent=self.agent, purpose="web_search",
            model=getattr(self.inner, "name", "unknown"),
            latency_ms=int((time.monotonic() - t0) * 1000), attempts=1 if ok else 0,
            ok=ok, error=error, run_id=self.run_id,
        )
        row.cost_usd = getattr(self.inner, "last_cost_usd", None)
        self.db.add(row)


def observed_web_search_provider(
    db: Session, user_id: UUID | None, agent: str, searcher: WebSearchProvider, *, run_id: UUID | None = None,
) -> WebSearchProvider:
    return _ObservedWebSearch(inner=searcher, db=db, user_id=user_id, agent=agent, run_id=run_id)


def lock_user(db: Session, user_id: UUID) -> None:
    """사용자 단위 트랜잭션 잠금(pg_advisory_xact_lock). commit/rollback 시 자동 해제된다.

    같은 사용자의 인제스천·그래프 지표 재계산이 동시에 돌면 check-then-insert(태그·엔티티)와
    delete-then-insert(node_metrics)가 unique/PK 제약에 걸린다. MVP 규모에서는 사용자 단위 직렬화가
    가장 단순하고 틀리지 않는 해법이다(사용자 간에는 병렬 그대로).
    """
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"user:{user_id}"})


# 백그라운드 작업(인제스천 분해·추출, 카드 생성)이 동시에 OpenRouter로 보내는 LLM 호출 상한.
# 문서 여러 개가 동시에 처리되면 문서별 병렬도(INGEST_CONCURRENCY) × 문서 수만큼 호출이 몰려 레이트리밋(429)에
# 걸린다. 프로세스 전역 세마포어 하나로 묶는다. 사용자에게 바로 보이는 질의응답(qa.answer)은 여기서 제외한다 —
# 업로드 처리 뒤에 줄 서서 답변이 늦어지면 안 된다.
BACKGROUND_LLM_CONCURRENCY = 8
_llm_semaphore = threading.BoundedSemaphore(BACKGROUND_LLM_CONCURRENCY)


@contextmanager
def llm_slot() -> Iterator[None]:
    with _llm_semaphore:
        yield

"""임베딩·재랭킹 프로바이더 — OpenRouter 매니지드 단일 경로.

(로컬 런타임 우선)은 으로 대체됐다. 상용 서비스는 BYOK를 하지 않는다는
교수 가이드에 따라, 로컬 임베딩(Ollama)·재랭킹(llama.cpp)을 기본 경로에서 뺐다.
지금은 OpenRouter 하나(`OPENROUTER_API_KEY`)로 LLM·임베딩·재랭킹이 전부 된다.

  - 임베딩: OpenRouter `/api/embeddings` (모델 bge-m3, 1024차원 dense). OpenAI 호환 스키마.
  - 재랭킹: OpenRouter `/api/rerank`. BGE 계열 리랭커는 OpenRouter에 없어 모델 자체가
    바뀐다(기본값 `cohere/rerank-v3.5` —, 참조).
  - sparse: 이전과 동일하게 Postgres tsvector(GIN)로 처리한다. OpenRouter 임베딩도 dense만
    반환하므로(OpenAI 호환 스키마 밖) 이 결정(원안)은 그대로 유지된다.

`OllamaEmbedding`/`LlamaCppReranker`는 삭제하지 않고 남겨둔다 — 의 되돌릴 트리거
(비용 최적화가 필요해지는 시점)가 오면 `EMBEDDING_PROVIDER=ollama`/`RERANK_PROVIDER=llamacpp`로
설정만 바꿔 즉시 되돌릴 수 있게. 지금은 기본 경로가 아닐 뿐이다.

모든 프로바이더는 Protocol로 정의되어 테스트에서 가짜 구현으로 대체된다.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

import httpx

EMBED_DIM = 1024  # BGE-M3


@contextmanager
def _http(client: httpx.Client | None) -> Iterator[httpx.Client]:
    """주입된 클라이언트는 그대로 쓰고, 없으면 호출 동안만 만들어 닫는다(소켓·FD 누수 방지)."""
    if client is not None:
        yield client
        return
    with httpx.Client() as c:
        yield c


class EmbeddingProvider(Protocol):
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class RerankProvider(Protocol):
    def rerank(self, query: str, documents: Sequence[str], top_n: int) -> list[tuple[int, float]]:
        """(원본 인덱스, 점수)를 점수 내림차순으로 반환한다."""
        ...


@dataclass
class OllamaEmbedding:
    """Ollama `/api/embed`. 사전 준비: `ollama pull bge-m3`"""

    base_url: str = "http://localhost:11434"
    model: str = "bge-m3"
    timeout: float = 120.0
    client: httpx.Client | None = None
    batch_size: int = 16

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        with _http(self.client) as c:
            out: list[list[float]] = []
            for i in range(0, len(texts), self.batch_size):
                chunk = list(texts[i : i + self.batch_size])
                resp = c.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.model, "input": chunk},
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                vectors = resp.json()["embeddings"]
                for v in vectors:
                    if len(v) != EMBED_DIM:
                        raise ValueError(
                            f"embedding dim {len(v)} != {EMBED_DIM}; "
                            f"모델이 bge-m3가 맞는지 확인하세요 (DB 스키마가 {EMBED_DIM}에 고정되어 있음)"
                        )
                out.extend(vectors)
            return out


@dataclass
class OpenRouterEmbedding:
    """OpenRouter `/api/v1/embeddings`. 사전 준비: `OPENROUTER_API_KEY`만 있으면 된다.

    OpenAI 호환 스키마(`{"data": [{"embedding": [...], "index": 0}, ...]}`)라 배치 입력을
    그대로 지원한다 — 텍스트를 하나씩 보내지 않는다.
    """

    api_key: str
    base_url: str = "https://openrouter.ai/api/v1"
    model: str = "bge-m3"
    timeout: float = 60.0
    client: httpx.Client | None = None
    batch_size: int = 32

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self.embed_with_usage(texts)[0]

    def embed_with_usage(self, texts: Sequence[str]) -> tuple[list[list[float]], int | None]:
        """벡터와 입력 토큰 수(응답 usage의 합, 서버가 안 주면 None) — 비용 기록용(agents/_shared)."""
        if not texts:
            return [], 0
        tokens: int | None = 0
        with _http(self.client) as c:
            out: list[list[float]] = []
            for i in range(0, len(texts), self.batch_size):
                chunk = list(texts[i : i + self.batch_size])
                resp = c.post(
                    f"{self.base_url}/embeddings",
                    json={"model": self.model, "input": chunk},
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                used = (resp.json().get("usage") or {}).get("prompt_tokens")
                tokens = tokens + used if tokens is not None and used is not None else None
                rows = sorted(resp.json()["data"], key=lambda r: r["index"])
                vectors = [row["embedding"] for row in rows]
                if len(vectors) != len(chunk):
                    # zip()이 조용히 원자문서/엔티티를 떨어뜨리지 않게 여기서 멈춘다
                    raise ValueError(f"embedding count {len(vectors)} != input count {len(chunk)}")
                for v in vectors:
                    if len(v) != EMBED_DIM:
                        raise ValueError(
                            f"embedding dim {len(v)} != {EMBED_DIM}; "
                            f"OpenRouter 모델 '{self.model}'이 bge-m3가 맞는지 확인하세요 "
                            f"(DB 스키마가 {EMBED_DIM}에 고정되어 있음)"
                        )
                out.extend(vectors)
            return out, tokens


@dataclass
class OpenRouterReranker:
    """OpenRouter `/api/v1/rerank`. 응답 스키마가 llama.cpp `/v1/rerank`와 동일해
    (`results: [{index, relevance_score}, ...]`) 파싱 로직을 그대로 재사용한다.

    기본 모델은 `cohere/rerank-v3.5` — OpenRouter는 BGE 계열 리랭커를 서빙하지 않으므로
     시절의 `bge-reranker-v2-m3`와는 다른 모델이다. 다국어(한국어 포함) 성능을
    `make eval`로 검증되지 않은 상태로 기본값을 바꾼 것이므로, 도입 직후 Answer Recall@10이
    재랭커 없음(NoOpReranker) 대비 실제로 오르는지 반드시 확인한다(기존 원칙 그대로).
    """

    api_key: str
    base_url: str = "https://openrouter.ai/api/v1"
    model: str = "cohere/rerank-v3.5"
    timeout: float = 60.0
    client: httpx.Client | None = None

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def rerank(self, query: str, documents: Sequence[str], top_n: int) -> list[tuple[int, float]]:
        if not documents:
            return []
        with _http(self.client) as c:
            resp = c.post(
                f"{self.base_url}/rerank",
                json={"model": self.model, "query": query, "documents": list(documents), "top_n": top_n},
                headers=self._headers(),
                timeout=self.timeout,
            )
            resp.raise_for_status()
            results = resp.json()["results"]
            pairs = [(r["index"], float(r["relevance_score"])) for r in results]
            pairs.sort(key=lambda x: x[1], reverse=True)
            return pairs[:top_n]


@dataclass
class LlamaCppReranker:
    """llama.cpp `/v1/rerank`.

    서버 기동:
        llama-server -m bge-reranker-v2-m3-Q8_0.gguf --reranking --embedding --pooling rank --port 8081

    주의: 리랭커 모델/양자화 조합에 따라 점수가 무의미하게 나오는 사례가 보고되어 있다.
    도입 직후 `make eval`로 Answer Recall@10이 재랭커 적용 전보다 **올라가는지** 반드시 확인하고,
    떨어지면 NoOpReranker로 되돌린다. 재랭커는 필수 경로가 아니다.
    """

    base_url: str = "http://localhost:8081"
    model: str = "bge-reranker-v2-m3"
    timeout: float = 60.0
    client: httpx.Client | None = None

    def rerank(self, query: str, documents: Sequence[str], top_n: int) -> list[tuple[int, float]]:
        if not documents:
            return []
        with _http(self.client) as c:
            resp = c.post(
                f"{self.base_url}/v1/rerank",
                json={"model": self.model, "query": query, "documents": list(documents), "top_n": top_n},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            results = resp.json()["results"]
            pairs = [(r["index"], float(r["relevance_score"])) for r in results]
            pairs.sort(key=lambda x: x[1], reverse=True)
            return pairs[:top_n]


@dataclass
class NoOpReranker:
    """재랭커 없이 RRF 순서를 그대로 유지한다.

    llama.cpp 재랭커가 아직 안 떠 있어도 파이프라인 전체가 동작하게 만드는 것이 목적이다.
    외부 런타임 하나 때문에 개발이 막히면 안 된다.
    """

    def rerank(self, query: str, documents: Sequence[str], top_n: int) -> list[tuple[int, float]]:
        return [(i, 1.0 / (i + 1)) for i in range(min(len(documents), top_n))]


_MARKUP = re.compile(r"[*_`#>\[\]()]")


@dataclass
class HashingEmbedding:
    """네트워크 없는 결정적 임베딩 — 개발자 전용 mock 경로(MOCK_MODE).

    문자 3-gram을 해시 버킷(EMBED_DIM)에 모아 L2 정규화한다. 의미를 이해하지는 못하지만
    "철자가 겹치는 텍스트끼리 가깝다"는 성질이 있어서 KeyBERT 후보, kNN 클러스터 폴백,
    인용 검증(ENTAILMENT)의 배선이 실제와 같은 코드 경로로 돈다. 품질 검증에는 쓸 수 없다.
    """

    model: str = "mock/hashing-trigram"
    dim: int = EMBED_DIM

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        norm_text = f"  {_MARKUP.sub('', text).lower().strip()}  "
        for i in range(len(norm_text) - 2):
            gram = norm_text[i : i + 3]
            h = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=8).digest(), "little")
            vec[h % self.dim] += 1.0 if (h >> 63) == 0 else -1.0
        length = math.sqrt(sum(v * v for v in vec))
        if length == 0.0:
            vec[0] = 1.0
            return vec
        return [v / length for v in vec]


def build_embedding_provider(kind: str, **kwargs) -> EmbeddingProvider:
    if kind == "mock":
        return HashingEmbedding(**kwargs)
    if kind == "openrouter":
        return OpenRouterEmbedding(**kwargs)
    if kind == "ollama":
        return OllamaEmbedding(**kwargs)
    raise ValueError(f"unknown embedding provider: {kind}")


def build_rerank_provider(kind: str, **kwargs) -> RerankProvider:
    if kind == "openrouter":
        return OpenRouterReranker(**kwargs)
    if kind == "llamacpp":
        return LlamaCppReranker(**kwargs)
    if kind == "none":
        return NoOpReranker()
    raise ValueError(f"unknown rerank provider: {kind}")

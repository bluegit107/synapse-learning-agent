"""프로바이더 추상화. 네트워크 없이 계약만 검증한다."""
from dataclasses import dataclass, field

import pytest

from app.core.providers import (
    EMBED_DIM,
    LlamaCppReranker,
    NoOpReranker,
    OllamaEmbedding,
    OpenRouterEmbedding,
    OpenRouterReranker,
)


@dataclass
class FakeResponse:
    payload: dict
    status_code: int = 200

    def raise_for_status(self): 
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def json(self): return self.payload


@dataclass
class FakeClient:
    payload: dict
    calls: list = field(default_factory=list)

    def post(self, url, *, json, timeout, headers=None):
        self.calls.append((url, json, headers))
        return FakeResponse(self.payload)


def test_embedding_dim_mismatch_raises():
    """스키마가 1024에 고정되어 있으므로 잘못된 모델을 조용히 통과시키면 안 된다."""
    c = FakeClient({"embeddings": [[0.0] * 768]})
    with pytest.raises(ValueError, match="bge-m3"):
        OllamaEmbedding(client=c).embed(["텍스트"])


def test_embedding_batches_requests():
    c = FakeClient({"embeddings": [[0.0] * EMBED_DIM] * 2})
    OllamaEmbedding(client=c, batch_size=2).embed(["a", "b", "c", "d"])
    assert len(c.calls) == 2


def test_empty_input_makes_no_call():
    c = FakeClient({"embeddings": []})
    assert OllamaEmbedding(client=c).embed([]) == []
    assert c.calls == []


def test_reranker_sorts_by_score_descending():
    c = FakeClient({"results": [
        {"index": 0, "relevance_score": 0.1},
        {"index": 1, "relevance_score": 0.9},
        {"index": 2, "relevance_score": 0.5},
    ]})
    out = LlamaCppReranker(client=c).rerank("q", ["a", "b", "c"], top_n=2)
    assert [i for i, _ in out] == [1, 2]


def test_noop_reranker_preserves_rrf_order():
    """재랭커 서버가 없어도 파이프라인이 끝까지 돌아야 한다."""
    out = NoOpReranker().rerank("q", ["a", "b", "c"], top_n=2)
    assert [i for i, _ in out] == [0, 1]


# --- OpenRouter ---


def test_openrouter_embedding_sends_bearer_and_batches():
    c = FakeClient({"data": [{"embedding": [0.0] * EMBED_DIM, "index": 0}] * 2, "model": "baai/bge-m3"})
    OpenRouterEmbedding(api_key="sk-test", client=c, batch_size=2).embed(["a", "b", "c", "d"])
    assert len(c.calls) == 2
    url, body, headers = c.calls[0]
    assert url.endswith("/embeddings")
    assert body["model"] == "bge-m3"
    assert headers["Authorization"] == "Bearer sk-test"


def test_openrouter_embedding_dim_mismatch_raises():
    c = FakeClient({"data": [{"embedding": [0.0] * 768, "index": 0}]})
    with pytest.raises(ValueError, match="bge-m3"):
        OpenRouterEmbedding(api_key="sk-test", client=c).embed(["텍스트"])


def test_openrouter_embedding_reorders_by_index():
    """OpenAI 호환 스키마는 data[].index로 순서를 보장하라고 명시한다 — 응답 순서를 믿지 않는다."""
    c = FakeClient({"data": [
        {"embedding": [1.0] * EMBED_DIM, "index": 1},
        {"embedding": [0.0] * EMBED_DIM, "index": 0},
    ]})
    out = OpenRouterEmbedding(api_key="sk-test", client=c).embed(["first", "second"])
    assert out[0][0] == 0.0 and out[1][0] == 1.0


def test_openrouter_embedding_empty_input_makes_no_call():
    c = FakeClient({"data": []})
    assert OpenRouterEmbedding(api_key="sk-test", client=c).embed([]) == []
    assert c.calls == []


def test_openrouter_reranker_sorts_by_score_descending():
    c = FakeClient({"results": [
        {"index": 0, "relevance_score": 0.1},
        {"index": 1, "relevance_score": 0.9},
        {"index": 2, "relevance_score": 0.5},
    ]})
    out = OpenRouterReranker(api_key="sk-test", client=c).rerank("q", ["a", "b", "c"], top_n=2)
    assert [i for i, _ in out] == [1, 2]
    url, _body, headers = c.calls[0]
    assert url.endswith("/rerank")
    assert headers["Authorization"] == "Bearer sk-test"

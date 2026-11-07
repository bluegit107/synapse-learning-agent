"""agents/_shared.py — 작업별 모델 분리가 실제로 지켜지는지 고정한다.

지난 세션 리뷰에서 발견한 회귀: QA 답변 생성까지 저가 모델을 쓰고 있었다.
판단·답변은 role="judge"(상위 모델), 나머지는 기본값 role="bulk"(저가 모델)여야 한다.
"""
import uuid
from dataclasses import dataclass, field

from app.agents._shared import (
    default_embedding_provider,
    default_llm_provider,
    default_rerank_provider,
    observed_embedding_provider,
    observed_rerank_provider,
)
from app.core.llm import LocalOllamaProvider, MockLLMProvider, OpenRouterClient
from app.core.providers import NoOpReranker, OllamaEmbedding, OpenRouterEmbedding, OpenRouterReranker
from app.models import LLMCall


@dataclass
class FakeSettings:
    llm_provider: str = "openrouter"
    openrouter_api_key: str = "k"
    llm_model_judge: str = "anthropic/claude-sonnet-4.5"
    llm_model_bulk: str = "google/gemini-2.5-flash"
    llm_model_vision: str = "google/gemini-2.5-flash"
    local_llm_model: str = "gemma4:e2b"
    ollama_base_url: str = "http://localhost:11434"
    embedding_provider: str = "openrouter"
    embedding_model: str = "bge-m3"
    rerank_provider: str = "openrouter"
    rerank_model: str = "cohere/rerank-v3.5"
    llamacpp_base_url: str = "http://localhost:8081"
    llm_base_url_judge: str = ""
    llm_base_url_bulk: str = ""
    llm_base_url_vision: str = ""
    llm_reasoning_judge: str = ""
    llm_reasoning_bulk: str = "none"
    llm_reasoning_vision: str = "none"
    web_search_provider: str = "none"
    ocr_provider: str = "none"
    local_api_key: str = "local"
    local_reasoning_effort: str = ""
    embedding_base_url: str = ""


def test_onprem_routes_each_role_to_its_local_endpoint(monkeypatch):
    """온프레미스: 대량 역할만 로컬, 근거 답변은 OpenRouter — 역할별로 섞인다."""
    s = FakeSettings()
    s.llm_base_url_bulk = "http://192.168.0.20:11434/v1/"
    s.llm_model_bulk = "qwen3:30b-a3b"
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: s)
    cheap = default_llm_provider("bulk")
    assert cheap.endpoint == "http://192.168.0.20:11434/v1/chat/completions"
    assert cheap.model == "qwen3:30b-a3b" and not cheap.is_openrouter
    primary = default_llm_provider("judge")
    assert primary.is_openrouter and primary.model == "anthropic/claude-sonnet-4.5"


def test_local_embedding_uses_openai_compatible_endpoint(monkeypatch):
    s = FakeSettings()
    s.embedding_provider = "local"
    s.embedding_base_url = "http://192.168.0.20:11434/v1"
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: s)
    e = default_embedding_provider()
    assert e.base_url == "http://192.168.0.20:11434/v1" and e.api_key == "local"


def test_default_role_is_bulk(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings())
    provider = default_llm_provider()
    assert isinstance(provider, OpenRouterClient)
    assert provider.model == "google/gemini-2.5-flash"


def test_judge_role_uses_judge_model(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings())
    provider = default_llm_provider("judge")
    assert isinstance(provider, OpenRouterClient)
    assert provider.model == "anthropic/claude-sonnet-4.5"


def test_ollama_local_ignores_roles(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings(llm_provider="ollama_local"))
    cheap = default_llm_provider("bulk")
    primary = default_llm_provider("judge")
    assert isinstance(cheap, LocalOllamaProvider) and isinstance(primary, LocalOllamaProvider)
    assert cheap.model == primary.model == "gemma4:e2b"


def test_mock_provider_for_unset_or_mock_setting(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings(llm_provider="mock"))
    assert isinstance(default_llm_provider(), MockLLMProvider)


# --- 임베딩·재랭킹 기본 프로바이더 ---


def test_default_embedding_is_openrouter(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings())
    provider = default_embedding_provider()
    assert isinstance(provider, OpenRouterEmbedding)
    assert provider.model == "bge-m3"
    assert provider.api_key == "k"


def test_embedding_falls_back_to_ollama_when_configured(monkeypatch):
    monkeypatch.setattr(
        "app.agents._shared.get_settings", lambda: FakeSettings(embedding_provider="ollama")
    )
    provider = default_embedding_provider()
    assert isinstance(provider, OllamaEmbedding)


def test_default_rerank_is_openrouter(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings())
    provider = default_rerank_provider()
    assert isinstance(provider, OpenRouterReranker)
    assert provider.model == "cohere/rerank-v3.5"


def test_rerank_none_by_default_setting(monkeypatch):
    monkeypatch.setattr(
        "app.agents._shared.get_settings", lambda: FakeSettings(rerank_provider="none")
    )
    assert isinstance(default_rerank_provider(), NoOpReranker)


# --- 관측성 래퍼: 임베딩·재랭킹 호출도 llm_calls에 남는다 ---


@dataclass
class FakeDB:
    """실제 세션 없이 add()만 기록한다 — LLMCall 생성 자체는 DB 접속이 필요 없다."""

    added: list = field(default_factory=list)

    def add(self, obj):
        self.added.append(obj)


@dataclass
class FakeEmbedder:
    model: str = "fake-embed"

    def embed(self, texts):
        return [[0.0] * 4 for _ in texts]


@dataclass
class FailingEmbedder:
    model: str = "fake-embed"

    def embed(self, texts):
        raise RuntimeError("boom")


def test_observed_embedding_logs_success():
    db = FakeDB()
    user_id = uuid.uuid4()
    wrapped = observed_embedding_provider(db, user_id, "qa", FakeEmbedder())
    vectors = wrapped.embed(["a", "b"])
    assert vectors == [[0.0] * 4, [0.0] * 4]
    assert len(db.added) == 1
    call: LLMCall = db.added[0]
    assert call.user_id == user_id and call.agent == "qa" and call.purpose == "embed"
    assert call.ok is True and call.model == "fake-embed"


def test_observed_embedding_logs_failure_and_reraises():
    db = FakeDB()
    wrapped = observed_embedding_provider(db, uuid.uuid4(), "qa", FailingEmbedder())
    try:
        wrapped.embed(["a"])
        raise AssertionError("should have raised")
    except RuntimeError:
        pass
    assert len(db.added) == 1
    assert db.added[0].ok is False and "boom" in db.added[0].error


def test_observed_embedding_skips_empty_input():
    db = FakeDB()
    wrapped = observed_embedding_provider(db, uuid.uuid4(), "qa", FakeEmbedder())
    assert wrapped.embed([]) == []
    assert db.added == []


def test_observed_rerank_logs_success():
    db = FakeDB()
    user_id = uuid.uuid4()
    wrapped = observed_rerank_provider(db, user_id, "qa", NoOpReranker())
    out = wrapped.rerank("q", ["a", "b"], top_n=2)
    assert out == [(0, 1.0), (1, 0.5)]
    assert len(db.added) == 1
    assert db.added[0].purpose == "rerank" and db.added[0].ok is True

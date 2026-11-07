"""config.py — 다중 머신 개발 구성에 필요한 CORS_ORIGINS 콤마구분 파싱을 고정한다."""
from app.config import Settings


def test_cors_origins_default_is_single_localhost():
    s = Settings(_env_file=None)
    assert s.cors_origins == ["http://localhost:3001"]


def test_cors_origins_parses_comma_separated_string(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3001,http://192.168.0.5:3001")
    s = Settings(_env_file=None)
    assert s.cors_origins == ["http://localhost:3001", "http://192.168.0.5:3001"]


def test_cors_origins_strips_whitespace_around_entries(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", " http://a:3001 , http://b:3001 ")
    s = Settings(_env_file=None)
    assert s.cors_origins == ["http://a:3001", "http://b:3001"]


def test_consent_version_depends_on_where_ai_runs():
    """로컬 모델만 쓰면 '외부 전송 없음' 문구·버전(-local). 외부 AI 서비스로 바꾸면 버전이 달라져 로컬 때 받은 동의는 효력이 없다."""
    from app.config import Settings

    local = Settings(_env_file=None, llm_provider="openrouter", llm_base_url_cheap="http://h:11434/v1",
                     llm_base_url_primary="http://h:11434/v1", embedding_provider="local", rerank_provider="none")
    cloud = Settings(_env_file=None, llm_provider="openrouter", embedding_provider="openrouter", rerank_provider="openrouter")
    half = Settings(_env_file=None, llm_provider="openrouter", llm_base_url_cheap="http://h:11434/v1",
                    embedding_provider="local", rerank_provider="none")   # 답변(primary)은 여전히 외부
    assert local.ai_processing_local() and local.effective_consent_version().endswith("-local")
    assert not cloud.ai_processing_local() and cloud.effective_consent_version() == cloud.consent_version
    assert not half.ai_processing_local()

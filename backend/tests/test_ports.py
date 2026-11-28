"""외부 런타임 포트 — 역할별 모델 설정, 이미지 입력, 웹 검색·OCR 포트의 mock·끔 구현을 고정한다."""
import base64
import uuid
from dataclasses import dataclass, field

import pytest
from pydantic import BaseModel

from app.agents._shared import default_llm_provider, llm_call_row, observed_web_search_provider
from app.config import Settings
from app.core.llm import ImageInput, LocalOllamaProvider, MockLLMProvider, OpenRouterClient
from app.core.ocr import MockOCR, NoOCR, build_ocr_provider
from app.core.websearch import MockWebSearch, NoWebSearch, WebResult, build_web_search_provider
from tests.test_llm import FakeResponse, FakeTransport
from tests.test_shared_providers import FakeSettings

PNG = ImageInput(b"\x89PNG\r\n\x1a\nfake", "image/png")


class Page(BaseModel):
    text: str


# --- 역할별 설정 ---

def test_legacy_env_names_still_fill_roles(monkeypatch):
    """옛 이름(LLM_MODEL·LLM_MODEL_CHEAP·LLM_BASE_URL_CHEAP)으로 쓴 .env가 그대로 동작한다. 새 이름이 있으면 새 이름이 이긴다."""
    monkeypatch.setenv("LLM_MODEL", "old/judge")
    monkeypatch.setenv("LLM_MODEL_CHEAP", "old/bulk")
    monkeypatch.setenv("LLM_BASE_URL_CHEAP", "http://h:11434/v1")
    s = Settings(_env_file=None)
    assert (s.llm_model_judge, s.llm_model_bulk, s.llm_base_url_bulk) == ("old/judge", "old/bulk", "http://h:11434/v1")
    monkeypatch.setenv("LLM_MODEL_BULK", "new/bulk")
    assert Settings(_env_file=None).llm_model_bulk == "new/bulk"


def test_vision_role_uses_its_own_model(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings(llm_model_vision="google/vision-x"))
    llm = default_llm_provider("vision")
    assert isinstance(llm, OpenRouterClient) and llm.model == "google/vision-x"


def test_mock_mode_turns_new_ports_to_mock():
    s = Settings(_env_file=None, mock_mode=True, web_search_provider="none", ocr_provider="none")
    assert (s.web_search_provider, s.ocr_provider) == ("mock", "mock")


def test_external_web_search_breaks_local_only_consent():
    """웹 검색 공급자가 외부면 질문이 밖으로 나간다 — '외부 전송 없음' 동의 버전을 쓰면 안 된다."""
    local = {"_env_file": None, "llm_provider": "openrouter", "llm_base_url_bulk": "http://h/v1",
             "llm_base_url_judge": "http://h/v1", "embedding_provider": "local"}
    assert Settings(**local).ai_processing_local()
    assert not Settings(**local, web_search_provider="some-cloud").ai_processing_local()
    assert not Settings(**local, ocr_provider="some-cloud").ai_processing_local()


# --- 이미지 입력(vision) ---

def test_openrouter_sends_images_as_content_parts():
    t = FakeTransport(contents=['{"text": "ok"}'])
    OpenRouterClient(api_key="k", model="m", transport=t).structured(Page, system="s", user="이 쪽을 옮겨 적으세요", images=[PNG])
    content = t.calls[0]["messages"][1]["content"]
    assert content[0] == {"type": "text", "text": "이 쪽을 옮겨 적으세요"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(PNG.data).decode()
    assert t.calls[0]["response_format"]["type"] == "json_schema"   # 이미지를 넣어도 구조화 출력


def test_openrouter_without_images_keeps_plain_text_content():
    t = FakeTransport(contents=['{"text": "ok"}'])
    OpenRouterClient(api_key="k", model="m", transport=t).structured(Page, system="s", user="u")
    assert t.calls[0]["messages"][1]["content"] == "u"


def test_ollama_sends_images_as_base64_list():
    @dataclass
    class OllamaTransport:
        calls: list = field(default_factory=list)

        def post(self, url, *, json, headers, timeout):
            self.calls.append(json)
            return FakeResponse(200, {"message": {"content": '{"text": "ok"}'}})

    t = OllamaTransport()
    LocalOllamaProvider(model="m", transport=t).structured(Page, system="s", user="u", images=[PNG])
    assert t.calls[0]["messages"][1]["images"] == [PNG.base64()]


def test_mock_llm_records_image_count():
    llm = MockLLMProvider()
    llm.register("Page", Page(text="t"))
    llm.structured(Page, system="s", user="u", images=[PNG, PNG])
    assert llm.calls[-1]["images"] == 2


# --- 웹 검색 포트 ---

def test_mock_web_search_is_deterministic_and_bounded():
    w = MockWebSearch()
    a, b = w.search("트랜잭션 격리 수준", max_results=2), w.search("트랜잭션  격리 수준", max_results=2)
    assert a == b and len(a) == 2
    assert all(isinstance(r, WebResult) and r.url.startswith("https://") and r.snippet for r in a)
    assert w.search("   ") == []


def test_web_search_off_returns_nothing_and_unknown_kind_fails():
    assert isinstance(build_web_search_provider("none"), NoWebSearch)
    assert build_web_search_provider("none").search("q") == []
    with pytest.raises(ValueError):
        build_web_search_provider("nope")


def test_observed_web_search_logs_each_call():
    class FakeDB:
        def __init__(self):
            self.rows = []

        def add(self, row):
            self.rows.append(row)

    db = FakeDB()
    uid = uuid.uuid4()
    observed_web_search_provider(db, uid, "assistant", MockWebSearch()).search("q", max_results=1)
    row = db.rows[0]
    assert (row.purpose, row.model, row.ok, row.user_id) == ("web_search", "mock/web", True, uid)


# --- OCR 포트 ---

def test_ocr_mock_and_off():
    page = MockOCR().read(PNG)
    assert page.text and page.words and all(0 <= c <= 1 for w in page.words for c in w.bbox)
    assert NoOCR().read(PNG).text == ""
    assert isinstance(build_ocr_provider("none"), NoOCR)
    with pytest.raises(ValueError):
        build_ocr_provider("nope")


# --- 사고(reasoning) 토큰 제어·기록(0.7) ---

def test_reasoning_effort_goes_to_openrouter_as_reasoning_object():
    t = FakeTransport(contents=['{"text": "ok"}'])
    OpenRouterClient(api_key="k", model="m", transport=t, reasoning_effort="none").structured(Page, system="s", user="u")
    assert t.calls[0]["reasoning"] == {"effort": "none"} and "reasoning_effort" not in t.calls[0]
    t2 = FakeTransport(contents=['{"text": "ok"}'])
    OpenRouterClient(api_key="k", model="m", transport=t2).structured(Page, system="s", user="u")
    assert "reasoning" not in t2.calls[0]                       # 비우면 공급자 기본값


def test_local_server_gets_flat_reasoning_effort():
    t = FakeTransport(contents=['{"text": "ok"}'])
    OpenRouterClient(api_key="k", model="m", transport=t, endpoint="http://h:11434/v1/chat/completions",
                     reasoning_effort="none").structured(Page, system="s", user="u")
    assert t.calls[0]["reasoning_effort"] == "none" and "reasoning" not in t.calls[0]


def test_bulk_role_turns_reasoning_off_judge_keeps_default(monkeypatch):
    monkeypatch.setattr("app.agents._shared.get_settings", lambda: FakeSettings())
    assert default_llm_provider("bulk").reasoning_effort == "none"
    assert default_llm_provider("vision").reasoning_effort == "none"
    assert default_llm_provider("judge").reasoning_effort == ""


def test_reasoning_tokens_are_parsed_and_recorded():
    @dataclass
    class ReasoningTransport:
        calls: list = field(default_factory=list)

        def post(self, url, *, json, headers, timeout):
            self.calls.append(json)
            return FakeResponse(200, {"choices": [{"message": {"content": '{"text": "ok"}'}}], "model": "m",
                                      "usage": {"prompt_tokens": 100, "completion_tokens": 300,
                                                "completion_tokens_details": {"reasoning_tokens": 240}}})

    res = OpenRouterClient(api_key="k", model="m", transport=ReasoningTransport()).structured(Page, system="s", user="u")
    assert (res.usage.completion_tokens, res.usage.reasoning_tokens) == (300, 240)
    row = llm_call_row(user_id=None, agent="t", purpose="p", model="google/gemini-2.5-flash", usage=res.usage)
    assert (row.prompt_tokens, row.completion_tokens, row.reasoning_tokens) == (100, 300, 240)
    assert row.cost_usd == pytest.approx((100 * 0.30 + 300 * 2.50) / 1_000_000)   # 사고 몫도 출력 단가


def test_cached_tokens_are_recorded_but_cost_stays_list_price():
    @dataclass
    class CachedTransport:
        def post(self, url, *, json, headers, timeout):
            return FakeResponse(200, {"choices": [{"message": {"content": '{"text": "ok"}'}}], "model": "m",
                                      "usage": {"prompt_tokens": 1000, "completion_tokens": 10,
                                                "prompt_tokens_details": {"cached_tokens": 800}}})

    res = OpenRouterClient(api_key="k", model="m", transport=CachedTransport()).structured(Page, system="s", user="u")
    row = llm_call_row(user_id=None, agent="t", purpose="p", model="google/gemini-2.5-flash", usage=res.usage)
    assert (row.prompt_tokens, row.cached_tokens) == (1000, 800)
    assert row.cost_usd == pytest.approx((1000 * 0.30 + 10 * 2.50) / 1_000_000)   # 캐시 읽기도 정가(관찰용 기록만)


def test_stt_ports():
    from app.core.stt import MOCK_LINES, MockSTT, NoSTT, build_stt_provider

    assert NoSTT().transcribe(b"abc", "audio/webm") == ""
    m = MockSTT()
    assert m.transcribe(b"abc", "audio/webm") == m.transcribe(b"abc", "audio/webm") in MOCK_LINES
    assert m.transcribe(b"", "audio/webm") == ""
    assert build_stt_provider("openrouter", api_key="k").name == "openrouter"


def test_stt_cleanup_drops_punctuation_and_known_hallucinations():
    from app.core.stt import clean_transcript

    assert clean_transcript(". . . .") == ""
    assert clean_transcript(" 시청해 주셔서 감사합니다. ") == ""
    assert clean_transcript("감사합니다") == ""
    assert clean_transcript("스레드가 늘면  감사합니다 하고 끝나요") == "스레드가 늘면 감사합니다 하고 끝나요"

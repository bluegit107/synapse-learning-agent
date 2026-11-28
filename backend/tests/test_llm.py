"""OpenRouter 클라이언트 — 가짜 transport로 네트워크 없이 검증."""

import json
from dataclasses import dataclass, field

import pytest
from pydantic import BaseModel

from app.core.llm import MockLLMProvider, OpenRouterClient, StructuredOutputError, _strictify


class Out(BaseModel):
    title: str
    count: int


@dataclass
class FakeResponse:
    status_code: int
    payload: dict

    def json(self) -> dict:
        return self.payload

    @property
    def text(self) -> str:
        return json.dumps(self.payload)


@dataclass
class FakeTransport:
    """순서대로 content를 반환한다. 전송된 body는 calls에 기록된다."""

    contents: list
    status: int = 200
    calls: list = field(default_factory=list)

    def post(self, url, *, json, headers, timeout):
        self.calls.append(json)
        content = self.contents[min(len(self.calls) - 1, len(self.contents) - 1)]
        return FakeResponse(
            self.status,
            {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "model": "test/model",
            },
        )


def client(transport) -> OpenRouterClient:
    return OpenRouterClient(api_key="k", transport=transport)


def test_valid_json_parsed():
    t = FakeTransport(['{"title":"a","count":2}'])
    res = client(t).structured(Out, system="s", user="u")
    assert res.parsed.count == 2
    assert res.attempts == 1


def test_max_tokens_caps_output_only_when_asked():
    """폭주 출력(같은 말 반복, 실측 4만 토큰) 상한 — 준 호출에만 붙는다."""
    t = FakeTransport(['{"title":"a","count":1}'])
    client(t).structured(Out, system="s", user="u", max_tokens=1500)
    client(t).structured(Out, system="s", user="u")
    assert t.calls[0]["max_tokens"] == 1500 and "max_tokens" not in t.calls[1]


def test_markdown_fences_tolerated():
    """strict 모드에서도 일부 프로바이더가 펜스를 붙여 보낸다."""
    t = FakeTransport(['```json\n{"title":"a","count":1}\n```'])
    assert client(t).structured(Out, system="s", user="u").parsed.title == "a"


def test_repair_turn_on_invalid_output():
    t = FakeTransport(["not json at all", '{"title":"b","count":3}'])
    res = client(t).structured(Out, system="s", user="u")
    assert res.parsed.count == 3
    assert res.attempts == 2
    # 수정 턴에는 원래 출력과 오류가 함께 들어가야 자가 수정이 가능하다.
    assert len(t.calls[1]["messages"]) == 4
    assert t.calls[1]["messages"][2]["role"] == "assistant"


def test_raises_after_repair_budget_exhausted():
    """부분 파싱으로 통과시키지 않는다 — 망가진 구조는 다운스트림 검증을 무의미하게 만든다."""
    t = FakeTransport(["garbage", "still garbage", "more garbage"])
    with pytest.raises(StructuredOutputError):
        client(t).structured(Out, system="s", user="u")


def test_http_error_raises():
    t = FakeTransport(['{"title":"a","count":1}'], status=429)
    with pytest.raises(StructuredOutputError):
        client(t).structured(Out, system="s", user="u")


def test_require_parameters_flag_present():
    """json_schema 미지원 프로바이더로 라우팅되면 조용히 자유 텍스트가 온다. 이 플래그가 막는다."""
    t = FakeTransport(['{"title":"a","count":1}'])
    client(t).structured(Out, system="s", user="u")
    assert t.calls[0]["provider"]["require_parameters"] is True
    assert t.calls[0]["response_format"]["json_schema"]["strict"] is True


def test_usage_accumulates_across_repair():
    t = FakeTransport(["bad", '{"title":"a","count":1}'])
    c = client(t)
    c.structured(Out, system="s", user="u")
    assert c.total_usage.prompt_tokens == 20  # 2회 호출


def test_strictify_sets_additional_properties_false():
    schema = _strictify(Out.model_json_schema())
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"title", "count"}


def test_strictify_recurses_into_defs():
    class Nested(BaseModel):
        inner: Out
        items: list[Out]

    schema = _strictify(Nested.model_json_schema())
    assert schema["$defs"]["Out"]["additionalProperties"] is False


def test_openrouter_retries_rate_limit_then_succeeds(monkeypatch):
    """429·5xx는 백오프 재시도 — 바로 포기하면 인제스천이 그 청크를 조용히 건너뛴다."""
    import httpx

    from app.core import llm as llm_mod
    from app.schemas import MergeVerdictOut

    monkeypatch.setattr(llm_mod, "RETRY_BASE_SECONDS", 0.0)
    ok_body = {"choices": [{"message": {"content": '{"same_entity": true, "reason": "x"}'}}], "usage": {}}

    class FlakyTransport:
        def __init__(self):
            self.calls = 0

        def post(self, url, *, json, headers, timeout):
            self.calls += 1
            if self.calls < 3:
                return httpx.Response(429 if self.calls == 1 else 503, text="busy")
            return httpx.Response(200, json=ok_body)

    t = FlakyTransport()
    client = llm_mod.OpenRouterClient(api_key="k", transport=t)
    out = client.structured(MergeVerdictOut, system="s", user="u")
    assert out.parsed.same_entity is True and t.calls == 3


def test_openrouter_transport_error_becomes_structured_output_error(monkeypatch):
    import httpx
    import pytest

    from app.core import llm as llm_mod
    from app.schemas import MergeVerdictOut

    monkeypatch.setattr(llm_mod, "RETRY_BASE_SECONDS", 0.0)

    class DeadTransport:
        def post(self, url, *, json, headers, timeout):
            raise httpx.ConnectTimeout("timeout")

    with pytest.raises(llm_mod.StructuredOutputError):
        llm_mod.OpenRouterClient(api_key="k", transport=DeadTransport()).structured(MergeVerdictOut, system="s", user="u")


def test_read_timeout_is_not_retried_but_connect_errors_are(monkeypatch):
    """읽기 시간 초과는 서버가 이미 생성 중이었다는 뜻 — 다시 보내지 않는다(로컬: 상한 × 재시도로 30분, 과금 API: 이중 과금).
    연결 실패는 요청이 닿지 않았으니 재시도한다. 둘 다 LLMTransportError(= StructuredOutputError의 하위)."""
    import httpx
    import pytest

    from app.core import llm as llm_mod
    from app.schemas import MergeVerdictOut

    monkeypatch.setattr(llm_mod, "RETRY_BASE_SECONDS", 0.0)

    class Counting:
        def __init__(self, exc):
            self.exc, self.calls = exc, 0

        def post(self, url, *, json, headers, timeout):
            self.calls += 1
            raise self.exc

    slow = Counting(httpx.ReadTimeout("slow"))
    with pytest.raises(llm_mod.LLMTransportError):
        llm_mod.OpenRouterClient(api_key="k", transport=slow).structured(MergeVerdictOut, system="s", user="u")
    assert slow.calls == 1
    down = Counting(httpx.ConnectError("down"))
    with pytest.raises(llm_mod.LLMTransportError):
        llm_mod.OpenRouterClient(api_key="k", transport=down).structured(MergeVerdictOut, system="s", user="u")
    assert down.calls == llm_mod.RETRY_ATTEMPTS


class Listy(BaseModel):
    names: list[str]
    note: str


def test_stringified_array_is_fixed_without_another_call():
    """약한 모델이 배열을 JSON 문자열로 감싸 보내는 실수는 재호출 없이 고친다."""
    t = FakeTransport(['{"names": "[\\"a\\", \\"b\\"]", "note": "[참고]"}'])
    res = client(t).structured(Listy, system="s", user="u")
    assert res.parsed.names == ["a", "b"] and res.parsed.note == "[참고]"
    assert len(t.calls) == 1


def test_check_failure_is_sent_back_to_the_model():
    """스키마는 맞아도 뜻이 틀리면(없는 번호) 오류 문장을 돌려주고 다시 낸 출력을 받는다."""
    t = FakeTransport(['{"title":"a","count":9}', '{"title":"a","count":2}'])
    res = client(t).structured(Out, system="s", user="u", check=lambda o: "count는 0~3" if o.count > 3 else None)
    assert res.parsed.count == 2 and res.attempts == 2
    assert "count는 0~3" in t.calls[1]["messages"][3]["content"]
    with pytest.raises(StructuredOutputError):
        client(FakeTransport(['{"title":"a","count":9}'])).structured(
            Out, system="s", user="u", check=lambda o: "count는 0~3" if o.count > 3 else None)


def test_mock_provider_replays_repair_with_next_canned_response():
    """mock도 같은 계약 — 틀린 응답 다음에 등록한 응답이 재제출이다(과금 없이 교정 경로를 테스트)."""
    m = MockLLMProvider()
    m.register("Out", Out(title="a", count=9), Out(title="a", count=1))
    res = m.structured(Out, system="s", user="u", check=lambda o: "too big" if o.count > 3 else None)
    assert res.parsed.count == 1 and res.attempts == 2
    assert {"schema": "Out", "repair": "too big"} in m.calls

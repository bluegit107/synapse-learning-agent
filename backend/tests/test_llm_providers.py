"""MockLLMProvider / LocalOllamaProvider — 키 없이 검증하는 멀티 프로바이더 계층 ."""
import json
from dataclasses import dataclass, field

import pytest
from pydantic import BaseModel

from app.core.llm import (
    LocalOllamaProvider,
    MockLLMProvider,
    StructuredOutputError,
    UnsupportedStructuredOutputError,
)


class Out(BaseModel):
    title: str
    count: int


# --- MockLLMProvider ---------------------------------------------------------------------


def test_mock_returns_registered_response():
    p = MockLLMProvider()
    p.register("Out", Out(title="a", count=1))
    res = p.structured(Out, system="s", user="u")
    assert res.parsed.title == "a"
    assert res.model == "mock/canned"


def test_mock_consumes_in_order_then_repeats_last():
    p = MockLLMProvider()
    p.register("Out", Out(title="first", count=1), Out(title="second", count=2))
    got = [p.structured(Out, system="s", user="u").parsed.title for _ in range(4)]
    assert got == ["first", "second", "second", "second"]


def test_mock_raises_when_schema_not_registered():
    p = MockLLMProvider()
    with pytest.raises(StructuredOutputError):
        p.structured(Out, system="s", user="u")


def test_mock_raises_on_type_mismatch():
    class Other(BaseModel):
        x: int

    p = MockLLMProvider()
    p.register("Out", Out(title="a", count=1))
    with pytest.raises(TypeError):
        p.structured(Other, system="s", user="u", schema_name="Out")


def test_mock_records_calls():
    p = MockLLMProvider()
    p.register("Out", Out(title="a", count=1))
    p.structured(Out, system="sys", user="usr")
    assert p.calls == [{"schema": "Out", "system": "sys", "user": "usr", "images": 0}]


# --- LocalOllamaProvider -----------------------------------------------------------------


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
class FakeOllamaTransport:
    contents: list
    status: int = 200
    calls: list = field(default_factory=list)

    def post(self, url, *, json, headers, timeout):
        self.calls.append(json)
        content = self.contents[min(len(self.calls) - 1, len(self.contents) - 1)]
        return FakeResponse(
            self.status,
            {"message": {"content": content}, "prompt_eval_count": 12, "eval_count": 4},
        )


def local(transport, model="gemma4:e2b") -> LocalOllamaProvider:
    return LocalOllamaProvider(model=model, transport=transport)


def test_local_provider_parses_valid_json():
    t = FakeOllamaTransport(['{"title":"a","count":1}'])
    res = local(t).structured(Out, system="s", user="u")
    assert res.parsed.count == 1
    assert res.attempts == 1


def test_local_provider_sends_schema_as_format():
    t = FakeOllamaTransport(['{"title":"a","count":1}'])
    local(t).structured(Out, system="s", user="u")
    assert t.calls[0]["format"]["properties"]["title"]["type"] == "string"


def test_local_provider_repairs_once_then_succeeds():
    t = FakeOllamaTransport(["not json", '{"title":"b","count":2}'])
    res = local(t).structured(Out, system="s", user="u")
    assert res.parsed.count == 2
    assert res.attempts == 2


def test_local_provider_raises_unsupported_after_repair_budget_exhausted():
    t = FakeOllamaTransport(["garbage", "still garbage"])
    with pytest.raises(UnsupportedStructuredOutputError) as exc_info:
        local(t).structured(Out, system="s", user="u")
    assert exc_info.value.model == "gemma4:e2b"
    assert exc_info.value.recommended_models


def test_local_provider_remembers_unsupported_and_skips_retry_on_next_call():
    t = FakeOllamaTransport(["garbage", "still garbage"])
    p = local(t)
    with pytest.raises(UnsupportedStructuredOutputError):
        p.structured(Out, system="s", user="u")
    calls_after_first = len(t.calls)
    with pytest.raises(UnsupportedStructuredOutputError):
        p.structured(Out, system="s", user="u")
    assert len(t.calls) == calls_after_first  # 두 번째 호출은 네트워크를 타지 않았다


def test_local_provider_infra_error_is_plain_structured_error_not_unsupported():
    """모델 미설치 등 인프라 오류는 '구조화 출력 미지원'과 다른 문제다."""
    t = FakeOllamaTransport(['{"title":"a","count":1}'], status=404)
    with pytest.raises(StructuredOutputError) as exc_info:
        local(t).structured(Out, system="s", user="u")
    assert not isinstance(exc_info.value, UnsupportedStructuredOutputError)

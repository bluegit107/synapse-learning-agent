"""온프레미스 LLM 클라이언트 — OpenAI 호환 로컬 서버, json_schema 미지원 서버의 json_object 대체 경로."""
import json

import httpx
from pydantic import BaseModel

from app.core.llm import OPENROUTER_URL, OpenRouterClient


class Out(BaseModel):
    answer: str


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.bodies: list[dict] = []
        self.urls: list[str] = []

    def post(self, url, *, json, headers, timeout):
        self.urls.append(url)
        self.bodies.append(json_copy(json))
        status, payload = self.responses.pop(0)
        return httpx.Response(status, json=payload, request=httpx.Request("POST", url))


def json_copy(x):
    return json.loads(json.dumps(x))


def ok(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}, "model": "qwen-local"}


def test_local_endpoint_has_no_openrouter_fields():
    t = FakeTransport([(200, ok('{"answer": "세마포어"}'))])
    c = OpenRouterClient(api_key="local", model="qwen3", endpoint="http://desk:11434/v1/chat/completions", transport=t)
    r = c.structured(Out, system="s", user="u")
    assert r.parsed.answer == "세마포어"
    assert t.urls == ["http://desk:11434/v1/chat/completions"]
    assert "provider" not in t.bodies[0] and t.bodies[0]["response_format"]["type"] == "json_schema"


def test_server_without_json_schema_falls_back_to_json_mode_once():
    t = FakeTransport([
        (400, {"error": "response_format json_schema not supported"}),
        (200, ok('{"answer": "a"}')),
        (200, ok('{"answer": "b"}')),
    ])
    c = OpenRouterClient(api_key="local", model="strata", endpoint="http://desk:8080/v1/chat/completions", transport=t)
    assert c.structured(Out, system="규칙", user="u").parsed.answer == "a"
    retry = t.bodies[1]
    assert retry["response_format"] == {"type": "json_object"} and "JSON 스키마" in retry["messages"][0]["content"]
    # 다음 호출은 처음부터 json_object 모드(다시 400을 맞지 않는다)
    assert c.structured(Out, system="규칙", user="u2").parsed.answer == "b"
    assert t.bodies[2]["response_format"] == {"type": "json_object"}


def test_openrouter_keeps_require_parameters():
    t = FakeTransport([(200, ok('{"answer": "x"}'))])
    c = OpenRouterClient(api_key="k", model="m", transport=t)
    c.structured(Out, system="s", user="u")
    assert t.urls == [OPENROUTER_URL] and t.bodies[0]["provider"] == {"require_parameters": True}


def test_reasoning_effort_goes_only_to_local_servers():
    # 사고 모델(qwen3.5 등)을 끄는 "none" — 로컬 서버에만 붙이고, OpenRouter로는 보내지 않는다
    t = FakeTransport([(200, ok('{"answer": "x"}')), (200, ok('{"answer": "y"}'))])
    local = OpenRouterClient(api_key="local", model="qwen3.5:9b", endpoint="http://desk:11434/v1/chat/completions",
                             transport=t, reasoning_effort="none")
    local.structured(Out, system="s", user="u")
    remote = OpenRouterClient(api_key="k", model="m", transport=t, reasoning_effort="none")
    remote.structured(Out, system="s", user="u")
    assert t.bodies[0]["reasoning_effort"] == "none"
    assert "reasoning_effort" not in t.bodies[1]

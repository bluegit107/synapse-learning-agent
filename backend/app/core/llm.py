"""LLM 게이트웨이 — 멀티 프로바이더 (됨).

핵심 계약(모든 프로바이더 공통): **구조화 출력만 지원한다.** 자유 텍스트를 반환하는 공개
메서드가 없다. 이유는 I1이다. 자유 텍스트 경로가 하나라도 있으면 인용 검증을 우회하는
코드가 반드시 생긴다.

실패 전략:
  1) response_format=json_schema(strict) 로 요청
  2) 파싱 실패 시 1회 재시도 — 이때 오류 메시지를 프롬프트에 넣어 자가 수정을 유도.
     흔한 실수(배열·객체를 문자열로 감싸 보냄)는 다시 부르지 않고 고쳐 받는다. 호출부가 `check`를 주면
     스키마는 맞아도 뜻이 틀린 출력(없는 번호·빈 전제)도 같은 방식으로 모델에 돌려준다.
  3) 그래도 실패하면 StructuredOutputError를 올린다. 부분 파싱해서 넘어가지 않는다.
     망가진 구조를 억지로 통과시키면 다운스트림(인용 검증)이 무의미해진다.

프로바이더:
  - `OpenRouterClient` — 기본. 실제 품질 검증(품질 게이트)은 이것으로 한다.
  - `MockLLMProvider` — 키 없이 파이프라인 배선을 검증한다. 미리 등록한 캔드 응답만 돌려준다.
  - `LocalOllamaProvider` — 개발자 전용 실험 경로(됨, 제품에 노출하지
    않는다 — BYOK 미제공). 첫 호출에서 스키마 준수 실패가 반복되면
    UnsupportedStructuredOutputError로 구분해 올린다 — 호출자가 "다시 시도"가 아니라
    "다른 모델 추천"을 사용자에게 보여줄 수 있게.

모두 `LLMProvider` 프로토콜(구조적 타이핑) 하나를 따른다 — agents/ 계층은 구체 클래스가
아니라 이 프로토콜에만 의존한다.

이미지 입력(vision 역할): `structured(... images=[ImageInput])`. 이미지를 넣어도 출력은 똑같이
구조화 출력이다 — 쪽 전사·그림 설명도 스키마로 받는다.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


class StructuredOutputError(RuntimeError):
    """모델이 스키마를 만족하는 출력을 내지 못했다. 호출자는 이 항목을 건너뛰고 로깅한다."""


class LLMTransportError(StructuredOutputError):
    """모델 서버에 닿지 못했다(연결·시간 초과·재시도 소진). 출력이 틀린 것과 달리 **다시 하면 될 수 있는** 실패 —
    인제스천은 이 청크를 '끝남'으로 기록하지 않는다(재개 때 다시 처리). StructuredOutputError의 하위라 기존 호출부는 그대로 동작한다."""


# 개발자 전용 로컬(Ollama) 실험 경로용 추천 목록 — 그다음은 OpenRouter(제품 기본 경로).
# "구조화 출력을 지원하지 않습니다" 안내에 같이 노출한다. 제품 설정 화면에는 노출하지 않는다.
RECOMMENDED_STRUCTURED_OUTPUT_MODELS = [
    "qwen2.5:7b-instruct",           # 로컬(Ollama) — JSON 스키마 강제 출력 안정적으로 지원
    "llama3.1:8b-instruct",          # 로컬(Ollama)
    "anthropic/claude-sonnet-4.5",   # OpenRouter
]


class UnsupportedStructuredOutputError(StructuredOutputError):
    """프로바이더가 구조화 출력(JSON Schema)을 아예 지원하지 않을 때 올린다.

    일반 StructuredOutputError(일시적 실패, 재시도 가능)와 구분해야 호출자가
    "다시 시도하세요"가 아니라 "다른 모델을 선택하세요"를 사용자에게 보여줄 수 있다.
    로컬 프로바이더가 첫 호출에서 이를 감지하는 용도로 쓴다.
    """

    def __init__(self, model: str, detail: str = ""):
        self.model = model
        self.recommended_models = list(RECOMMENDED_STRUCTURED_OUTPUT_MODELS)
        msg = (
            f"모델 '{model}'은(는) 구조화 출력(JSON Schema)을 지원하지 않습니다. "
            f"다음 모델을 대신 시도해보세요: {', '.join(self.recommended_models)}"
        )
        if detail:
            msg += f" (원인: {detail})"
        super().__init__(msg)


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 사고(reasoning) 토큰 — completion_tokens에 이미 포함되어 출력 단가로 과금된다. 따로 세서 사고가 켜졌는지 본다(0.7)
    reasoning_tokens: int = 0
    # 프롬프트 캐시에서 읽은 입력 토큰(prompt_tokens에 포함). 비용 계산은 여전히 전부 정가로 센다(상한은 넉넉한 쪽으로) — 이 수는 관찰용
    cached_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.reasoning_tokens + other.reasoning_tokens,
            self.cached_tokens + other.cached_tokens,
        )


def _usage(data: dict) -> Usage:
    """OpenAI 호환 응답의 usage. 사고 토큰은 completion_tokens_details.reasoning_tokens(OpenRouter·OpenAI)."""
    u = data.get("usage") or {}
    details = u.get("completion_tokens_details") or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return Usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), details.get("reasoning_tokens") or 0, cached)


def _with_prompt_cache(model: str, messages: list[dict]) -> list[dict]:
    """Anthropic 모델(OpenRouter)이면 시스템 메시지에 캐시 표시를 붙인다 — 도구 정의 + 시스템 프롬프트가 캐시 앞부분이 되어,
    같은 질문의 다음 걸음·5분 안의 다음 질문은 그 부분을 정가의 10%로 읽는다(11-16 검토: 걸음마다 전부 다시 보냈다).
    1024토큰보다 짧으면 Anthropic이 캐시하지 않을 뿐 해는 없다. 다른 모델(Gemini·OpenAI)은 자동 캐시라 손대지 않는다.
    받은 목록은 바꾸지 않는다(도구 루프가 같은 목록에 계속 덧붙인다)."""
    if not model.startswith("anthropic/") or not messages or messages[0].get("role") != "system" \
            or not isinstance(messages[0].get("content"), str):
        return messages
    first = {**messages[0], "content": [{"type": "text", "text": messages[0]["content"], "cache_control": {"type": "ephemeral"}}]}
    return [first, *messages[1:]]


@dataclass
class LLMResult:
    parsed: BaseModel
    usage: Usage
    model: str
    attempts: int = 1


class Transport(Protocol):
    """HTTP 경계. 테스트에서 가짜 구현을 주입하기 위해 존재한다."""

    def post(self, url: str, *, json: dict, headers: dict, timeout: float) -> httpx.Response: ...


@dataclass(frozen=True)
class ImageInput:
    """LLM에 넣는 이미지 한 장(쪽 렌더링·그림·업로드 이미지). 바이트 그대로 들고 다니고 보낼 때만 인코딩한다."""
    data: bytes
    mime: str = "image/png"

    def base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{self.base64()}"


def _user_content(user: str, images: Sequence[ImageInput]) -> str | list[dict]:
    """OpenAI 호환 메시지의 user content — 이미지가 없으면 지금처럼 문자열, 있으면 [글, 이미지…] 배열."""
    if not images:
        return user
    return [{"type": "text", "text": user},
            *({"type": "image_url", "image_url": {"url": im.data_url()}} for im in images)]


@dataclass(frozen=True)
class ToolCall:
    """모델이 고른 도구 호출 하나. arguments는 모델이 낸 JSON 문자열 그대로 — 검증은 도구 등록부가 한다(core/tools)."""
    id: str
    name: str
    arguments: str


@dataclass
class ToolStep:
    """도구 호출 한 걸음. content는 모델의 생각·초안 글 — 사용자에게 그대로 보이지 않는다(최종 답은
    작성 단계의 구조화 출력과 인용 검증을 지나야 한다). tool_calls가 비면 모델이 도구를 더 부르지 않은 것."""
    tool_calls: list[ToolCall]
    content: str
    usage: Usage
    model: str


# 스키마 검증을 통과한 출력의 뜻 검사 — 문제가 있으면 모델에게 돌려줄 오류 문장, 없으면 None
Check = Callable[[Any], str | None]


class LLMProvider(Protocol):
    """agents/ 계층이 의존하는 유일한 인터페이스. 구체 프로바이더를 몰라도 된다.

    구조적 타이핑(structural typing)이라 OpenRouterClient/MockLLMProvider/LocalOllamaProvider가
    이 클래스를 상속할 필요는 없다 — 같은 모양의 `structured()`만 가지면 된다.
    """

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        schema_name: str | None = None,
        temperature: float = 0.0,
        max_repair_attempts: int = 1,
        images: Sequence[ImageInput] = (),
        check: Check | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult: ...


@dataclass
class OpenRouterClient:
    api_key: str
    model: str = "anthropic/claude-sonnet-4.5"
    transport: Transport | None = None
    timeout: float = 120.0
    # OpenRouter 순위표에 앱을 노출하고 싶지 않으면 비워둔다.
    referer: str = ""
    title: str = "Synapse"
    # 누적 사용량. 인제스천 배치의 비용을 추적하는 데 쓴다.
    total_usage: Usage = field(default_factory=Usage)
    # 온프레미스: 같은 클라이언트로 OpenAI 호환 로컬 서버(Ollama·llama.cpp server·vLLM·Strata)에 붙는다.
    # endpoint = …/v1/chat/completions. OpenRouter 전용 필드(provider.require_parameters)는 로컬에선 뺀다.
    endpoint: str = OPENROUTER_URL
    # 서버가 json_schema 강제 출력을 거절하면(400) json_object 모드 + 스키마를 프롬프트에 넣어 재시도한다.
    # 검증은 그대로 pydantic이 한다 — 형식이 틀리면 자가 수정 턴, 그래도 틀리면 실패(조용히 통과시키지 않는다).
    _json_fallback: bool = field(default=False, init=False, repr=False)
    # 사고 강도(none|low|medium|high, 비우면 서버·공급자 기본값). 로컬 서버엔 reasoning_effort로,
    # OpenRouter엔 reasoning.effort로 보낸다 — 사고 토큰은 출력 단가로 과금되므로 대량 역할은 명시적으로 끈다(0.7)
    reasoning_effort: str = ""

    @property
    def is_openrouter(self) -> bool:
        return self.endpoint == OPENROUTER_URL

    def _headers(self) -> dict:
        h = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        if self.referer:
            h["HTTP-Referer"] = self.referer
        if self.title:
            h["X-Title"] = self.title
        return h

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        schema_name: str | None = None,
        temperature: float = 0.0,
        max_repair_attempts: int = 1,
        images: Sequence[ImageInput] = (),
        check: Check | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        """스키마를 만족하는 결과만 반환한다.

        require_parameters=true를 붙이는 이유: OpenRouter는 여러 프로바이더로 라우팅하는데,
        json_schema를 지원하지 않는 프로바이더로 라우팅되면 조용히 자유 텍스트가 돌아온다.
        이 플래그가 그런 프로바이더를 후보에서 제외한다.
        """
        name = schema_name or schema.__name__
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": _user_content(user, images)},
            ],
            "temperature": temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": name,
                    "strict": True,
                    "schema": _strictify(schema.model_json_schema()),
                },
            },
        }
        self._apply_reasoning(body)
        if max_tokens:   # 출력 상한 — 같은 말을 되풀이하는 폭주 출력(실측 한 번에 4만 토큰·$0.10)이 비용을 키우지 않게
            body["max_tokens"] = max_tokens
        if self.is_openrouter:
            body["provider"] = {"require_parameters": True}
            body["messages"] = _with_prompt_cache(self.model, body["messages"])
        if self._json_fallback:
            _to_json_mode(body, schema)

        usage = Usage()
        last_error = ""
        for attempt in range(1, max_repair_attempts + 2):
            raw, turn_usage, used_model = self._call(body)
            usage = usage + turn_usage
            try:
                parsed = _parse(schema, raw, check)
            except (ValidationError, ValueError) as exc:
                last_error = str(exc)[:800]
                if attempt > max_repair_attempts:
                    break
                # 자가 수정 턴: 모델에게 자기 출력과 오류를 함께 보여준다.
                body["messages"] = body["messages"][:2] + [
                    {"role": "assistant", "content": raw},
                    {
                        "role": "user",
                        "content": (
                            "위 출력이 검증에 실패했습니다. 오류:\n"
                            f"{last_error}\n\n"
                            "설명 없이 스키마를 만족하는 JSON만 다시 출력하세요."
                        ),
                    },
                ]
                continue

            self.total_usage = self.total_usage + usage
            return LLMResult(parsed=parsed, usage=usage, model=used_model, attempts=attempt)

        self.total_usage = self.total_usage + usage
        raise StructuredOutputError(f"schema {name} not satisfied after {attempt} attempts: {last_error}")

    def tool_step(self, messages: list[dict], tools: list[dict], *, temperature: float = 0.0,
                  tool_choice: str | None = None, max_tokens: int | None = None) -> ToolStep:
        """도구 호출 한 걸음(OpenAI 호환 tools). 사고 강도는 structured와 같은 규칙으로 붙인다(_apply_reasoning).
        max_tokens: 걸음의 글은 답에 쓰지 않으므로 짧게 자른다 — 모델이 관찰 뒤 도구 없이 답 전체를 써서 걸음 하나가 10초·528토큰을
        썼다(OS 2장 실측 2026-10-14). 답은 작성 단계가 따로 쓴다.
        tool_choice="required"면 도구를 반드시 부르게 한다(지원하지 않는 서버는 무시 — 그래서 하네스는 도구 목록도 좁힌다).
        실패(전송·4xx·깨진 응답)는 StructuredOutputError — 호출부(agents/assistant)가 루프를 멈추고 작성 단계로 간다."""
        msgs = _with_prompt_cache(self.model, messages) if self.is_openrouter else messages
        body: dict[str, Any] = {"model": self.model, "messages": msgs, "tools": tools, "temperature": temperature}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if tool_choice:
            body["tool_choice"] = tool_choice
        self._apply_reasoning(body)
        if self.is_openrouter:
            body["provider"] = {"require_parameters": True}   # tools를 모르는 프로바이더로 라우팅되지 않게
        resp = self._post_with_retry(body)
        if resp.status_code >= 400:
            raise StructuredOutputError(f"llm {resp.status_code}: {resp.text[:300]}")
        try:
            data = resp.json()
            if "error" in data:
                raise StructuredOutputError(f"openrouter error: {str(data['error'])[:300]}")
            msg = data["choices"][0]["message"]
            calls = [ToolCall(str(c.get("id") or f"call_{i}"), c["function"]["name"], c["function"].get("arguments") or "{}")
                     for i, c in enumerate(msg.get("tool_calls") or [])]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise StructuredOutputError(f"tool step malformed response: {exc}"[:300]) from exc
        usage = _usage(data)
        self.total_usage = self.total_usage + usage
        return ToolStep(calls, msg.get("content") or "", usage, data.get("model", self.model))

    def _apply_reasoning(self, body: dict) -> None:
        if not self.reasoning_effort:
            return
        if self.is_openrouter:
            body["reasoning"] = {"effort": self.reasoning_effort}
        else:
            body["reasoning_effort"] = self.reasoning_effort

    def _post_with_retry(self, body: dict) -> httpx.Response:
        """레이트리밋(429)·일시적 서버 오류(5xx)·네트워크 오류는 지수 백오프로 재시도한다.

        재시도 없이 바로 포기하면 그 청크/원자문서가 조용히 빠진다(인제스천은 실패 항목을 건너뛰므로)
        — 업로드가 몰릴 때 데이터가 듬성듬성 사라지는 것보다 몇 초 늦는 편이 낫다.
        """
        last_exc: Exception | None = None
        for attempt in range(RETRY_ATTEMPTS):
            try:
                if self.transport is not None:
                    resp = self.transport.post(self.endpoint, json=body, headers=self._headers(), timeout=self.timeout)
                else:
                    with httpx.Client() as client:
                        resp = client.post(self.endpoint, json=body, headers=self._headers(), timeout=self.timeout)
            except httpx.ReadTimeout as exc:
                # 응답을 기다리다 시간이 다 됐다 = 서버는 이미 생성 중이었다. 다시 보내면 같은 시간을 또 기다리고(로컬: 상한 × 재시도),
                # 과금 API면 이미 생성·과금된 요청을 한 번 더 보낸다 — 재시도하지 않는다(코드 리뷰 2026-10-12, 벤치에서 30분 실측)
                raise LLMTransportError(f"llm read timeout after {self.timeout:.0f}s") from exc
            except httpx.HTTPError as exc:   # 연결 실패·연결 시간 초과 등 — 요청이 서버에 닿지 않았으니 다시 보내도 안전
                last_exc = exc
            else:
                if resp.status_code not in RETRYABLE_STATUS or attempt == RETRY_ATTEMPTS - 1:
                    return resp
            time.sleep(RETRY_BASE_SECONDS * (2 ** attempt))
        raise LLMTransportError(f"openrouter transport error: {type(last_exc).__name__}: {last_exc}"[:300])

    def _call(self, body: dict) -> tuple[str, Usage, str]:
        # 네트워크 오류·타임아웃·깨진 응답도 전부 StructuredOutputError로 올린다 — 호출부(인제스천·QA·
        # 카드생성)는 이 예외 하나만 잡아 "이 항목만 건너뛰기"로 처리한다. httpx 예외가 그대로 새면
        # 파이프라인의 나머지 단계(카드·그래프 지표)가 통째로 멈췄다.
        resp = self._post_with_retry(body)
        if resp.status_code == 400 and not self.is_openrouter and not self._json_fallback and "response_format" in body:
            # 로컬 서버가 json_schema를 모른다 → 이후 호출은 json_object 모드로(한 번만 판단)
            self._json_fallback = True
            schema_body = dict(body)
            _to_json_mode(schema_body, None)
            body.clear()
            body.update(schema_body)
            resp = self._post_with_retry(body)
        if resp.status_code >= 400:
            raise StructuredOutputError(f"llm {resp.status_code}: {resp.text[:300]}")
        try:
            data = resp.json()
            if "error" in data:
                # OpenRouter는 200과 함께 error 본문을 돌려주는 경우가 있다.
                raise StructuredOutputError(f"openrouter error: {str(data['error'])[:300]}")
            content = data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise StructuredOutputError(f"openrouter malformed response: {exc}"[:300]) from exc
        return content, _usage(data), data.get("model", body["model"])


def _to_json_mode(body: dict, schema: type[BaseModel] | None) -> None:
    """json_schema 강제 출력을 지원하지 않는 서버용: json_object 모드 + 스키마를 시스템 프롬프트 끝에 붙인다."""
    rf = body.get("response_format") or {}
    spec = rf.get("json_schema", {}).get("schema") if rf.get("type") == "json_schema" else None
    if spec is None and schema is not None:
        spec = _strictify(schema.model_json_schema())
    body["response_format"] = {"type": "json_object"}
    if spec is not None and body.get("messages"):
        sys_msg = body["messages"][0]
        if "JSON 스키마" not in sys_msg["content"]:
            sys_msg["content"] += "\n\n출력은 아래 JSON 스키마를 만족하는 JSON 하나만(설명·코드펜스 없이):\n" + json.dumps(spec, ensure_ascii=False)


RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_ATTEMPTS = 3
RETRY_BASE_SECONDS = 1.0


def _parse[T: BaseModel](schema: type[T], raw: str, check: Check | None) -> T:
    """원문 → 스키마 객체. 실패하면 ValueError(ValidationError 포함) — 호출부가 자가 수정 턴으로 돌린다."""
    text = _strip_fences(raw)
    try:
        parsed = schema.model_validate_json(text)
    except ValidationError as exc:
        fixed = _unwrap_json_strings(text)
        if fixed is None:
            raise
        try:
            parsed = schema.model_validate(fixed)
        except ValidationError:
            raise exc from None
    if check is not None and (problem := check(parsed)):
        raise ValueError(problem)
    return parsed


def _unwrap_json_strings(text: str) -> Any | None:
    """배열·객체를 JSON 문자열로 한 번 더 감싸 보낸 값(예: 목록 자리에 "[...]" 문자열)을 풀어 준다. 고친 것이 없으면 None.

    약한 모델이 자주 하는 실수라 재호출(비용·지연) 없이 고친다. 원래 검증이 실패했을 때만 쓰므로,
    진짜 문자열 필드가 우연히 '['로 시작해도 정상 출력에는 손대지 않는다."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    changed = False

    def walk(v: Any) -> Any:
        nonlocal changed
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str) and v.strip()[:1] in ("[", "{"):
            try:
                inner = json.loads(v)
            except ValueError:
                return v
            if isinstance(inner, (list, dict)):
                changed = True
                return walk(inner)
        return v

    out = walk(data)
    return out if changed else None


def _strip_fences(text: str) -> str:
    """```json 펜스를 제거한다. strict 모드에서도 일부 프로바이더가 붙여 보낸다."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1] if "\n" in t else t
        t = t.removesuffix("```")
    return t.strip()


def _strictify(schema: dict[str, Any]) -> dict[str, Any]:
    """OpenAI 계열 strict 모드 요구사항을 충족시킨다.

    모든 object에 additionalProperties: false가 있어야 하고, properties의 모든 키가
    required에 있어야 한다. pydantic의 기본 JSON 스키마는 이를 만족하지 않는다.
    """
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    if out.get("type") == "object" or "properties" in out:
        out["additionalProperties"] = False
        props = out.get("properties", {})
        if props:
            out["required"] = list(props.keys())
    for key in ("properties", "$defs", "definitions"):
        if key in out and isinstance(out[key], dict):
            out[key] = {k: _strictify(v) for k, v in out[key].items()}
    for key in ("items", "additionalItems"):
        if key in out and isinstance(out[key], dict):
            out[key] = _strictify(out[key])
    for key in ("anyOf", "oneOf", "allOf"):
        if key in out and isinstance(out[key], list):
            out[key] = [_strictify(v) for v in out[key]]
    return out


@dataclass
class MockLLMProvider:
    """미리 등록해둔 캔드 응답만 돌려준다. 네트워크도, API 키도 필요 없다.

    용도: OPENROUTER_API_KEY 없이 파이프라인 배선(파싱→언어감지→분해→임베딩→upsert)이
    끝까지 도는지 확인한다. 실제 분해 품질 검증(품질 게이트, 문서 20개 육안 검수)은
    이것으로 대체할 수 없다 — 그건 반드시 진짜 모델로 해야 한다.

    schema.__name__(또는 schema_name)별로 응답 리스트를 등록한다. 리스트를 순서대로
    소비하다가 바닥나면 마지막 응답을 반복한다 — 청크가 여러 개라 같은 스키마를 여러 번
    호출해도 캔드 응답 하나만 등록해두면 충분하도록.
    """

    model: str = "mock/canned"
    responses: dict[str, list[BaseModel]] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    _cursor: dict[str, int] = field(default_factory=dict, repr=False)
    _steps: list = field(default_factory=list, repr=False)

    def register(self, schema_name: str, *instances: BaseModel) -> None:
        self.responses.setdefault(schema_name, []).extend(instances)

    def register_steps(self, *steps: list[ToolCall] | str) -> None:
        """도구 호출 걸음을 차례로 등록한다. 리스트 = 그 걸음의 도구 호출들, 문자열 = 도구 없이 글만(루프 끝)."""
        self._steps.extend(steps)

    def tool_step(self, messages: list[dict], tools: list[dict], *, temperature: float = 0.0,
                  tool_choice: str | None = None, max_tokens: int | None = None) -> ToolStep:
        self.calls.append({"tool_step": len(messages), "tools": [t["function"]["name"] for t in tools], "tool_choice": tool_choice})
        step = self._steps.pop(0) if self._steps else ""
        if isinstance(step, str):
            return ToolStep([], step, Usage(0, 0), self.model)
        return ToolStep(list(step), "", Usage(0, 0), self.model)

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        schema_name: str | None = None,
        temperature: float = 0.0,
        max_repair_attempts: int = 1,
        images: Sequence[ImageInput] = (),
        check: Check | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        name = schema_name or schema.__name__
        self.calls.append({"schema": name, "system": system, "user": user, "images": len(images)})
        queue = self.responses.get(name)
        if not queue:
            raise StructuredOutputError(
                f"MockLLMProvider: '{name}'에 등록된 캔드 응답이 없습니다 — register()로 먼저 등록하세요"
            )
        # check가 있으면 진짜 프로바이더처럼 되돌린다 — 틀린 응답 다음에 등록한 응답이 '다시 낸 출력'이다
        for attempt in range(1, max_repair_attempts + 2):
            idx = min(self._cursor.get(name, 0), len(queue) - 1)
            self._cursor[name] = idx + 1
            parsed = queue[idx]
            if not isinstance(parsed, schema):
                raise TypeError(f"등록된 응답이 {schema.__name__} 인스턴스가 아닙니다: {type(parsed).__name__}")
            problem = check(parsed) if check is not None else None
            if not problem:
                return LLMResult(parsed=parsed, usage=Usage(0, 0), model=self.model, attempts=attempt)
            self.calls.append({"schema": name, "repair": problem})
        raise StructuredOutputError(f"schema {name} not satisfied after {attempt} attempts: {problem}")


@dataclass
class LocalOllamaProvider:
    """Ollama `/api/chat`의 `format`(JSON Schema 강제 출력)을 구조화 출력 프로바이더로 감싼다.

    개발자 전용 실험 경로다(됨, 제품에 노출하지 않는다) — OpenRouter
    키 없이도 인제스천 배선을 돌려보고 싶은 개발 세션을 위한 확장점이지, 사용자에게 제공하는
    로컬 티어가 아니다. 모든 로컬 모델이 스키마 강제 출력을 잘 지키는 것은 아니므로, 첫 호출에서
    반복 실패하면 이후 호출은 재시도 없이 곧바로 UnsupportedStructuredOutputError를 올린다
    (모델 로딩만 수십 초 걸릴 수 있는데, 안 될 걸 알면서 매번 그 비용을 또 치르지 않는다).
    """

    model: str
    base_url: str = "http://localhost:11434"
    timeout: float = 180.0  # 콜드 스타트(모델 최초 로딩)가 느릴 수 있다
    transport: Transport | None = None
    total_usage: Usage = field(default_factory=Usage)
    _capability_known: bool = field(default=False, init=False, repr=False)
    _supported: bool = field(default=True, init=False, repr=False)

    def _client(self) -> Transport:
        return self.transport or httpx.Client()

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        schema_name: str | None = None,
        temperature: float = 0.0,
        max_repair_attempts: int = 1,
        images: Sequence[ImageInput] = (),
        check: Check | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        if self._capability_known and not self._supported:
            raise UnsupportedStructuredOutputError(self.model, detail="이전 호출에서 이미 미지원으로 확인됨")

        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                # Ollama /api/chat은 이미지를 메시지의 images(base64 목록)로 받는다
                {"role": "user", "content": user, **({"images": [im.base64() for im in images]} if images else {})},
            ],
            "format": _strictify(schema.model_json_schema()),
            "options": {"temperature": temperature, **({"num_predict": max_tokens} if max_tokens else {})},
            "stream": False,
        }

        usage = Usage()
        last_error = ""
        attempt = 1
        for attempt in range(1, max_repair_attempts + 2):
            content, turn_usage = self._call(body)
            usage = usage + turn_usage
            try:
                parsed = _parse(schema, content, check)
            except (ValidationError, ValueError) as exc:
                last_error = str(exc)[:800]
                if attempt > max_repair_attempts:
                    break
                body["messages"] = body["messages"][:2] + [
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": (
                            "위 출력이 검증에 실패했습니다. 오류:\n"
                            f"{last_error}\n\n"
                            "설명 없이 스키마를 만족하는 JSON만 다시 출력하세요."
                        ),
                    },
                ]
                continue

            self._capability_known = True
            self._supported = True
            self.total_usage = self.total_usage + usage
            return LLMResult(parsed=parsed, usage=usage, model=self.model, attempts=attempt)

        # 스키마 강제(format)를 걸었는데도 반복 실패 — 이 모델이 구조화 출력을 못 지킨다고 판단한다.
        # (연결 실패·모델 미설치 같은 인프라 오류는 _call()에서 별도로 StructuredOutputError를 올린다.)
        self._capability_known = True
        self._supported = False
        self.total_usage = self.total_usage + usage
        raise UnsupportedStructuredOutputError(
            self.model, detail=f"{attempt}회 시도 후에도 스키마 불충족: {last_error}"
        )

    def _call(self, body: dict) -> tuple[str, Usage]:
        try:
            resp = self._client().post(
                f"{self.base_url}/api/chat", json=body, headers={}, timeout=self.timeout
            )
        except httpx.HTTPError as exc:
            raise StructuredOutputError(f"ollama 연결 실패: {exc}") from exc
        if resp.status_code >= 400:
            # 모델 미설치 등 인프라 오류. "구조화 출력 미지원"과는 다른 문제라 구분해서 올린다.
            raise StructuredOutputError(f"ollama {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        message = data.get("message") or {}
        content = message.get("content") or ""
        usage = Usage(data.get("prompt_eval_count", 0), data.get("eval_count", 0))
        return content, usage


def build_llm_provider(kind: str, **kwargs: Any) -> LLMProvider:
    if kind == "openrouter":
        return OpenRouterClient(**kwargs)
    if kind == "mock":
        return MockLLMProvider(**kwargs)
    if kind == "ollama_local":
        return LocalOllamaProvider(**kwargs)
    raise ValueError(f"unknown llm provider: {kind}")

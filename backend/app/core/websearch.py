"""웹 검색 포트(0046) — 학습 도우미의 web_search 도구가 이 프로토콜에만 의존한다.

결과(WebResult)는 답 작성 단계에서 W# 근거가 된다. 발췌(snippet)가 곧 검증 기준 문장이므로 공급자 구현은
페이지 요약을 지어내지 않고 공급자가 준 발췌를 그대로 넣는다.

구현:
  - `NoWebSearch` — 끔(기본). 빈 결과. 도구 등록부는 이 경우 web_search를 내놓지 않는다(4단계).
  - `MockWebSearch` — 네트워크 없이 질의에서 결정적으로 만든 결과. 배선·화면 확인용이다(내용은 의미 없음).
  - `OpenRouterWebSearch` — LLM·임베딩과 같은 OpenRouter 키로. 채팅 호출 하나에 OpenRouter 서버 도구(`openrouter:web_search`,
    Exa 엔진)를 붙이고, 답 글은 버리고 응답의 `url_citation` 주석(제목·주소·발췌)만 결과로 쓴다 — 답은 우리 작성·검증 단계가 쓴다.
    모델이 검색을 건너뛰면(서버 도구는 모델이 고른다) 늘 한 번 검색하는 옛 web 플러그인으로 한 번 더. 비용 = 검색 단가 + 토큰(`last_cost_usd`).
  - 로컬 전환 때는 SearXNG 같은 자체 호스팅 구현을 같은 프로토콜로 붙인다.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol

import httpx


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str
    snippet: str


class WebSearchProvider(Protocol):
    name: str

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]: ...


@dataclass
class NoWebSearch:
    name: str = "none"

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]:
        return []


@dataclass
class MockWebSearch:
    """같은 질의에는 늘 같은 결과 — 테스트가 결과에 기대어도 흔들리지 않게."""
    name: str = "mock/web"
    results_per_query: int = 3

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]:
        q = " ".join(query.split())
        if not q:
            return []
        key = hashlib.sha1(q.encode("utf-8")).hexdigest()[:8]
        n = max(0, min(max_results, self.results_per_query))
        return [WebResult(title=f"{q} — 모의 결과 {i + 1}", url=f"https://example.org/mock/{key}/{i + 1}",
                          snippet=f"{q}에 대한 모의 검색 발췌 {i + 1}입니다.") for i in range(n)]


SEARCH_PROMPT = ("You are a search helper. Always run one web search for the user's query (keep the query's language), "
                 "then list every source you found as '- [title](url)' lines. Do not answer from memory.")
SNIPPET_CHARS = 1200          # 결과 하나의 발췌 상한 — Exa 하이라이트는 2,000~4,000자(… 로 이어 붙임)
EXA_USD_PER_SEARCH = 0.007    # OpenRouter 문서(2026-10): Exa instant·fast·auto 요청당, 10개까지


def _clip(text: str) -> str:
    t = " ".join(text.replace("[...]", " … ").split())
    if len(t) <= SNIPPET_CHARS:
        return t
    cut = t[:SNIPPET_CHARS]
    end = max(cut.rfind(". "), cut.rfind("다. "), cut.rfind("? "))
    return cut[: end + 1] if end > SNIPPET_CHARS // 2 else cut


@dataclass
class OpenRouterWebSearch:
    api_key: str
    model: str = "google/gemini-3-flash-preview"
    engine: str = "exa"
    base_url: str = "https://openrouter.ai/api/v1"
    timeout: float = 45.0
    name: str = field(init=False, default="openrouter/web")
    last_cost_usd: float | None = field(init=False, default=None)

    def _call(self, query: str, max_results: int, *, plugin: bool) -> dict:
        body: dict = {"model": self.model, "max_tokens": 400, "temperature": 0, "usage": {"include": True},
                      "messages": [{"role": "system", "content": SEARCH_PROMPT}, {"role": "user", "content": query}]}
        if plugin:   # 옛 방식 — 늘 한 번 검색한다(서버 도구는 모델이 건너뛸 수 있다)
            body["plugins"] = [{"id": "web", "engine": self.engine, "max_results": max_results}]
        else:
            body["tools"] = [{"type": "openrouter:web_search",
                              "parameters": {"engine": self.engine, "max_results": max_results, "max_total_results": max_results}}]
        res = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions", json=body, timeout=self.timeout,
                         headers={"Authorization": f"Bearer {self.api_key}"})
        res.raise_for_status()
        return res.json()

    @staticmethod
    def parse(data: dict) -> list[WebResult]:
        """응답의 url_citation 주석 → 결과(주소가 같으면 하나, 발췌가 없으면 버린다 — 발췌가 곧 검증 기준이다)."""
        out: list[WebResult] = []
        seen: set[str] = set()
        for ch in data.get("choices") or []:
            for a in (ch.get("message") or {}).get("annotations") or []:
                c = a.get("url_citation") or {}
                url = (c.get("url") or "").strip()
                snippet = _clip(c.get("content") or "")
                if a.get("type") != "url_citation" or not url.startswith("http") or url in seen or not snippet:
                    continue
                seen.add(url)
                out.append(WebResult(title=(c.get("title") or url).strip()[:200], url=url, snippet=snippet))
        return out

    @staticmethod
    def cost(data: dict) -> float | None:
        u = data.get("usage") or {}
        return float(u["cost"]) if isinstance(u.get("cost"), int | float) else None

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]:
        q = " ".join(query.split())
        self.last_cost_usd = None
        if not q:
            return []
        data = self._call(q, max_results, plugin=False)
        costs = [self.cost(data)]
        results = self.parse(data)
        if not results:
            data = self._call(q, max_results, plugin=True)
            costs.append(self.cost(data))
            results = self.parse(data)
        known = [c for c in costs if c is not None]
        self.last_cost_usd = round(sum(known), 6) if known else round(EXA_USD_PER_SEARCH * len(costs), 6)
        return results[:max_results]


def build_web_search_provider(kind: str, **kwargs) -> WebSearchProvider:
    if kind == "none":
        return NoWebSearch()
    if kind == "mock":
        return MockWebSearch(**kwargs)
    if kind == "openrouter":
        return OpenRouterWebSearch(**kwargs)
    raise ValueError(f"unknown web search provider: {kind}")

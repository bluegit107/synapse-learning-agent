"""표기 정규화 — 후보 집계 전의 결정적 전처리.

"같은 표기인가"만 판단한다. "같은 개념인가"(의미적 동일성)는 판단하지 않는다 — 그건 병합 제안의 몫이다.
여기서 같다고 보는 것은 사람이 봐도 판단할 가치가 없는 차이뿐이다:
  - 대소문자: "Fork" / "fork"
  - 단수/복수(영어, 단어마다): "memory leaks" / "memory leak", "processes" / "process"
  - 하이픈·밑줄·공백: "multi-core" / "multicore" / "multi core"
  - 함수 표기 괄호: "fork()" / "fork"
형태소 분석기는 쓰지 않는다. 규칙이 틀려도(예: 불규칙 복수) 결과는 "병합이 안 됨"뿐이고,
서로 다른 개념이 합쳐지는 쪽으로는 틀리지 않도록 규칙을 보수적으로 둔다.
"""
from __future__ import annotations

import re
import unicodedata

_WORD = re.compile(r"[0-9A-Za-zÀ-ɏ]+|[぀-ヿ㐀-鿿가-힣]+")
_CALL_PARENS = re.compile(r"\(\s*\)")
# 복수 규칙을 적용하지 않는 어미·단어 — "status", "analysis", "bus", "class"가 잘리면 안 된다.
_NO_STRIP_SUFFIX = ("ss", "us", "is", "ics", "sis", "ous", "ess", "as", "os")
_INVARIANT = frozenset({
    "series", "species", "news", "means", "this", "its", "yes", "unless", "always", "less", "gas", "alias",
    "canvas", "atlas", "chaos", "windows", "linux", "unix", "dos", "macos", "ios", "cps",
})
_IRREGULAR = {"indices": "index", "vertices": "vertex", "matrices": "matrix", "children": "child", "people": "person",
              "data": "data", "criteria": "criterion", "phenomena": "phenomenon", "analyses": "analysis",
              "theses": "thesis", "hypotheses": "hypothesis", "mice": "mouse", "leaves": "leaf"}


def singularize(word: str) -> str:
    """영어 단어 하나의 보수적 단수형. 소문자 입력을 가정한다. 영어가 아니면 그대로."""
    w = word
    if not w.isascii() or not w.isalpha() or len(w) <= 3 or w in _INVARIANT:
        return w
    if w in _IRREGULAR:
        return _IRREGULAR[w]
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"                      # policies → policy
    if w.endswith(("sses", "shes", "ches", "xes", "zzes")):
        return w[:-2]                            # processes → process, caches → cache? (아래 보정)
    if w.endswith("s") and not w.endswith(_NO_STRIP_SUFFIX):
        return w[:-1]                            # threads → thread, signals → signal
    return w


def _fix_es(word: str, original: str) -> str:
    # "caches" → "cach"가 되지 않게: -ches/-shes는 원형이 -che/-she로 끝나는 경우가 많다(cache, niche).
    # 결정 규칙: 결과가 "ch"/"sh"로 끝나고 원형 후보(+e)가 흔한 명사 패턴이면 e를 되살린다 — 보수적으로 cache만.
    if original.endswith("caches"):
        return original[:-1]
    return word


def tokens(text: str) -> list[str]:
    """정규화 토큰열(소문자, 단수형). 본문 매칭과 후보 키 생성이 같은 토큰화를 써야 빈도가 맞는다."""
    t = unicodedata.normalize("NFKC", text)
    t = _CALL_PARENS.sub("", t).lower()
    out = []
    for m in _WORD.finditer(t):
        w = m.group(0)
        out.append(_fix_es(singularize(w), w))
    return out


def norm_key(term: str) -> str:
    """표기 정규화 키. 같은 키 = 표기만 다른 같은 용어.

    토큰을 구분자 없이 잇는다 — "multi-core" / "multi core" / "multicore"가 같은 키가 된다.
    본문 매칭(`ngram_keys(tokens(body))`)과 반드시 같은 토큰화를 쓴다 — 다르면 빈도가 어긋난다.
    """
    return "".join(tokens(term))


def ngram_keys(toks: list[str], max_n: int = 4) -> set[str]:
    """토큰열의 모든 1..max_n-gram 키 — norm_key와 같은 방식(구분자 없이 이음)이라 집합 조회로 매칭된다."""
    keys: set[str] = set()
    n = len(toks)
    for i in range(n):
        acc = ""
        for j in range(i, min(n, i + max_n)):
            acc += toks[j]
            keys.add(acc)
    return keys


def pick_display(surfaces: dict[str, int]) -> str:
    """같은 키로 묶인 표기들 중 대표 표기. 가장 많이 쓰인 것 → 동률이면 소문자·짧은 것(일반 명사 표기)."""
    return min(surfaces, key=lambda s: (-surfaces[s], s != s.lower(), len(s), s))

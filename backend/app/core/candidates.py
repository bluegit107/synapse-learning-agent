"""용어 후보 집계 — 원자문서에 "나온 용어"를 LLM 없이 모은다(시작, 2026-11-16 승격 게이트를 뺀 뒤 남은 부분).

입력: 원자문서들(제목·본문·섹션 제목 경로·분해 단계 tag_candidates)과 문서의 제목 목록.
1) 후보 어휘 = 분해 단계 tag_candidates ∪ 통계 키프레이즈(core/extract) ∪ 제목·목차 n-gram.
   통계 후보 중 소문자 단일어는 tag_candidates나 제목에도 있을 때만 받는다(단일 서술어 "allows"·"combined" 거름).
2) 표기 정규화(core/normalize.norm_key) 후 **원자문서 간 등장 빈도**(DF)를 센다 — 본문에 실제로 나오는 원자문서 수.
쓰는 곳: 개념 검수의 '지도에 없는 자주 나온 용어' 제안(core/concept_review, agents/concept_review). 노드는 만들지 않는다 —
그래프 노드·간선·카드 대상은 개념 지도(agents/skeleton)만 정한다. 예전엔 여기서 빈도로 노드를 먼저 만들었고(승격 게이트)
개념 지도가 곧 그것을 걷어 냈다.

순수 함수만 둔다(DB·HTTP 없음).
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from app.core.extract import _STOP, extract_keyword_candidates, is_plausible_entity_name
from app.core.normalize import ngram_keys, norm_key, pick_display, tokens

MAX_TERM_WORDS = 4
# 제목·목차에서 이 단어들 하나만으로는 후보가 되지 않는다(제목에 흔히 붙는 일반어)
_GENERIC = frozenset(["overview", "introduction", "summary", "conclusion", "example", "examples", "review", "basic", "basics", "concept", "concepts", "issue", "issues", "problem", "problems", "solution", "solutions", "approach", "approaches", "implementation", "performance", "analysis", "definition", "definitions", "function", "functions", "program", "programs", "system", "systems", "data", "value", "values", "number", "numbers", "type", "types", "idea", "ideas", "detail", "details", "question", "questions", "answer", "answers", "step", "steps", "method", "methods", "result", "results", "policy", "part", "structure", "view", "model", "models", "code", "error", "errors", "main", "int", "operation", "operations", "variable", "variables", "time", "times", "control", "request", "requests", "access", "input", "output", "state", "states", "size", "sizes", "byte", "bytes", "memory", "information", "level", "levels", "mode", "modes", "form", "forms", "case", "cases", "thing", "multiple", "shared", "specific", "based", "safe", "simple", "general", "common", "single", "different", "possible", "important", "new", "old", "first", "last", "constraint", "constraints", "variant", "variants", "working", "dealing", "naming", "conversion", "loading"])
# 2026-10-07 도메인 검증에서 개념으로 승격된 일반어 — 어느 분야에서도 그 자체로는 학습 개념이 아닌 말만 둔다
# ("process"·"limit"·"growth"·"set"처럼 분야에 따라 핵심 개념인 단어는 넣지 않는다). N2
_GENERAL = frozenset(["effect", "effects", "result", "results", "increase", "increases", "decrease", "decreases", "change", "changes", "impact", "impacts", "role", "use", "uses", "usage", "area", "areas", "group", "groups", "aspect", "aspects", "item", "items", "way", "ways", "fact", "facts", "point", "points", "side", "end", "begin", "start", "figure", "figures", "table", "tables", "section", "sections", "chapter", "chapters", "page", "pages", "note", "notes", "reason", "reasons", "purpose", "purposes", "feature", "features", "amount", "amounts", "kind", "kinds", "sort", "sorts", "lot", "lots", "thing", "things", "matter", "matters", "manner", "instance", "instances", "proof", "derivation", "relation", "relations", "relationship", "relationships", "remark", "remarks", "discussion", "discussions", "summary", "findings", "finding", "evidence", "challenge", "challenges", "advantage", "advantages", "disadvantage", "disadvantages", "benefit", "benefits", "outcome", "outcomes", "trend", "trends", "factor", "factors", "condition", "conditions", "measure", "measures", "term", "terms", "context", "contexts", "category", "categories", "application", "applications", "high", "low", "large", "small", "big", "recent", "current", "major", "minor", "key", "main", "significant", "various", "several", "many", "few", "other", "higher", "lower", "larger", "smaller", "greater", "stronger", "weaker", "faster", "slower", "additional", "further", "overall", "total", "average", "typical", "certain", "possible", "likely", "available", "relevant", "related", "similar", "different", "결과", "효과", "영향", "경우", "방법", "과정", "문제", "사용", "예", "예시", "부분", "내용", "관련", "기본", "요소", "특징", "종류", "단계", "이유", "목적", "장점", "단점", "측면", "조건", "사례", "특성"])
# 동사가 들어간 구는 개념 이름이 아니라 문장 조각이다("offers several advantages", "remains high")
_VERBISH = frozenset(["is", "are", "was", "were", "be", "been", "being", "has", "have", "had", "remains", "remain", "offers", "offer", "shows", "show", "provides", "provide", "demonstrates", "demonstrate", "includes", "include", "allows", "allow", "makes", "make", "increases", "decreases", "leads", "lead", "causes", "become", "becomes", "became", "approaches", "uses", "requires", "require", "helps", "help", "gives", "give", "takes", "take", "seems", "seem", "appears", "appear", "explains", "explain", "describes", "describe"])
_MATH_SYMBOL = re.compile(
    r"^[A-Za-z]{1,2}[_']?\d+[a-z]?$"          #, z0, x1, k_2
    r"|^[A-Za-z]{1,3}\([A-Za-z0-9, ]{1,6}\)$"   # Hn(u), f(x), psi(x)
    r"|^/[^/\s]{1,4}/$"                          # /a/ — 음소 표기
    r"|^[A-Za-z]\s?[=<>±]"                        # x = …, E < V
)
# 코드 식별자(밑줄·호출 괄호·확장자·레지스터·경로). camelCase는 넣지 않는다 — 생물학 표기(sgRNA, dCas9, SARS-CoV-2)가 걸린다
_CODE_IDENT = re.compile(r"_|\w\(\)|\.(c|h|py|js|ts|java|cpp|sh)\b|^%|^/\w|\w/\w+/")
_NUMBER_WORDS = frozenset(["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "first", "second", "third"])
_YEAR = re.compile(r"^(1[5-9]|20)\d\d$")
# 연도가 붙은 구는 사건일 때만 개념이다("2009 recession"은 남고 "2025 growth"는 빠진다)
_EVENTS = frozenset(["recession", "crisis", "crises", "war", "wars", "revolution", "election", "elections", "pandemic", "treaty", "reform", "reforms", "act", "depression"])


@dataclass(frozen=True)
class AtomInput:
    index: int                       # 문서 안 원자문서 순서(order_in_source) — REQUIRES 방향 가설의 근거
    title: str
    body: str
    section_path: tuple[str, ...] = ()
    tag_candidates: tuple[str, ...] = ()


@dataclass
class Candidate:
    key: str
    display: str
    atom_indices: list[int]
    in_heading: bool
    origins: set[str] = field(default_factory=set)   # tag | stat | heading

    @property
    def doc_freq(self) -> int:
        return len(self.atom_indices)


class AtomIndex:
    """원자문서별 정규화 n-gram 키 집합. 용어 등장 판정(DF·멘션)을 전부 이것으로 한다 — 같은 규칙이어야 수가 맞는다."""

    def __init__(self, atoms: list[AtomInput]):
        self.atoms = atoms
        self._keys: dict[int, set[str]] = {}
        self._joined: dict[int, str] = {}
        for a in atoms:
            toks = tokens(f"{a.title}\n{a.body}")
            self._keys[a.index] = ngram_keys(toks, MAX_TERM_WORDS)
            self._joined[a.index] = "".join(toks)

    def contains(self, atom_index: int, key: str) -> bool:
        if key in self._keys[atom_index]:
            return True
        # 한국어는 조사가 붙어("프로세스는") 어절 단위 n-gram으로 안 잡힌다 — 한글이 든 키는 부분문자열로 본다
        return _has_hangul(key) and len(key) >= 2 and key in self._joined[atom_index]

    def atoms_with(self, key: str) -> list[int]:
        return [a.index for a in self.atoms if self.contains(a.index, key)]


def _has_hangul(s: str) -> bool:
    return any("가" <= ch <= "힣" for ch in s)


def _acceptable_term(surface: str) -> bool:
    s = surface.strip()
    if not is_plausible_entity_name(s) or len(s) > 60:
        return False
    words = s.split()
    if len(words) > MAX_TERM_WORDS:
        return False
    low = [w.lower() for w in words]
    if low[0] in _STOP or low[-1] in _STOP or all(w.isdigit() for w in low):
        return False
    if len(words) > 1 and (low[-1].isdigit() or any(len(w) == 1 and w.islower() for w in words)):
        return False          # "mutex 1", "Class 3", "select c", "s stack" — 예제 번호·코드 조각
    if len(words) == 1 and low[0] in _GENERIC:
        return False          # 일반어 하나("function", "data")는 어떤 경로로도 개념 노드가 되지 않는다(허브 노이즈)
    if len(words) == 1 and low[0] in _GENERAL:
        return False          # "effects", "high" — 일반어 하나(N2)
    if len(words) > 1 and all(w in _GENERAL or w in _STOP for w in low):
        return False          # "several advantages" — 일반어로만 된 구(N2). "general solution"처럼 _GENERIC 조합은 남긴다
    if any(w in _VERBISH for w in low) or low[-1] in _GENERAL and low[-1].endswith("er"):
        return False          # "offers several advantages", "remains high", "Impact of Higher" — 문장 조각(N2)
    if any(w.replace(".", "").replace(",", "").isdigit() and not _YEAR.match(w) for w in low) or low[0] in _NUMBER_WORDS:
        return False          # "2 percent", "1 2 billion", "Five years" — 수치·수량 표현(N2). 연도 사건("2009 recession")은 남긴다
    if _YEAR.match(low[0]) and not any(w in _EVENTS for w in low[1:]):
        return False          # "2025 growth", "2027 growth" — 연도 + 일반 지표
    if len(words) > 1 and all(len(w.strip(".")) == 1 for w in words):
        return False          # "U S" — 약자가 끊긴 조각
    if len(words) == 1 and s.islower() and len(s) <= 3:
        return False          # "lel", "up" — OCR 조각·짧은 일반어. 약어(대문자)는 남긴다
    # 기호·변수·코드 식별자는 개념이 아니라 개념의 속성(N3) — 식·함수의 일부로 남는다
    return not (_MATH_SYMBOL.match(s) or _CODE_IDENT.search(s))


def _gerund_led(surface: str) -> bool:
    words = surface.split()
    return len(words) > 1 and words[0].lower().endswith("ing") and len(words[0]) > 5


_ABBR_DEF = re.compile(r"\(([A-Z][A-Za-z0-9&-]{1,9})\)")


def _long_form(short: str, words: list[str]) -> str | None:
    """Schwartz & Hearst(2003) 약어 정의 탐지를 줄인 것 — 약어 글자를 뒤에서부터 앞 단어들 속에서 순서대로 찾고,
    첫 글자는 단어의 시작이어야 한다. 찾은 가장 짧은 꼬리 구를 정식 이름으로 본다."""
    cand = " ".join(words).strip(" ,;:-")
    s_i, l_i = len(short) - 1, len(cand) - 1
    while s_i >= 0:
        c = short[s_i].lower()
        if not c.isalnum():
            s_i -= 1
            continue
        while l_i >= 0 and (cand[l_i].lower() != c or (s_i == 0 and l_i > 0 and cand[l_i - 1].isalnum())):
            l_i -= 1
        if l_i < 0:
            return None
        l_i -= 1
        s_i -= 1
    long = cand[cand.rfind(" ", 0, l_i + 1) + 1:].strip(" ,;:-")
    n = len(long.split())
    return long if 1 < n <= len(short) + 3 and long.lower() != short.lower() else None


def find_abbreviations(texts: list[str]) -> dict[str, str]:
    """본문의 "정식 이름 (약어)" 정의 → {약어: 정식 이름}. 복수형 약어(EMDEs, LICs)는 단수 글자로 맞춘다(N4)."""
    out: dict[str, str] = {}
    for text in texts:
        for m in _ABBR_DEF.finditer(text):
            abbr = m.group(1)
            core = abbr[:-1] if abbr.endswith("s") and abbr[:-1].isupper() else abbr
            if len(core) < 2 or sum(ch.isupper() for ch in core) < 2:
                continue
            words = text[max(0, m.start() - 160):m.start()].split()[-(min(len(core) + 5, len(core) * 2)):]
            long = _long_form(core, words)
            if long and abbr not in out:
                out[abbr] = long
    return out


def heading_keys(headings: list[str]) -> set[str]:
    keys: set[str] = set()
    for h in headings:
        keys |= ngram_keys(tokens(h), MAX_TERM_WORDS)
    return keys


def collect_candidates(
    atoms: list[AtomInput], headings: list[str], stat_top_n: int = 10, forced: list[str] | None = None,
) -> dict[str, Candidate]:
    """후보 어휘 수집 + 원자문서 간 등장 빈도. 키 = norm_key.
    forced: 추출 여부와 무관하게 빈도를 세는 용어(사용자 수동 지정) — 통계 추출이 못 뽑아도 게이트에 올라간다."""
    surfaces: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    origins: dict[str, set[str]] = defaultdict(set)
    tag_keys: set[str] = set()
    for t in forced or ():
        if (k := norm_key(t)):
            surfaces[k][t.strip()] += 1
            origins[k].add("user")
    for a in atoms:
        for t in a.tag_candidates:
            if _acceptable_term(t) and (k := norm_key(t)):
                surfaces[k][t.strip()] += 1
                origins[k].add("tag")
                tag_keys.add(k)
    h_keys = heading_keys(headings)
    for a in atoms:
        for t in extract_keyword_candidates(f"{a.title}\n{a.body}", top_n=stat_top_n):
            if not _acceptable_term(t) or not (k := norm_key(t)):
                continue
            if _has_hangul(t):
                continue      # 한국어는 조사가 어절에 붙어 통계 n-gram이 "연결 요청을" 같은 조각이 된다 — tag/제목 경로만 쓴다
            if len(t.split()) == 1 and not (t.isupper() and len(t) > 1) and k not in tag_keys:
                continue      # 단일어는 약어(TCP, DNS)이거나 분해 단계 LLM이 키워드로 고른 것만 — 서술어·형용사 차단
            if _gerund_led(t) and k not in tag_keys:
                continue      # "Closing Files", "keeping track" — 제목·본문의 행위 서술이지 개념 이름이 아니다
            surfaces[k][t.strip()] += 1
            origins[k].add("stat")
    index = AtomIndex(atoms)
    # 약어는 정식 이름과 한 개념으로(N4): "Low-Income Countries (LICs)". 약어 단독 후보와
    # "Low-Income Countries LICs"처럼 둘이 붙은 n-gram 조각은 지우고, 등장은 둘을 합쳐 센다
    abbrs = find_abbreviations([f"{a.title}\n{a.body}" for a in atoms])
    alias: dict[str, tuple[str, str]] = {}          # 약어 키 → (정식 이름 키, 표시 이름)
    for abbr, long in abbrs.items():
        ak, lk = norm_key(abbr), norm_key(long)
        if ak and lk and is_plausible_entity_name(long) and len(long.split()) <= 7 and (ak in surfaces or lk in surfaces):
            alias[ak] = (lk, f"{long} ({abbr})")
    for ak, (lk, display) in alias.items():
        forms = surfaces.pop(ak, {})
        surfaces[lk][display] += sum(forms.values()) + 1000     # 표시 이름은 "정식 (약어)"가 이긴다
        origins[lk] |= origins.pop(ak, set())
        abbr_tok = tokens(display.rsplit("(", 1)[1].rstrip(")"))
        long_tok = set(tokens(display.rsplit("(", 1)[0]))
        for k in [k for k in surfaces if k != lk]:
            toks = tokens(pick_display(surfaces[k]))
            rest = [t for t in toks if t != abbr_tok[0]] if abbr_tok else toks
            if len(toks) > 1 and abbr_tok and abbr_tok[0] in toks and all(t in long_tok or t in _GENERAL for t in rest):
                surfaces.pop(k)        # "Central Asia ECA", "Low-Income Countries LICs" — 정식 이름에 약어가 붙은 조각
                                       # ("AI preparedness"처럼 다른 뜻이 붙은 것은 남긴다)
            elif len(toks) > 1 and set(toks) < long_tok:
                surfaces.pop(k)        # "Middle East North", "North Africa" — 정식 이름에서 떨어져 나온 조각
    out: dict[str, Candidate] = {}
    for k, forms in surfaces.items():
        hits = index.atoms_with(k)
        for ak, (lk, _) in alias.items():
            if lk == k:
                hits = sorted(set(hits) | set(index.atoms_with(ak)))
        if not hits:
            continue
        in_heading = k in h_keys
        if in_heading:
            origins[k].add("heading")
        out[k] = Candidate(k, pick_display(forms), hits, in_heading, set(origins[k]))
    return out

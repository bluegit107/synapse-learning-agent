"""후보 집계와 승격 게이트 — "나온 것"과 "핵심"을 LLM 없이 가른다(PROBLEM_DEFINITION /P8).

입력: 원자문서들(제목·본문·섹션 제목 경로·분해 단계에서 LLM이 이미 낸 tag_candidates)과 문서의 제목 목록.
1) 후보 어휘 = 분해 단계 tag_candidates ∪ 통계 키프레이즈(core/extract) ∪ 제목·목차 n-gram.
   통계 후보 중 소문자 단일어는 tag_candidates나 제목에도 있을 때만 받는다 — 단일 서술어("allows", "combined")가
   원자문서 빈도 게이트를 쉽게 넘기 때문이다.
2) 표기 정규화(core/normalize.norm_key) 후 **원자문서 간 등장 빈도**(DF)를 센다 — 후보를 낸 원자문서 수가 아니라
   본문에 그 용어가 실제로 나오는 원자문서 수다(후보 추출이 놓친 등장도 센다).
3) 게이트: DF ≥ 임계치  OR  문서 제목·목차에 등장  OR  사용자 수동 지정.
승격 안 된 후보는 여기서 끝난다 — entities 행을 만들지 않으므로 병합 제안 큐 대상에서도 자동으로 빠진다.
본문은 원자문서에 그대로 남아 검색(QA) 대상이다.

순수 함수만 둔다(DB·HTTP 없음).
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.core.extract import _STOP, extract_keyword_candidates, is_plausible_entity_name
from app.core.normalize import ngram_keys, norm_key, pick_display, tokens

if TYPE_CHECKING:
    from app.core.cost import GateOutcome

# 실측 코퍼스(강의 11개, 원자문서 718)에서 "5개 이상 원자문서에 나오는 개념"이 192개(9%)였다 — 뼈대 후보의 규모.
DEFAULT_PROMOTION_THRESHOLD = 5
MAX_TERM_WORDS = 4
# 아주 작은 코퍼스(원자문서 수십 개 — 예시 문서·짧은 메모)에서는 고정 임계치 5가 "원자문서의 상당수에 나와야 핵심"이
# 되어 아무것도 승격되지 않는다. 원자문서 10개당 1씩(최소 2)으로만 낮춘다 — 원자문서 50개 이상이면 설정값 그대로.
# (2026-09-26 1차 재실측: 100개당 1로 두었더니 동시에 처리되는 강의 11개가 전부 임계치 2로 처리돼 개념 1,161개 — 폐기)
ATOMS_PER_THRESHOLD_STEP = 10
MIN_EFFECTIVE_THRESHOLD = 2
# 원자문서 대부분에 나오는 용어는 핵심이 아니라 배경어다("data", "program") — 원자문서가 충분히 많을 때만 적용
MAX_DF_SHARE = 0.5
MIN_ATOMS_FOR_DF_CAP = 40
# 제목·목차 기준 승격에서도 이 단어들 하나만으로는 승격하지 않는다(제목에 흔히 붙는 일반어)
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


@dataclass(frozen=True)
class Promoted:
    key: str
    display: str
    atom_indices: tuple[int, ...]
    reason: str                     # frequency | heading | user
    doc_freq: int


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


def effective_threshold(threshold: int, total_atoms: int) -> int:
    return min(threshold, max(MIN_EFFECTIVE_THRESHOLD, total_atoms // ATOMS_PER_THRESHOLD_STEP))


def promote(
    candidates: dict[str, Candidate],
    *,
    threshold: int = DEFAULT_PROMOTION_THRESHOLD,
    pinned: set[str] | None = None,
    total_atoms: int | None = None,
) -> list[Promoted]:
    """승격 게이트. pinned는 사용자가 수동 지정한 용어(norm_key)."""
    pinned = pinned or set()
    n_atoms = total_atoms if total_atoms is not None else max((max(c.atom_indices) + 1 for c in candidates.values()), default=0)
    cap = int(MAX_DF_SHARE * n_atoms) if n_atoms >= MIN_ATOMS_FOR_DF_CAP else None
    promoted: list[Promoted] = []
    for k, c in candidates.items():
        if k in pinned:
            reason = "user"
        elif cap is not None and c.doc_freq > cap:
            continue
        elif c.doc_freq >= threshold:
            reason = "frequency"
        elif c.in_heading and _heading_worthy(c):
            reason = "heading"
        else:
            continue
        promoted.append(Promoted(k, c.display, tuple(c.atom_indices), reason, c.doc_freq))
    # 한 용어가 다른 승격 용어에 완전히 포함되고 등장 원자문서도 같으면 짧은 쪽이 중복이다
    # ("thread" ⊂ "peer thread"는 둘 다 남지만, "fork function"과 "fork"가 같은 원자문서에만 나오면 긴 쪽을 버린다)
    by_atoms: dict[tuple[int, ...], list[Promoted]] = defaultdict(list)
    for p in promoted:
        by_atoms[p.atom_indices].append(p)
    drop: set[str] = set()
    for group in by_atoms.values():
        for p in group:
            if p.reason == "user":
                continue
            if any(q is not p and q.key in p.key and len(q.key) < len(p.key) for q in group):
                drop.add(p.key)
    return sorted((p for p in promoted if p.key not in drop), key=lambda p: (min(p.atom_indices), p.key))


def _heading_worthy(c: Candidate) -> bool:
    """제목에 나왔다는 것만으로 승격하려면 본문 두 곳 이상에 나오고, 여러 단어 용어·약어이거나 분해 단계 LLM이
    키워드로 골랐어야 한다(슬라이드 제목의 부수 단어 — "Dealing", "Naming" 등 — 를 거른다).
    부사로 시작하는 제목 조각("Explicitly Waiting")은 개념 이름이 아니다(N5)."""
    if c.doc_freq < 2:
        return False
    first = c.display.split()[0].lower()
    if first.endswith("ly") and len(first) > 4:
        return False
    return len(c.display.split()) > 1 or "tag" in c.origins or (c.display.isupper() and len(c.display) > 1)


# 카드는 승격 개념마다 그 개념을 "다루는" 원자문서 몇 개에만 만든다. "언급하는" 원자문서로 하면 대상이 줄지 않는다 —
# 실측에서 원자문서 718개 중 717개가 승격 개념을 하나 이상 언급했다(일반 개념이 거의 모든 슬라이드에 나온다).
CARDS_PER_CONCEPT = 1


def card_targets(promoted: list[Promoted], title_keys: dict[int, set[str]], per_concept: int = CARDS_PER_CONCEPT) -> set[int]:
    """승격 개념 → 기준 원자문서(제목에 그 개념이 나오는 것 우선, 없으면 가장 먼저 나온 것) per_concept개의 합집합.
    (1차 재실측에서 개념당 2개면 카드가 이전보다 많아졌다 — 개념마다 그 개념을 다루는 원자문서 1개가 기본)
    title_keys: 원자문서 index → 제목의 정규화 n-gram 키 집합."""
    out: set[int] = set()
    for p in promoted:
        titled = [i for i in p.atom_indices if p.key in title_keys.get(i, ())]
        picks = (titled or list(p.atom_indices))[:per_concept]
        out.update(picks)
    return out


def title_key_sets(atoms: list[AtomInput]) -> dict[int, set[str]]:
    return {a.index: ngram_keys(tokens(a.title), MAX_TERM_WORDS) for a in atoms}


def gate_outcome(
    promoted: list[Promoted], title_keys: dict[int, set[str]] | None = None, max_concepts_per_atom: int = 8,
) -> GateOutcome:
    """승격 결과의 규모(비용 추정용): 승격 개념 수, 카드 대상 원자문서 수, 함께 나오는 개념 쌍 수."""
    from app.core.cost import GateOutcome

    per_atom: dict[int, int] = defaultdict(int)
    for p in promoted:
        for i in p.atom_indices:
            per_atom[i] += 1
    pairs = sum(min(n, max_concepts_per_atom) * (min(n, max_concepts_per_atom) - 1) // 2 for n in per_atom.values())
    # 실제 관계 판정과 같은 상한(core/relations.cooccurring_pairs) — 빼면 조밀한 문서에서 관계 비용을 2.5배 크게 잡는다
    from app.core.relations import PAIR_BUDGET_MIN, PAIR_BUDGET_PER_CONCEPT

    pairs = min(pairs, max(PAIR_BUDGET_MIN, PAIR_BUDGET_PER_CONCEPT * len(promoted)))
    cards = len(card_targets(promoted, title_keys or {}))
    return GateOutcome(len(promoted), cards, pairs)


def outcome_curve(
    candidates: dict[str, Candidate], thresholds: range, total_atoms: int, title_keys: dict[int, set[str]] | None = None,
) -> dict[int, GateOutcome]:
    """임계치별 승격 규모 — 비용 상한에 맞추려고 임계치를 올릴 때 쓴다(core/cost.fit_to_cap)."""
    return {t: gate_outcome(promote(candidates, threshold=t, total_atoms=total_atoms), title_keys) for t in thresholds}

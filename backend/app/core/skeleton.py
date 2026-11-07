"""학습 골격(S1·S2) — 프롬프트 조립과 근거 검증만 담당한다(순수, DB·HTTP 없음).

S1: 저자 목차 + 원자문서 목록(번호·쪽·제목·앞부분) + 자료 유형 모듈 → LLM 한 번 → SkeletonOut(schemas.py)
S2: 코드가 근거를 확인한다 — 개념 이름/별칭이 근거 원자문서에 실제로 나와야, 관계는 두 개념이 같은 근거에 함께
    나와야 남는다. 통과 못 한 것은 이유와 함께 버린다(조용히 남기지 않는다). 정의 문장의 인용 검증은
    임베딩이 필요해 agents 쪽에서 core/citation.verify로 한다.

근거: (재설계)·(자료 유형 모듈)·(불변식).
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

from app.core.ontology import redundant_edges
from app.schemas import SkeletonOut

# 자료 유형(core/profiles.PROFILES) → S1이 무엇을 "개념"으로 볼지
PROFILE_MODULES: dict[str, str] = {
    "quantitative": (
        "자료 유형: 수리형. 개념 = 법칙·방정식·모형·방법·정리·성질(예: 무한 사각 우물, 노드 정리, 슈팅 방법). "
        "기호·변수(E, ψ, x0)는 개념이 아니라 그 개념의 별칭(aliases)이다. 미분·적분·계수·상수·축·단위처럼 문서가 "
        "가르치지 않고 쓰기만 하는 수학 도구는 background로 내린다. 관계: REQUIRES(유도에 필요), IS_A(특수한 경우), "
        "USED_FOR(방법 → 적용 대상), PART_OF."
    ),
    "theory": (
        "자료 유형: 이론·개념형. 개념 = 기전·이론·분류·도구·정책·지표. 약어는 정식 이름의 별칭이다. "
        "일반 학술어(study, cells, patients, growth, countries)와 문서가 설명하지 않는 질환명·국가명은 개념이 아니다. "
        "보고서·전망 자료라면 개념 = 문서가 설명하는 **분석 개념·기전·정책 수단**(예: tariff pass-through, front-loading, "
        "fiscal space, disinflation)이다. 동향·전망을 요약한 제목('… Outlook', '… Growth', '… Prices', 'Downside Risks', "
        "'… Impact')은 개념이 아니라 주제 제목이나 정의 속 내용이다. "
        "관계: CAUSES(원인 → 결과), IS_A, PART_OF, USED_FOR, CONTRADICTS(대조·상충)."
    ),
    "engineering": (
        "자료 유형: 공학·절차형. 개념 = 구성 요소·알고리즘·절차·자료구조. 코드 식별자·함수 이름은 그 개념의 별칭이다. "
        "언어 문법·일반 프로그래밍 용어는 background로 내린다. 관계: USED_FOR, SEQUENCE(절차 순서), PART_OF, REQUIRES."
    ),
    "history": (
        "자료 유형: 역사·지리형. 개념 = 사건(기간)·시대·인물·장소·제도(법전·문자 체계 등). 정의에 연대를 넣는다. "
        "cities·rulers·trade·people 같은 일반 명사는 문서가 엄밀히 새로 정의할 때만 개념이다. "
        "관계: SEQUENCE(시간 순서), CAUSES, LOCATED_IN(장소), PART_OF."
    ),
    "language": (
        "자료 유형: 언어 습득형. 개념 = 학습자가 써야 할 표현(인사·요청 등, kind=expression)과 문형(문법 규칙, kind=pattern). "
        "**name은 학습 대상 언어의 표현 그 자체**(예: '¿Cómo está usted?', 'Mucho gusto', 'tener — no, no tengo')이고 "
        "설명 언어로 바꾸지 않는다('informal greeting' 같은 설명은 name이 아니라 definition). definition은 뜻과 쓰임. "
        "발음 기호·강세 표기·단원 번호·쪽 머리글·관사 하나 같은 "
        "기능어는 개념이 아니다(background). 관계: REQUIRES, SEQUENCE, CONTRADICTS(바꿔 쓸 수 없는 대조)."
    ),
}
DEFAULT_PROFILE = "theory"

SYSTEM_PROMPT = """당신은 학습 자료 한 편을 처음부터 끝까지 읽고 "이 문서가 무엇을 가르치는가"의 골격을 세우는 도구입니다.
입력은 저자 목차와, 문서를 개념 단위로 나눈 원자문서 목록([A번호] p.쪽 제목 — 앞부분)입니다. 규칙:

1. 핵심은 빈도가 아니라 교수 구조로 정합니다: 목차·정의·유도·학습 목표에서 다루는 것이 핵심입니다. 자주 나오기만 하는 말은 개념이 아닙니다.
2. topics는 **3~7개(절대 7개를 넘지 않음)**, 가르치는 순서대로. 저자 목차의 절이 7개보다 많으면 이어지는 절을 큰 단위로 묶습니다
   (예: 강의 하나 = 주제 하나). 대응하는 저자 목차 제목이 있으면 author_heading에 그대로 씁니다. 문서 끝까지 빠짐없이 덮어야 합니다.
3. 주제마다 concepts는 최대 7개. 문서 전체 개수는 입력 끝의 '분량 기준'을 넘지 않습니다 — 짧은 문서를 억지로 채우지 않습니다. 문서가 실제로 정의·설명·유도하는 것만 넣습니다. 참고문헌·저자·그림 번호·표 번호는 넣지 않습니다.
   name은 교과서 색인에 실릴 **2~6단어의 용어(명사구)**입니다. 성질·명제·결론("X는 Y이다", "Impossibility of …", "… vanishing at …")은
   이름이 아니라 그 성질을 가진 개념의 definition에 넣습니다.
4. 같은 개념의 표기 변형·약어·기호는 하나의 개념으로 묶고 aliases에 넣습니다(예: "energy E", "total energy" → 하나).
5. name은 문서 언어 그대로 씁니다(번역하지 않습니다). 원문에 실제로 나오는 표기를 쓰세요 — 코드가 원자문서 본문에서 그 이름을 찾습니다.
6. definition은 그 개념을 처음 배우는 사람에게 주는 한 문장 정의입니다(문서 언어). 원문 근거로 확인할 수 있는 내용만 씁니다.
7. evidence에는 그 개념을 정의·설명하는 원자문서 번호(A12 → 12)를 1~3개 넣습니다. 목록에 없는 번호를 지어내지 마세요.
8. importance: 그 문서의 학습 목표에 해당하면 core, 핵심을 이해하는 데 필요한 보조 개념이면 support.
9. background에는 문서가 가정하지만 가르치지 않는 선수 지식을 넣습니다(노드로 만들지 않습니다).
10. summary는 이 문서가 가르치는 것을 한 문장으로(문서 언어).
11. 같은 개념을 두 주제에 반복하지 마세요. 가장 먼저 가르치는 주제에 한 번만 둡니다.
12. **모든 출력(summary·topics.title·name·definition)은 문서 언어로 씁니다.** 이 지시문이 한국어여도 영어 문서면 영어로 —
   정의 문장은 원자문서와 대조하는 인용 검증을 거치므로 번역하면 검증이 무너집니다.
"""


@dataclass(frozen=True)
class OutlineItem:
    level: int
    title: str
    page: int | None = None


@dataclass(frozen=True)
class AtomItem:
    """원자문서 한 개. idx는 프롬프트의 A번호(0부터)."""
    idx: int
    title: str
    body: str
    page: int | None = None
    function_tag: str | None = None   # 분해 때 붙인 기능 태그(definition 등) — 근거 원자문서 고르기에 쓴다


def _snippet(text: str, n: int) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


def concept_budget(n_atoms: int) -> tuple[int, int]:
    """문서 분량에 따른 핵심 개념 수(아래, 위). 개념 수는 글 길이보다 천천히 는다(어휘 증가의 Heaps 법칙, β≈0.5) —
    위 = 2.5·√원자문서 수(3~40, 원자문서 수 이하). 예시 문서에 맞춘 고정 숫자가 아니다(2026-10-09: 짧은 메모는 원자마다 노드가 됐고,
    긴 문서는 53개까지 늘었다). 원자 9 → 8 · 28 → 13 · 100 → 25 · 176 → 33 · 250 → 40."""
    hi = max(1, min(n_atoms, 40, max(3, round(2.5 * math.sqrt(max(n_atoms, 1))))))
    return max(1, round(hi * 0.5)), hi


LANG_NAMES = {"en": "English", "ko": "한국어", "es": "Español", "de": "Deutsch", "fr": "Français", "ja": "日本語", "zh": "中文"}


def build_user_prompt(filename: str, profile: str | None, outline: list[OutlineItem], atoms: list[AtomItem],
                      *, lang: str | None = None, max_chars: int = 60_000, brief: str = "") -> str:
    """입력이 max_chars(≈ 토큰 × 3.5)를 넘으면 원자문서 앞부분을 줄여 맞춘다 — 제목은 끝까지 남긴다.
    lang: 문서 언어 코드(SourceDocument.lang). 언어 습득형은 name만 학습 대상 언어, 나머지는 문서 언어."""
    module = PROFILE_MODULES.get(profile or "", PROFILE_MODULES[DEFAULT_PROFILE])
    toc = "\n".join(f"{'  ' * max(0, it.level - 1)}- {it.title}" + (f" (p.{it.page})" if it.page else "")
                    for it in outline) or "(저자 목차 없음 — 원자문서 제목의 흐름으로 판단하세요)"
    head = f"문서: {filename}\n{module}\n\n## 저자 목차\n{toc}\n\n## 원자문서 목록\n"
    # decompose와 같은 이유(규칙만으로는 번역이 새어 나온다 — 2026-10-09 실측: 영어 문서 정의 32/32가 한국어): 출력 언어를 못박는다
    name = LANG_NAMES.get(lang or "")
    fields = "summary·title·definition" if profile == "language" else "summary·title·name·definition"
    extra = " (name은 학습 대상 언어 표현 그대로)" if profile == "language" else ""
    line = f"\n출력 언어: {name} — {fields}을 모두 {name}로 쓰세요(번역 금지){extra}." if name and lang != "ko" else ""
    lo, hi = concept_budget(len(atoms))
    tail = f"\n{line}\n분량 기준: 원자문서 {len(atoms)}개 → 핵심 개념 {lo}~{hi}개(넘지 않음).\n위 문서의 학습 골격을 JSON으로 만드세요.{brief}"
    for n in (220, 160, 110, 70, 40, 0):
        lines = [f"[A{a.idx}]" + (f" p.{a.page}" if a.page else "") + f" {a.title}" + (f" — {_snippet(a.body, n)}" if n else "")
                 for a in atoms]
        body = "\n".join(lines)
        if len(head) + len(body) + len(tail) <= max_chars or n == 0:
            return head + body + tail
    return head + tail  # 도달하지 않음


# --- S2 근거 검증 ---------------------------------------------------------------------------------
_PUNCT = re.compile(r"[\s\-‐‑–—_/·.,;:()\[\]{}'\"`’“”]+")


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).lower()   # 합자 ﬁ→fi·전각
    t = "".join(ch for ch in unicodedata.normalize("NFKD", t) if not unicodedata.combining(ch))  # Schrödinger→schrodinger
    return unicodedata.normalize("NFC", t)   # NFKD가 한글 음절을 자모로 푼 것을 되돌린다


def norm(text: str) -> str:
    """동일성 키(중복·별칭 대조): 접기 + 공백·구두점 제거."""
    return _PUNCT.sub("", _fold(text))


def spaced(text: str) -> str:
    """본문 대조용: 접기 + 구두점을 공백 하나로. 앞뒤에 공백을 붙여 단어 경계 검사를 쉽게 한다."""
    return " " + " ".join(_PUNCT.sub(" ", _fold(text)).split()) + " "


def _names(c) -> list[str]:
    out = [c.name, *c.aliases]
    return [n for n in out if len(norm(n)) >= 2]


def _name_pattern(n: str) -> re.Pattern | None:
    key = spaced(n).strip()
    if not key:
        return None
    # 영어 복수형(eigenvalue ↔ eigenvalues, process ↔ processes)은 같은 이름으로 본다
    stem = key[:-1] if key.endswith("s") and len(key) > 4 and not key.endswith("ss") else key
    tail = r"(?:s|es)?(?![a-z0-9])" if key[-1].isascii() else ""
    return re.compile(r"(?<![a-z0-9가-힣])" + re.escape(stem if tail else key) + tail)


def occurrences(names: list[str], text_spaced: str) -> int:
    return sum(len(p.findall(text_spaced)) for p in (_name_pattern(n) for n in names) if p)


def appears(names: list[str], text_spaced: str) -> bool:
    """이름이 단어 경계를 지켜 나오는가 — "finite square well"이 "infinite square well" 안에서 잡히면 안 된다.
    라틴 문자만 경계를 본다(한국어는 조사가 붙으므로 앞쪽 경계만: "세마포어는"은 맞고 "이진세마포어"는 아니다)."""
    return any(p.search(text_spaced) for p in (_name_pattern(n) for n in names) if p)


_STOP = frozenset(["the", "of", "and", "in", "a", "an", "for", "to", "on", "with", "by", "at", "from", "as", "is", "are", "its", "into", "via", "de", "la", "el", "los", "las", "del", "y", "en"])
_WORDS = re.compile(r"[a-z0-9]+|[가-힣]+")


def _stem(w: str) -> str:
    # 거친 어간: quantized·quantization → "quanti", levels → "level". 대조 전용(표시 이름은 바꾸지 않는다)
    return w[:6] if len(w) >= 7 else (w[:-1] if len(w) > 3 and w.endswith("s") else w)


def content_stems(text: str) -> frozenset[str]:
    return frozenset(_stem(w) for w in _WORDS.findall(_fold(text)) if w not in _STOP and len(w) >= 2)


def grounded(names: list[str], text_spaced: str, text_stems: frozenset[str]) -> bool:
    """이름이 그대로 나오거나, 이름의 핵심 단어(2개 이상)가 같은 원자문서에 모두 나오면 근거가 있다고 본다
    ("quantized energy levels" ↔ "energy levels are quantized"). 한 단어 이름은 그대로 나와야 한다 — 지어낸 개념을 막는 것이 목적."""
    if appears(names, text_spaced):
        return True
    for n in names:
        stems = content_stems(n)
        if len(stems) >= 2 and stems <= text_stems:
            return True
    return False


@dataclass
class VerifiedConcept:
    topic: int
    name: str
    aliases: list[str]
    kind: str
    importance: str
    definition: str
    evidence: list[int]          # 이름(또는 이름의 핵심 단어 전부)이 실제로 나오는 원자문서 번호(검증 후)


@dataclass
class VerifiedRelation:
    source: str
    predicate: str
    target: str
    reason: str
    evidence: list[int]


@dataclass
class VerifiedSkeleton:
    summary: str
    background: list[str]
    topics: list[str]
    author_headings: list[str | None]
    concepts: list[VerifiedConcept]
    relations: list[VerifiedRelation]
    dropped: list[tuple[str, str]] = field(default_factory=list)   # (무엇, 이유)


class AtomIndex:
    """원자문서 본문의 대조용 형태(공백 정규화·어간 집합)를 한 번만 만든다."""

    def __init__(self, atoms: list[AtomItem]):
        self.atoms = {a.idx: a for a in atoms}
        self.texts = {a.idx: spaced(a.title + " " + a.body) for a in atoms}
        self.stems = {a.idx: content_stems(a.title + " " + a.body) for a in atoms}

    def found(self, names: list[str], i: int) -> bool:
        return grounded(names, self.texts[i], self.stems[i])

    def rank_evidence(self, names: list[str], hinted: list[int], k: int = 3) -> list[int]:
        """이름이 나오는 원자문서 중 그 개념을 '정의하는' 곳을 앞으로: 제목에 이름(+4) · 기능 태그 definition(+2) ·
        모델이 지목(+2) · 본문 등장 횟수(최대 +1.5). 같으면 앞쪽. 처음 언급된 곳이 정의된 곳이라는 보장이 없다
        (2026-10-09 실측: 델타 퍼텐셜이 지나가는 언급 p.4로 연결되고 정의는 p.34)."""
        scored = []
        for i in self.texts:
            if not self.found(names, i):
                continue
            a = self.atoms[i]
            score = (4 if appears(names, spaced(a.title)) else 0) + (2 if a.function_tag == "definition" else 0)                 + (2 if i in hinted else 0) + min(occurrences(names, self.texts[i]), 3) * 0.5
            scored.append((-score, i))
        return [i for _, i in sorted(scored)[:k]]


def verify(sk: SkeletonOut, atoms: list[AtomItem], *, max_topics: int = 7, max_per_topic: int = 7,
           budget: int | None = None) -> VerifiedSkeleton:
    """S2. 개념: 이름(또는 핵심 단어 전부)이 나오는 원자문서 중 정의하는 곳을 앞으로 근거를 고른다(AtomIndex.rank_evidence —
    모델이 준 번호는 가산점). 문서 어디에도 없으면 버린다 — 지어낸 개념이다. 같은 이름이 두 번 나오면 뒤의 것(중복).
    주제가 max_topics를 넘으면 이웃한 주제 중 가장 작은 두 개를 차례로 합친다(내용·순서 유지).
    주제당 max_per_topic·문서 전체 budget(기본 concept_budget)를 넘으면 우선순위가 낮은 것부터 뺀다:
    보조 → 원문 등장 원자문서가 적은 것 → 뒤에 나온 것. 관계는 verify_relations가 따로 본다."""
    idx = AtomIndex(atoms)
    out = VerifiedSkeleton(summary=sk.summary.strip(), background=[b for b in sk.background if b.strip()],
                           topics=[], author_headings=[], concepts=[], relations=[])
    seen: dict[str, VerifiedConcept] = {}
    groups: list[tuple[str, str | None, list[VerifiedConcept]]] = []
    mentions: dict[int, int] = {}                      # id(vc) → 이름이 나오는 원자문서 수(근거 강도)
    order: dict[int, int] = {}
    for topic in sk.topics:
        kept: list[VerifiedConcept] = []
        for c in topic.concepts:
            names = _names(c)
            key = norm(c.name)
            if not names:
                out.dropped.append((c.name, "이름 없음"))
                continue
            if key in seen or any(norm(a) in seen for a in c.aliases if norm(a)):
                out.dropped.append((c.name, "중복"))
                continue
            ev = idx.rank_evidence(names, c.evidence)
            if not ev:
                out.dropped.append((c.name, "문서에 이름이 없음"))
                continue
            vc = VerifiedConcept(0, c.name.strip(), [a.strip() for a in c.aliases if a.strip()], c.kind, c.importance,
                                 c.definition.strip(), ev[:3])
            mentions[id(vc)] = sum(1 for i in idx.texts if idx.found(names, i))
            order[id(vc)] = len(order)
            kept.append(vc)
            seen[key] = vc
            for a in vc.aliases:
                seen.setdefault(norm(a), vc)
        groups.append((topic.title, topic.author_heading, kept))
    while len(groups) > max_topics:          # 이웃한 두 주제 중 합이 가장 작은 쌍을 합친다
        k = min(range(len(groups) - 1), key=lambda i: len(groups[i][2]) + len(groups[i + 1][2]))
        (t1, h1, c1), (t2, h2, c2) = groups[k], groups[k + 1]
        out.dropped.append((t2, f"주제 {max_topics}개 초과 — 앞 주제와 합침"))
        groups[k:k + 2] = [(f"{t1} · {t2}", h1 or h2, c1 + c2)]

    def priority(vc: VerifiedConcept) -> tuple:
        return (vc.importance == "core", mentions[id(vc)], -order[id(vc)])

    cap = concept_budget(len(atoms))[1] if budget is None else budget
    for _, _, cs in groups:                 # 주제당 상한
        while len(cs) > max_per_topic:
            low = min(cs, key=priority)
            cs.remove(low)
            out.dropped.append((low.name, f"주제당 {max_per_topic}개 상한(보조·근거 약한 것부터)"))
    while sum(len(cs) for _, _, cs in groups) > cap:   # 문서 분량 상한
        cs = min((g[2] for g in groups if g[2]), key=lambda c: priority(min(c, key=priority)))
        low = min(cs, key=priority)
        cs.remove(low)
        out.dropped.append((low.name, f"분량 상한 {cap}개(보조·근거 약한 것부터)"))
    for ti, (title, heading, cs) in enumerate(g for g in groups if g[2]):
        out.topics.append(title)
        out.author_headings.append(heading)
        for vc in cs:
            vc.topic = ti
            out.concepts.append(vc)
    return out


# --- S1 2단계: 관계(검증된 개념 번호로만) ----------------------------------------------------------
RELATION_SYSTEM_PROMPT = """당신은 한 문서의 핵심 개념 목록을 보고, 학생에게 가르칠 가치가 있는 개념 간 관계만 고르는 도구입니다. 규칙:

1. source·target은 목록의 C번호로만 답합니다. 목록 밖 개념은 쓸 수 없습니다.
2. 관계 유형: REQUIRES(source를 이해하려면 target이 먼저 필요) · PART_OF(source가 target의 구성 요소) · IS_A(source는 target의 한 종류) ·
   SEQUENCE(source 다음에 target) · USED_FOR(source가 target을 구하거나 설명하는 데 쓰임) · CONTRADICTS(대조·상충) ·
   CAUSES(source가 target을 일으킴) · LOCATED_IN(source가 target 안에 있음).
3. **먼저 선수 관계(REQUIRES)를 고릅니다.** 개념마다 "이 목록에서 이것을 배우기 전에 꼭 먼저 알아야 하는 개념"을 0~2개.
   직접 선수만 씁니다(선수의 선수는 쓰지 않는다). 이름이 다른 개념을 품는 복합 개념도 그 구성 개념이 먼저 필요하면 REQUIRES를 만듭니다
   ("Latent Factor Models for Implicit Feedback" REQUIRES "Implicit Feedback"). 선수가 없는 기초 개념은 0개입니다.
4. **REQUIRES 밖의 당연한 관계는 만들지 않습니다.** 두 이름만 보고도 누구나 아는 관계는 학습 가치가 없습니다:
   - 이름이 이름을 포함하는 PART_OF·IS_A·USED_FOR("harmonic oscillator potential" → "harmonic oscillator", "X equation" → "X")
   - 모든 개념에 해당하는 관계(무엇이든 "기본 방정식이 필요하다", "문서 주제의 일부다")
   - 같은 주제 안에서 나열 순서일 뿐인 SEQUENCE
5. 좋은 관계는 문서가 실제로 보여 주는 연결입니다: 한 모형이 다른 모형의 극한·특수한 경우, 한 방법이 어떤 결과를 얻는 데 쓰임,
   한 조건이 어떤 현상을 일으킴, 서로 대조되는 두 경우.
6. REQUIRES 밖의 관계는 개념 수의 0.3배 이하, 한 개념에 3개를 넘지 않게 합니다. 확신이 없으면 만들지 않습니다.
7. reason에 그 관계를 문서가 어떻게 보여 주는지 한 문장으로(문서 언어).
"""


def build_relation_prompt(vs: VerifiedSkeleton, atoms: list[AtomItem], *, lang: str | None = None, brief: str = "") -> str:
    """개념마다 번호·정의·근거 원자문서 제목을 준다(본문 전체는 주지 않는다 — 1단계가 이미 읽었다)."""
    by_idx = {a.idx: a for a in atoms}
    lines = []
    for n, c in enumerate(vs.concepts):
        ev = "; ".join(by_idx[i].title for i in c.evidence if i in by_idx)
        lines.append(f"[C{n}] ({vs.topics[c.topic]}) {c.name}" + (f" = {', '.join(c.aliases)}" if c.aliases else "")
                     + f" — {c.definition}" + (f"  〔근거: {ev}〕" if ev else ""))
    name = LANG_NAMES.get(lang or "")
    line = f"\n출력 언어(reason): {name}." if name and lang != "ko" else ""
    return "## 핵심 개념 목록\n" + "\n".join(lines) + f"\n{line}\n위 개념들 사이의 가르칠 가치가 있는 관계를 JSON으로 고르세요.{brief}"


def is_trivial(a: VerifiedConcept, b: VerifiedConcept) -> bool:
    """이름의 핵심 단어가 한쪽에 모두 들어 있으면 자명한 관계다("harmonic oscillator potential" ↔ "harmonic oscillator")."""
    sa, sb = content_stems(a.name), content_stems(b.name)
    return bool(sa and sb) and (sa <= sb or sb <= sa)


def relation_ids_problem(edges, n_concepts: int) -> str | None:
    """관계 출력의 번호 검사 — 목록 밖 번호·자기 자신을 가리키면 모델에게 돌려줄 오류 문장.
    조용히 버리면 그 관계가 통째로 사라진다. 한 번 고쳐 내게 하고, 그래도 틀린 것은 verify_relations가 버린다."""
    bad = [f"C{e.source}->C{e.target}" for e in edges.relations
           if not (0 <= e.source < n_concepts and 0 <= e.target < n_concepts) or e.source == e.target]
    if not bad:
        return None
    return (f"개념 번호는 C0~C{n_concepts - 1}이고 source와 target은 서로 달라야 한다. 잘못된 관계: {', '.join(bad[:10])}. "
            "목록 안의 번호로 고치거나 그 관계를 빼라.")


def _prereq_evidence(idx: AtomIndex, s: VerifiedConcept, t: VerifiedConcept) -> list[int]:
    """t(선수)가 s(후행)의 근거 원자문서에 나오면 [그 원자문서], 아니면 t가 처음 나오는 원자문서가 s의 첫 근거보다 앞이면
    [t 첫 원자문서, s 첫 근거]. 둘 다 아니면 빈 목록(선수가 뒤에서야 나온다 — 순서가 거꾸로)."""
    inside = [i for i in s.evidence if idx.found(_names(t), i)]
    if inside:
        return inside[:1]
    first_t = next((i for i in sorted(idx.texts) if idx.found(_names(t), i)), None)
    first_s = min(s.evidence) if s.evidence else None
    if first_t is not None and first_s is not None and first_t < first_s:
        return [first_t, first_s]
    return []


def verify_relations(edges, vs: VerifiedSkeleton, atoms: list[AtomItem], *, max_degree: int = 3,
                     max_prereq: int = 2) -> list[VerifiedRelation]:
    """S2(관계). 번호가 목록 안이고, 같은 쌍이 처음일 때만. 버린 것은 vs.dropped에 이유와 함께.
    - REQUIRES: 개념마다 선수 max_prereq개까지. 근거는 공출현이 아니라 순서 — 선수 개념이 후행 개념의 근거 원자문서나
      그보다 앞에 나와야 한다(선수는 앞 절에서 배우고 뒤에서 쓰인다 — 공출현만 보면 대부분 떨어졌다, 2026-11-01 실측 선수 있는 개념 7~9%).
      이름 포함은 자명함으로 보지 않는다("Latent Factor Models for Implicit Feedback" → "Implicit Feedback"은 진짜 선수).
    - 그 밖: 자명하지 않고, 두 끝의 연결(REQUIRES 제외)이 max_degree 미만이고, 두 개념이 함께 나오는 원자문서(또는 이웃한 두 원자문서)가 있을 때."""
    idx = AtomIndex(atoms)
    degree: dict[int, int] = {}
    prereqs: dict[int, int] = {}
    pairs: set[frozenset[int]] = set()
    out: list[VerifiedRelation] = []
    for e in edges.relations:
        label = f"C{e.source} -{e.predicate}-> C{e.target}"
        if not (0 <= e.source < len(vs.concepts) and 0 <= e.target < len(vs.concepts)) or e.source == e.target:
            vs.dropped.append((label, "번호가 목록 밖"))
            continue
        s, t = vs.concepts[e.source], vs.concepts[e.target]
        label = f"{s.name} -{e.predicate}-> {t.name}"
        prereq = e.predicate == "REQUIRES"
        if not prereq and is_trivial(s, t):
            vs.dropped.append((label, "자명함(이름 포함)"))
            continue
        key = frozenset((e.source, e.target))
        if key in pairs:
            vs.dropped.append((label, "같은 쌍 중복"))
            continue
        if prereq:
            if prereqs.get(e.source, 0) >= max_prereq:
                vs.dropped.append((label, f"선수 수 상한({max_prereq})"))
                continue
            ev = _prereq_evidence(idx, s, t)
            if not ev:
                vs.dropped.append((label, "선수 개념이 앞에 나오지 않음"))
                continue
            pairs.add(key)
            prereqs[e.source] = prereqs.get(e.source, 0) + 1
            out.append(VerifiedRelation(s.name, e.predicate, t.name, e.reason.strip(), ev))
            continue
        if degree.get(e.source, 0) >= max_degree or degree.get(e.target, 0) >= max_degree:
            vs.dropped.append((label, f"연결 수 상한({max_degree})"))
            continue
        cand = list(dict.fromkeys([*s.evidence, *t.evidence, *sorted(idx.texts)]))
        both = [i for i in cand if idx.found(_names(s), i) and idx.found(_names(t), i)][:2]
        if not both:
            # 한 단락이 원자문서 둘로 나뉜 경우 — 바로 이웃한 두 원자문서에 각각 나오면 근거로 본다(더 멀면 공출현이 아니다)
            both = next(([i, i + 1] for i in sorted(idx.texts) if i + 1 in idx.texts and (
                (idx.found(_names(s), i) and idx.found(_names(t), i + 1)) or
                (idx.found(_names(t), i) and idx.found(_names(s), i + 1)))), [])
        if not both:
            vs.dropped.append((label, "함께 나오는 근거 없음"))
            continue
        pairs.add(key)
        degree[e.source] = degree.get(e.source, 0) + 1
        degree[e.target] = degree.get(e.target, 0) + 1
        out.append(VerifiedRelation(s.name, e.predicate, t.name, e.reason.strip(), both))
    # 선수 관계 전이 축약 — A→B→C가 있으면 A→C는 지운다(학습 경로를 흐리고 그래프를 붐비게 한다)
    extra = set(redundant_edges((r.source, r.target) for r in out if r.predicate == "REQUIRES"))
    for r in out:
        if r.predicate == "REQUIRES" and (r.source, r.target) in extra:
            vs.dropped.append((f"{r.source} -{r.predicate}-> {r.target}", "다른 경로로 이미 이어짐"))
    out = [r for r in out if not (r.predicate == "REQUIRES" and (r.source, r.target) in extra)]
    vs.relations = out
    return out


# --- 넓게 보기(relaxed) 간선 — 엄격 간선이 정답, 이것은 고립 노드를 줄이는 보기 보조(2026-10-09) ----------
RELAXABLE = ("자명함(이름 포함)", "연결 수 상한")
DROPPED_EDGE = re.compile(r"^(?P<s>.+?) -(?P<p>[A-Z_]+)-> (?P<t>.+)$")   # 버린 것 목록의 관계 항목("A -P-> B")


def relaxed_edges(concepts: list[tuple[str, list[str]]], strict: list[tuple[str, str]], dropped: list[tuple[str, str]],
                  atoms: list[AtomItem], *, per_node: int = 2, min_shared: int = 2, max_degree: int = 3) -> list[VerifiedRelation]:
    """① S2가 '자명함·연결 수 상한'으로 버린 LLM 관계 중 공출현 근거가 있는 것 ② 연결이 2개 미만인 개념에 한해,
    같은 원자문서에 min_shared번 이상 함께 나온 상대를 per_node개까지 RELATED_TO로. 어느 개념도 넓은 간선이 max_degree를 넘지 않는다.
    엄격 간선과 같은 쌍은 만들지 않는다. 이전처럼 모든 공출현 쌍을 잇지 않는다 — 고립·약한 노드에만 붙인다."""
    idx = AtomIndex(atoms)
    names = {n: [n, *al] for n, al in concepts}
    key = {norm(n): n for n in names}
    found = {n: {i for i in idx.texts if idx.found(ns, i)} for n, ns in names.items()}
    pairs = {frozenset(p) for p in strict}
    degree: dict[str, int] = {}
    for a, b in strict:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    wide: dict[str, int] = {}
    out: list[VerifiedRelation] = []

    def add(s: str, p: str, t: str, reason: str, ev: list[int]) -> None:
        pairs.add(frozenset((s, t)))
        for x in (s, t):
            wide[x] = wide.get(x, 0) + 1
            degree[x] = degree.get(x, 0) + 1
        out.append(VerifiedRelation(s, p, t, reason, ev))

    for label, why in dropped:
        m = DROPPED_EDGE.match(label)
        if not m or not why.startswith(RELAXABLE):
            continue
        s, t = key.get(norm(m["s"])), key.get(norm(m["t"]))
        if not s or not t or s == t or frozenset((s, t)) in pairs or max(wide.get(s, 0), wide.get(t, 0)) >= max_degree:
            continue
        shared = sorted(found[s] & found[t])
        if shared:
            add(s, m["p"], t, f"({why}) 원자문서 {len(shared)}개에 함께 나온다", shared[:2])
    for s in names:
        if degree.get(s, 0) >= 2:
            continue
        ranked = sorted(((len(found[s] & found[t]), t) for t in names if t != s and frozenset((s, t)) not in pairs),
                        key=lambda x: (-x[0], x[1]))
        added = 0
        for n_shared, t in ranked:
            if n_shared < min_shared or added >= per_node or degree.get(s, 0) >= 2:
                break
            if wide.get(t, 0) >= max_degree or wide.get(s, 0) >= max_degree:
                continue
            add(s, "RELATED_TO", t, f"원자문서 {n_shared}개에 함께 나온다", sorted(found[s] & found[t])[:2])
            added += 1
    return out

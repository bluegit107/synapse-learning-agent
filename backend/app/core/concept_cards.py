"""개념마다 카드(DECISIONS 0054, docs/plans/concept-centric.md) — 프롬프트·근거 고르기·출력 검사. 순수 함수(LLM·DB 없음).

개념 1개 = 호출 1회(bulk): 개념 이름·지도 정의 + 근거 원자문서 상위 몇 개(번호 ..)를 주고 core 2장·support 1장을 받는다.
카드마다 답의 근거 번호(ref)를 먼저 고르게 하고, 검증(citation.verify_generated_card)은 그 원자문서 하나와 대조한다(agents/cards).
근거가 목차·제목 슬라이드뿐인 개념은 부르지 않는다(정밀도 우선 — 사유를 남긴다). 개념끼리 근거를 나누면 같은 카드가 두 번
나온다(실측 18%) — 문서 단위로 답이 거의 같은 카드는 거른다(is_near_duplicate).
설명은 따로 부른다(core/explain) — 묶어 부르면 실패할 때 카드까지 잃었다(2026-11-21 A/B).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from uuid import UUID

from app.core.concept_map import LANG_NAMES
from app.core.guard import DATA_RULE
from app.schemas import ConceptCardsGen

CARDS_FOR = {"core": 2, "support": 1}
MAX_EVIDENCE = 3            # 근거 원자문서 상한(정의하는 곳이 앞 — skeleton.apply가 매긴 순서)
BODY_CHARS = 1500           # 근거 하나의 본문 상한(슬라이드 한 장은 보통 300~900자)
THIN_LETTERS = 80           # 글이 이보다 얇은 근거(목차·제목 슬라이드)는 쓰지 않는다 — agents/ingestion과 같은 기준
NEAR_DUP = 0.6              # 이미 고른 근거와 낱말 집합이 이만큼 겹치면 같은 슬라이드의 반복으로 본다
DUP_ANSWER = 0.7            # 문서 안 다른 카드와 답 낱말이 이만큼 겹치면 같은 카드(개념끼리 근거를 나눌 때 — 실측 A/B)
MAX_OUTPUT_TOKENS = 1500    # 카드 2장 + 번역은 보통 400~800토큰. 같은 말을 되풀이하는 폭주 출력(실측 3.7만 토큰)을 막는다


@dataclass
class EvidenceAtom:
    atomic_id: UUID
    title: str
    body: str
    page: int | None = None
    dense: list[float] | None = None       # 처리 때 저장한 본문 벡터 — 검증이 다시 임베딩하지 않게


@dataclass
class ConceptIn:
    name: str
    definition: str
    importance: str                                  # core | support
    evidence: list[EvidenceAtom] = field(default_factory=list)   # 지도 순서 그대로(얇은 것 포함)
    aliases: list[str] = field(default_factory=list)
    entity_id: UUID | None = None

    @property
    def n_cards(self) -> int:
        return CARDS_FOR.get(self.importance, 1)


def substance(text: str) -> float:
    """글의 양 — 영문 글자 수, 한글 음절은 2.5자로 센다(agents/ingestion._substance와 같은 셈)."""
    return sum(2.5 if "가" <= ch <= "힣" else 1 for ch in text if ch.isalpha())


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{2,}", text.lower()))


def is_near_duplicate(answer: str, others: list[str]) -> bool:
    """답 낱말 집합이 이미 있는 카드의 답과 DUP_ANSWER 이상 겹치면 같은 카드다."""
    w = _words(answer)
    return any(w and (o := _words(x)) and len(w & o) / len(w | o) >= DUP_ANSWER for x in others)


def pick_evidence(c: ConceptIn) -> tuple[list[EvidenceAtom], str | None]:
    """(쓸 근거, 못 쓰는 이유). 얇은 것·앞서 고른 것과 거의 같은 것을 빼고 MAX_EVIDENCE개까지."""
    if not c.evidence:
        return [], "근거 없음"
    solid = [e for e in c.evidence if substance(e.body) >= THIN_LETTERS]
    if not solid:
        return [], "근거가 목차·제목 슬라이드뿐"
    out: list[EvidenceAtom] = []
    grams: list[set[str]] = []
    for e in solid:
        g = _words(e.body)
        if any(g and q and len(g & q) / len(g | q) >= NEAR_DUP for q in grams):
            continue
        out.append(e)
        grams.append(g)
        if len(out) >= MAX_EVIDENCE:
            break
    return out, None


CARD_RULES = """카드 규칙:
1. 카드는 이 **개념**을 묻습니다 — 정의, 왜 필요한지, 어떻게 동작하는지, 무엇과 다른지. 슬라이드 제목·수업 순서·
   예제 이름·저자·논문을 묻지 않습니다("오늘 수업 주제는?" 같은 문항 금지).
2. 카드마다 ref(답의 근거 E번호 하나)를 먼저 고릅니다. answer는 그 근거 본문의 해당 문장을 거의 그대로 옮긴 완결된 한 문장입니다.
   근거에 없는 사실·추론을 넣지 않습니다.
3. **근거 원문 언어로 씁니다(번역 금지).** 근거가 영어면 question·answer·distractors 모두 영어 — 번역하면 근거 대조 검증이 실패합니다.
4. type: recall(단답형) | mcq(객관식). 여러 장이면 서로 다른 측면을 묻고, 가능하면 하나는 mcq로.
   mcq면 distractors 3개 — answer와 길이·문체가 비슷하고 그럴듯하지만 근거 기준으로 명백히 틀린 문장. recall이면 비웁니다.
5. translation은 요청받았을 때만 — question·answer·distractors의 표시용 번역. 원문 필드는 번역하지 않습니다.
"""

CARDS_SYSTEM_PROMPT = "당신은 개념 하나에 대한 학습 카드를 만드는 도구입니다.\n\n" + CARD_RULES

# 공부 방식(core/profiles v2)별 카드 문항 방식 — 사용자 프롬프트 끝에 붙인다(규칙 1~5는 그대로, 그 안에서 어떤 측면을 묻나만)
MODE_CARD_GUIDE = {
    "concept": ("\n이 자료는 이해형입니다: 카드는 '왜 그런가·어떻게 동작하나·무엇과 다른가'를 우선 묻고, "
                "정의를 그대로 되묻는 카드는 한 장까지만."),
    "procedure": ("\n이 자료는 풀이·절차형입니다: 카드는 '어떤 조건에서 쓰나·다음 단계는 무엇인가·결과(출력·값)는 무엇인가'를 우선 묻습니다. "
                  "식·값·코드는 근거에 있는 것만. 정의를 그대로 되묻는 카드는 한 장까지만."),
    "memorize": ("\n이 자료는 암기형입니다: 용어를 정확히 꺼내게 묻습니다. 카드가 여러 장이면 한 장은 '설명 → 용어'(answer = 정확한 용어가 "
                 "든 한 문장), 다른 장은 '용어 → 정의·소속·위치'로 방향을 바꿉니다."),
}


def mode_guide(profile: str | None) -> str:
    return MODE_CARD_GUIDE.get(profile or "", "")

def _evidence_block(evidence: list[EvidenceAtom]) -> str:
    return "\n\n".join(f"[E{i}] {e.title}\n{' '.join(e.body.split())[:BODY_CHARS]}" for i, e in enumerate(evidence, 1))


def build_cards_prompt(c: ConceptIn, evidence: list[EvidenceAtom], *, lang: str | None, translate_to: str | None = None,
                       brief: str = "") -> str:
    head = f"## 개념: {c.name}" + (f" (= {', '.join(c.aliases)})" if c.aliases else "")
    defn = f"\n지도 정의: {c.definition}" if c.definition else ""
    out_lang = f"\n출력 언어(카드): {LANG_NAMES.get(lang or '', lang)}." if lang else ""
    tr = (f"\n카드마다 translation에 {LANG_NAMES.get(translate_to, translate_to)} 표시용 번역을 넣으세요(원문 필드는 그대로)."
          if translate_to else "")
    return f"{head}{defn}\n\n## 근거\n{_evidence_block(evidence)}\n{out_lang}{tr}\n이 개념을 묻는 카드 {c.n_cards}장을 만드세요.{brief}"


def _cards_problem(cards, n_cards: int, n_evidence: int) -> str | None:
    if len(cards) != n_cards:
        return f"카드는 정확히 {n_cards}장이어야 한다(받은 것 {len(cards)}장)."
    bad = [i + 1 for i, k in enumerate(cards) if not 1 <= k.ref <= n_evidence]
    if bad:
        return f"ref는 E1~E{n_evidence} 중 하나 — 고칠 카드: {bad}"
    if len({k.question.strip().lower() for k in cards}) < len(cards):
        return "같은 문제가 두 번 나왔다 — 카드마다 다른 측면을 물어라."
    return None


def cards_problem(out: ConceptCardsGen, n_cards: int, n_evidence: int) -> str | None:
    """모델에게 돌려줄 오류 문장(고쳐 쓰게 한다). 통과하면 None."""
    return _cards_problem(out.cards, n_cards, n_evidence)


def normalize_card(k):
    """객관식인데 오답 보기가 3개가 안 되면 단답형으로 낮춘다(agents/cards와 같은 규칙)."""
    distractors = [d for d in dict.fromkeys(k.distractors or []) if d.strip() and d != k.answer]
    if k.type == "mcq" and len(distractors) >= 3:
        return k.model_copy(update={"distractors": distractors[:3]})
    return k.model_copy(update={"type": "recall" if k.type == "mcq" else k.type, "distractors": None})

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
CARDS_SYSTEM_PROMPT = CARDS_SYSTEM_PROMPT + DATA_RULE

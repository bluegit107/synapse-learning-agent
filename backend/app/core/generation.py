"""문제(카드) 생성 프롬프트. 스키마는 schemas.py의 GeneratedCardDraft/GeneratedCardOut.

검증(citation.verify)은 이 모듈이 하지 않는다 — 여기는 프롬프트 조립까지만, 검증은 항상
core/citation.py의 결정적 코드가 한다. LLM 호출 자체는 agents/cards.py가 core/llm.py로 한다.
"""
from __future__ import annotations

from app.core.guard import DATA_RULE

CARD_SYSTEM_PROMPT = """당신은 학습 카드를 만드는 도구입니다. 규칙:

1. 주어진 원자 문서 하나의 내용만으로 답할 수 있는 문제를 만드세요. 코드 예제의 이름(예: fork4)이 아니라
   그 예제가 보여주는 개념을 묻습니다.
2. type은 요청받은 값을 그대로 쓰세요: recall(단답형) | mcq(객관식).
3. **원문 언어로 쓰세요(번역 금지).** 원문이 영어면 question·answer·distractors 모두 영어입니다 — 이 지시문이
   한국어여도 마찬가지입니다. 번역하면 answer를 원문과 대조하는 검증이 실패합니다.
4. answer는 단어 하나가 아니라 **본문의 해당 문장을 거의 그대로 옮긴 완결된 한 문장**입니다
   (예: "pointer" ✗ → "ptr is a global pointer that points to the local array msgs of the main thread." ✓).
   본문에 없는 사실·추론을 넣지 마세요.
5. mcq면 answer가 정답 보기이고, distractors는 오답 보기 3개입니다 — answer와 길이·문체가 비슷하고 본문과
   그럴듯하게 헷갈리지만 본문 기준으로 명백히 틀린 문장. recall이면 distractors를 비워 두세요.
6. source_ids는 신경 쓰지 않아도 됩니다 — 호출자가 이 원자문서 id로 채웁니다.
7. translation은 요청받았을 때만 채우세요. 요청이 없으면 비워 두세요.
"""


_LANG_NAMES = {"en": "English", "ko": "Korean(한국어)", "ja": "Japanese", "zh": "Chinese"}

# 기능 태그 → 카드 유형과 질문 방향. 새 도메인 분류기를 만들지 않고 분해 단계가 이미 붙인 태그를 쓴다.
# 정의·원리·절차는 스스로 설명해 보는 단답형이, 분류·비교·예제·사실은 헷갈리는 보기를 가르는 객관식이 맞다.
_FUNCTION_CARD: dict[str, tuple[str, str]] = {
    "definition": ("recall", "이 개념이 무엇인지 정의를 묻는 문제"),
    "mechanism": ("recall", "어떻게·왜 그렇게 동작하는지 원리를 묻는 문제"),
    "principle": ("recall", "원칙·규칙이 무엇을 말하는지 묻는 문제"),
    "procedure": ("recall", "절차·단계의 순서나 사용법을 묻는 문제"),
    "taxonomy": ("mcq", "어느 분류·종류에 속하는지 가르는 문제"),
    "contrast": ("mcq", "두 대상의 차이를 가르는 문제"),
    "example": ("mcq", "예제가 보여주는 개념을 묻는 문제"),
    "fact": ("mcq", "본문의 핵심 사실을 확인하는 문제"),
}


def card_spec_for(function_tag: str | None, order_in_source: int) -> tuple[str, str | None]:
    """(카드 유형, 질문 방향). 기능 태그가 없으면(이전 파이프라인 원자문서) 순서로 번갈아 정한다."""
    if function_tag in _FUNCTION_CARD:
        return _FUNCTION_CARD[function_tag]
    return card_type_for(order_in_source), None


def build_card_prompt(
    title: str, body_md: str, card_type: str | None = None, lang: str | None = None,
    focus: str | None = None, translate_to: str | None = None, brief: str = "",
) -> str:
    """lang(원자문서 언어, ISO 639-1)을 명시한다 — "번역 금지"라는 일반 규칙만으로는 실제 실행에서 질문의
    약 70%가 한국어로 번역되어 영어 답과 섞였다(강의 PDF E2E 실측).

    translate_to: 표시용 번역을 translation 필드에 따로 받는다. 원문 필드는 여전히 원문 언어여야 한다 —
    번역은 두 번째 필드라서 원문 필드의 언어 지시와 섞이지 않는다."""
    kind = f"type={card_type}인 " if card_type else ""
    language = f"\n\n출력 언어: {_LANG_NAMES.get(lang, lang)} — question·answer·distractors를 전부 이 언어로 쓰세요." if lang else ""
    direction = f"\n문제 방향: {focus}." if focus else ""
    translation = (
        f"\n\n추가로 translation 필드에 question·answer·distractors를 {_LANG_NAMES.get(translate_to, translate_to)}로 번역해 "
        "넣으세요(표시용 번역). 원문 필드(question·answer·distractors)는 번역하지 말고 위 출력 언어 그대로 두세요."
        if translate_to else ""
    )
    # brief(문서 프로필, core/doc_profile.brief)는 맨 끝에 — 본문·지시 표지 사이에 끼우면 본문 경계가 흐려진다
    return f"제목: {title}\n\n본문:\n{body_md}{language}{direction}{translation}\n\n위 내용으로 {kind}학습 카드 1개를 만드세요.{brief}"


def card_type_for(order_in_source: int) -> str:
    """원자문서 순서로 객관식/단답형을 번갈아 정한다(결정적). LLM에 맡기면 거의 전부 recall을 골랐다(실측 450/450).
    기능 태그가 없는 원자문서(이전 결과)에만 쓴다."""
    return "mcq" if order_in_source % 2 == 0 else "recall"

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
CARD_SYSTEM_PROMPT = CARD_SYSTEM_PROMPT + DATA_RULE

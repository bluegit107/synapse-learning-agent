"""언어 감지 — 인제스천 맨 앞.

개체 추출기(spaCy/Kiwi)는 언어별 모델이라 문서 언어를 먼저 알아야 어떤 분석기를 붙일지
정할 수 있다. 원자 문서마다 감지한다 — 문서 단위로만 하면 한영 혼용 문서에서 틀린다.

지원 언어는 ANALYZERS 매핑과 맞춘다(ko/ja/zh/en). 그 밖의 언어는
현재 분석기가 없으므로 감지 후보에 넣지 않는다 — 넣어봤자 오분류만 늘어난다.
"""
from lingua import Language, LanguageDetectorBuilder

CONFIDENCE_THRESHOLD = 0.7

_SUPPORTED_LANGUAGES = (Language.KOREAN, Language.ENGLISH, Language.JAPANESE, Language.CHINESE)

_detector = LanguageDetectorBuilder.from_languages(*_SUPPORTED_LANGUAGES).build()


def detect_language(text: str) -> str | None:
    """ISO 639-1 코드(소문자 2자)를 반환한다.

    신뢰도가 낮으면(<0.7) None을 반환한다. None은 "언어 무관 경로"(dense 임베딩만 사용,
    tsvector는 simple 구성 유지)로 처리하라는 신호다 — 틀린 분석기를 붙이는 것보다 낫다.
    """
    if not text or not text.strip():
        return None
    values = _detector.compute_language_confidence_values(text)
    if not values:
        return None
    top = values[0]
    if top.value < CONFIDENCE_THRESHOLD:
        return None
    return top.language.iso_code_639_1.name.lower()

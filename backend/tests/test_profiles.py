"""자료 유형 = 공부 방식 v2(11-28) — 결정적 신호로 4가지 + 하위 신호. 옛 5종 실측(16/16, 2026-10-08)의 신호·임계는 그대로."""
from app.core import mock_exam
from app.core.profiles import classify, variant_of
from app.core.skeleton import PROFILE_MODULES, profile_module_key

THEORY = ("Higher policy rates increase borrowing costs and slow investment. Inflation expectations remain anchored "
          "when central banks are credible. Trade tensions raise uncertainty and weigh on consumption. ") * 20
QUANT = ("The time-independent Schrödinger equation is −ℏ²/2m ψ'' + V(x)ψ = Eψ. For the infinite well, ψ_n(x) = √(2/a) "
         "sin(nπx/a) and E_n = n²π²ℏ²/(2ma²). The normalization ∫|ψ|² dx = 1 fixes the constant. ") * 20
CODE = ("int main() {\n  pid_t pid = fork();\n  if (pid == 0) {\n    printf(\"child\");\n  }\n  return 0;\n}\n"
        "The fork() call returns twice; waitpid() reaps the child.\n") * 20
HISTORY = ("Around 3500 BCE the first cities appeared in Mesopotamia. The Akkadian Empire under King Sargon unified "
           "Sumer in the 24th century BCE. Later dynasties ruled Babylon. ") * 20
LANGUAGE = "\n".join(["¿Cómo está usted?", "Muy bien, gracias.", "Encantado de conocerla.", "¿Dónde está el hotel?",
                      "Está allí, señor.", "Mucho gusto.", "Hasta mañana."] * 20)
# 해부 강의 슬라이드처럼 짧은 줄 + 한글 용어(원어) — '용어' 신호는 아직 실제 의치학 자료로 보정 전(v1)
ANATOMY = "\n".join(["하악골(mandible)", "- 하악체(body of mandible)", "- 하악지(ramus)", "관절돌기(condylar process)",
                     "근육돌기(coronoid process)", "이공(mental foramen)", "하악공(mandibular foramen)"] * 20)


def test_each_mode_and_variant_is_recognized():
    cases = {THEORY: ("concept", None), QUANT: ("procedure", "math"), CODE: ("procedure", "code"),
             HISTORY: ("memorize", "era"), ANATOMY: ("memorize", "terms"), LANGUAGE: ("language", None)}
    for text, (mode, variant) in cases.items():
        r = classify(text)
        assert (r.profile, r.variant) == (mode, variant), text[:40]


def test_old_prompts_are_kept_for_every_old_type():
    """재분류가 개념 뽑기 품질을 바꾸지 않게 — 옛 5종의 프롬프트가 새 키로 그대로 골라진다."""
    assert profile_module_key("procedure", classify(QUANT).signals) == "procedure:math"
    assert profile_module_key("procedure", classify(CODE).signals) == "procedure:code"
    assert profile_module_key("memorize", {"era": 3.0}) == "memorize:era"      # 0038 이전 문서(terms 신호 없음)
    assert profile_module_key("theory", None) == "concept" and profile_module_key("engineering", {}) == "procedure:code"
    assert profile_module_key("unknown", None) == "concept"
    assert set(PROFILE_MODULES) == {"concept", "procedure:math", "procedure:code", "memorize:era", "memorize:terms", "language"}
    assert variant_of("concept", {"math": 99}) is None


def test_foreign_words_inside_prose_are_not_language_material():
    prose = ("The café and the piñata were described in the essay about naïve résumé writing, a long paragraph of "
             "ordinary English prose with only a few borrowed words.") * 10
    assert classify(prose).profile == "concept"


def test_mock_exam_default_style_follows_the_main_mode():
    assert mock_exam.default_style(["procedure", "procedure", "concept"]).essay == 30
    assert mock_exam.default_style(["memorize"]).short == 40
    assert mock_exam.default_style([None]) == mock_exam.DEFAULT_STYLE
    assert mock_exam.default_style(["concept", "memorize"]).mcq == 60     # 같으면 이해형


def test_signals_are_recorded_for_debugging():
    r = classify(QUANT)
    assert r.signals["math"] > 8 and 0 < r.confidence <= 1


def test_card_guide_per_mode():
    """공부 방식별 카드 문항 방식(11-28 A/B 뒤 채택) — 언어형·모르는 값은 안내 없음(지금 규칙 그대로)."""
    from app.core.concept_cards import mode_guide
    assert "용어" in mode_guide("memorize") and "다음 단계" in mode_guide("procedure") and "무엇과 다른가" in mode_guide("concept")
    assert mode_guide("language") == "" and mode_guide(None) == "" and mode_guide("theory") == ""

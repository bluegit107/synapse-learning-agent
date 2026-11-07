"""자료 유형 판별 v1 — 결정적 신호로 5종을 가른다. 실제 문서 실측은 16/16(2026-10-08)."""
from app.core.profiles import classify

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


def test_each_profile_is_recognized():
    assert classify(THEORY).profile == "theory"
    assert classify(QUANT).profile == "quantitative"
    assert classify(CODE).profile == "engineering"
    assert classify(HISTORY).profile == "history"
    assert classify(LANGUAGE).profile == "language"


def test_foreign_words_inside_prose_are_not_language_material():
    prose = ("The café and the piñata were described in the essay about naïve résumé writing, a long paragraph of "
             "ordinary English prose with only a few borrowed words.") * 10
    assert classify(prose).profile == "theory"


def test_signals_are_recorded_for_debugging():
    r = classify(QUANT)
    assert r.signals["math"] > 8 and 0 < r.confidence <= 1

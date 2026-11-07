"""언어 습득형 워크플로 L2 검증·라우터 — 순수 단위 테스트. 예문은 직접 쓴 짧은 문장."""
from app.core import workflows
from app.core.expressions import (
    ExpressionItemOut,
    ExpressionsOut,
    ExpressionUnitOut,
    build_user_prompt,
    clean_gloss,
    expression_budget,
    fold,
    fragments,
    is_noise,
    verify,
)
from app.core.skeleton import AtomItem

ATOMS = [
    AtomItem(0, "Saludos", "¡Buenos días! ¿Cómo está usted? — Muy bien, gracias. Good morning, how are you?", page=1),
    AtomItem(1, "Presentaciones", "Quiero presentarle a la señora García. Mucho gusto. — Igualmente.", page=2),
    AtomItem(2, "En clase", "¿Tiene un lápiz? — Sí, tengo. / No, no tengo. ¿Cómo se dice book en español? Se dice libro.", page=3),
    AtomItem(3, "Pronunciación", "b e b i d a  /b/ /d/ [ð] e l e", page=4),
]


def _it(text, gloss="뜻", kind="expression", importance="core", example=None, evidence=None):
    return ExpressionItemOut(text=text, gloss=gloss, kind=kind, importance=importance, example=example, evidence=evidence or [])


def test_router_sends_language_to_expressions_and_rest_to_concepts():
    assert workflows.route("language") == "expressions"
    assert {workflows.route(p) for p in ("theory", "engineering", "quantitative", "history", None, "unknown")} == {"concepts"}


def test_fold_ignores_accents_case_and_spanish_punctuation():
    assert fold("¿Cómo está USTED?") == fold("como esta usted")
    assert fold("한국어 표현").strip() == "한국어 표현"          # 한글은 자모로 쪼개지지 않는다


def test_fragments_split_patterns():
    assert fragments("¿Tiene un …? — Sí, tengo. / No, no tengo.") == ["tiene un", "si tengo", "no no tengo"]


def test_noise_rejects_hangul_and_letter_soup():
    assert is_noise("인사 표현")
    assert is_noise("b e b i d a")
    assert not is_noise("Mucho gusto.")


def test_verify_keeps_verbatim_expressions_and_patterns():
    out = ExpressionsOut(summary="기본 회화", units=[
        ExpressionUnitOut(title="인사", items=[
            _it("¿Cómo está usted?", example="¿Cómo está usted? — Muy bien, gracias.", evidence=[2]),
            _it("Buenas noches."),                       # 원문에 없음
            _it("como esta usted"),                      # 접으면 같은 표현 → 중복
        ]),
        ExpressionUnitOut(title="교실", items=[
            _it("¿Tiene un …? — Sí, tengo. / No, no tengo.", kind="pattern"),
            _it("¿Cómo se dice … en español? — Se dice …", kind="pattern", example="Esto no está en el texto."),
            _it("b e b i d a"),                          # 음성 표기 잡음
            _it("Igualmente.", gloss=""),                # 뜻 없음
        ]),
        ExpressionUnitOut(title="빈 단원", items=[_it("Hasta mañana.")]),
    ])
    v = verify(out, ATOMS)
    assert [i.text for i in v.items] == ["¿Cómo está usted?", "¿Tiene un …? — Sí, tengo. / No, no tengo.", "¿Cómo se dice … en español? — Se dice …"]
    first = v.items[0]
    assert first.evidence == [0] and first.pages == [1]          # 모델이 댄 A2가 아니라 실제로 나온 A0
    assert first.example is not None and v.items[2].example is None   # 원문에 없는 예문은 지운다
    assert v.units == ["인사", "교실"] and [i.unit for i in v.items] == [0, 1, 1]   # 빈 단원은 빠지고 번호를 다시 매긴다
    reasons = dict(v.dropped)
    assert reasons["Buenas noches."] == "원문에 없음" and reasons["como esta usted"] == "중복"
    assert reasons["b e b i d a"] == "잡음·한글 섞임" and reasons["Igualmente."] == "뜻 없음"


def test_budget_and_prompt():
    assert expression_budget(1) == 5 and expression_budget(160) == 44 and expression_budget(10_000) == 60
    p = build_user_prompt("fsi.pdf", ATOMS, target_lang="es")
    assert "학습 대상 언어: Español" in p and "[A2] p.3 En clase" in p and "표현·문형 7개 이하" in p


def test_clean_gloss_cuts_fields_leaked_by_small_models():
    assert clean_gloss("(가벼운 인사) '안녕? 어때?', example: null, importance:") == "(가벼운 인사) '안녕? 어때?'"
    assert clean_gloss("정중한 안부 인사") == "정중한 안부 인사"
    assert clean_gloss("example: x") == ""

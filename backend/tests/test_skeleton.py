"""학습 골격 S1 프롬프트·S2 근거 검증과 정답 골격 채점."""
from app.core.skeleton import (
    AtomItem,
    OutlineItem,
    appears,
    build_relation_prompt,
    build_user_prompt,
    concept_budget,
    content_stems,
    grounded,
    norm,
    relation_ids_problem,
    relaxed_edges,
    spaced,
    verify,
    verify_relations,
)
from app.schemas import SkeletonConceptOut, SkeletonEdgeOut, SkeletonEdgesOut, SkeletonOut, SkeletonTopicOut
from eval.skeleton_eval import same, score, score_relations

ATOMS = [
    AtomItem(0, "Stationary states", "A stationary state has a time dependence e^{-iEt/ħ}; its probability density is constant.", 1),
    AtomItem(1, "Infinite square well", "The infinite square well confines a particle; energy quantization follows from boundary conditions.", 7),
    AtomItem(2, "Finite square well", "Unlike the infinite square well, the finite square well has a finite number of bound states.", 12),
]


def _c(name, evidence=(), aliases=(), importance="core"):
    return SkeletonConceptOut(name=name, aliases=list(aliases), definition=f"{name} 정의", evidence=list(evidence), importance=importance)


def _sk(concepts):
    return SkeletonOut(summary="s", topics=[SkeletonTopicOut(title="T", concepts=concepts)])


def _edges(*triples):
    return SkeletonEdgesOut(relations=[SkeletonEdgeOut(source=a, predicate=p, target=b) for a, p, b in triples])


def test_norm_handles_ligatures_and_accents():
    assert norm("eﬃciency") == norm("efficiency")
    assert norm("Schrödinger equation") == "schrodingerequation"


def test_appears_respects_word_boundaries():
    assert appears(["finite square well"], spaced("The finite square well has bound states."))
    assert not appears(["finite square well"], spaced("The infinite square well confines a particle."))
    assert appears(["세마포어"], spaced("세마포어는 동기화 변수다."))
    assert not appears(["세마포어"], spaced("이진세마포어를 쓴다."))


def test_grounded_accepts_reordered_terms_but_not_invented_ones():
    text = "In the infinite well the energy levels are quantized by the boundary conditions."
    assert grounded(["quantized energy levels"], spaced(text), content_stems(text))
    assert not grounded(["tunneling probability"], spaced(text), content_stems(text))
    assert not grounded(["energy"], spaced("Energies are discrete."), content_stems("Energies are discrete."))  # 한 단어는 그대로 나와야


def test_invented_concept_is_dropped_and_wrong_evidence_is_repaired():
    vs = verify(_sk([_c("Finite square well", evidence=[0]), _c("Tunneling probability", evidence=[2])]), ATOMS)
    assert [c.name for c in vs.concepts] == ["Finite square well"]
    assert vs.concepts[0].evidence == [2]                       # 근거 번호를 실제로 나오는 원자문서로 고친다
    assert ("Tunneling probability", "문서에 이름이 없음") in vs.dropped


def test_duplicate_by_alias_is_dropped():
    vs = verify(_sk([_c("Stationary states", [0], aliases=["stationary state"]), _c("stationary state", [0])]), ATOMS)
    assert len(vs.concepts) == 1 and vs.dropped[0][1] == "중복"


def test_relation_needs_both_names_in_one_evidence():
    vs = verify(_sk([_c("Stationary states", [0]), _c("Infinite square well", [1]), _c("Finite square well", [2])]), ATOMS)
    rels = verify_relations(_edges((2, "CONTRADICTS", 1), (0, "CONTRADICTS", 2), (5, "IS_A", 0)), vs, ATOMS)
    assert [(r.source, r.target, r.evidence) for r in rels] == [("Finite square well", "Infinite square well", [2])]
    reasons = {why for _, why in vs.dropped}
    assert {"함께 나오는 근거 없음", "번호가 목록 밖"} <= reasons


def test_prerequisite_is_checked_by_order_not_cooccurrence():
    vs = verify(_sk([_c("Stationary states", [0]), _c("Infinite square well", [1]), _c("Finite square well", [2])]), ATOMS)
    rels = verify_relations(_edges((1, "REQUIRES", 0),    # 선수가 앞 원자문서에 나온다 — 함께 나오지 않아도 남긴다
                                   (2, "REQUIRES", 1),    # 선수 이름이 후행 개념의 근거 안에 있다
                                   (0, "REQUIRES", 2)), vs, ATOMS)   # 선수가 뒤에서야 나온다 — 거꾸로
    assert [(r.source, r.target, r.evidence) for r in rels] == [("Infinite square well", "Stationary states", [0, 1]),
                                                               ("Finite square well", "Infinite square well", [2])]
    assert ("Stationary states -REQUIRES-> Finite square well", "선수 개념이 앞에 나오지 않음") in vs.dropped


def test_compound_name_prerequisite_is_not_trivial_and_capped_per_concept():
    atoms = [AtomItem(0, "Implicit feedback", "Implicit feedback has only positive labels such as clicks.", 1),
             AtomItem(1, "Negative sampling", "Negative sampling draws unobserved items as negatives.", 2),
             AtomItem(2, "Ranking", "Ranking loss orders items by score.", 3),
             AtomItem(3, "Latent factor models for implicit feedback",
                      "Latent factor models for implicit feedback combine negative sampling and a ranking loss.", 4)]
    names = ["Implicit feedback", "Negative sampling", "Ranking loss", "Latent factor models for implicit feedback"]
    vs = verify(_sk([_c(n, [i]) for i, n in enumerate(names)]), atoms, budget=10)
    rels = verify_relations(_edges((3, "REQUIRES", 0), (3, "REQUIRES", 1), (3, "REQUIRES", 2)), vs, atoms)
    assert [(r.source, r.target) for r in rels] == [("Latent factor models for implicit feedback", "Implicit feedback"),
                                                   ("Latent factor models for implicit feedback", "Negative sampling")]
    assert ("Latent factor models for implicit feedback -REQUIRES-> Ranking loss", "선수 수 상한(2)") in vs.dropped


def test_obvious_relations_and_hubs_are_dropped():
    atoms = [AtomItem(0, "HO", "The harmonic oscillator potential defines the harmonic oscillator; Hermite polynomials, "
                      "ground state energy, ladder operators and zero point energy all appear here.", 1)]
    names = ["harmonic oscillator potential", "harmonic oscillator", "Hermite polynomials", "ground state energy",
             "ladder operators", "zero point energy"]
    vs = verify(_sk([_c(n, [0]) for n in names[:5]] + [_c(names[5], [0])]), atoms, budget=10)   # 분량 상한과 무관한 관계 규칙
    rels = verify_relations(_edges((0, "USED_FOR", 1),              # 이름 포함 — 자명
                                   (2, "PART_OF", 1), (3, "PART_OF", 1), (4, "USED_FOR", 1),
                                   (5, "PART_OF", 1),              # harmonic oscillator 연결 4번째 — 상한 3
                                   (1, "PART_OF", 2)), vs, atoms)  # 같은 쌍 반대 방향
    assert len(rels) == 3
    why = [w for _, w in vs.dropped]
    assert "자명함(이름 포함)" in why and "연결 수 상한(3)" in why and "같은 쌍 중복" in why


def test_relation_prompt_numbers_concepts():
    vs = verify(_sk([_c("Infinite square well", [1]), _c("Finite square well", [2])]), ATOMS)
    p = build_relation_prompt(vs, ATOMS, lang="en")
    assert "[C0]" in p and "[C1] (T) Finite square well" in p and "English" in p


def test_score_relations_matches_unordered_gold_pairs():
    gold = dict(GOLD, relations=[{"src": "T1.2", "type": "USED_FOR", "dst": "T1.1"}])
    r = score_relations([(["infinite well"], ["finite square well"]), (["node theorem"], ["finite square well"])], gold)
    assert r["gold_precision"] == 0.5 and r["gold_recall"] == 1.0


def test_topic_and_concept_caps():
    many = [_c("Infinite square well", [1])] + [_c(f"Imaginary lattice {i}", [2]) for i in range(9)]
    vs = verify(SkeletonOut(summary="s", topics=[SkeletonTopicOut(title=f"T{i}", concepts=[]) for i in range(9)]
                            + [SkeletonTopicOut(title="X", concepts=many)]), ATOMS)
    assert [c.name for c in vs.concepts] == ["Infinite square well"]   # 넘친 주제의 개념도 버리지 않는다(이웃 주제와 합친다)
    assert len(vs.topics) == 1                                          # 개념이 없는 주제는 지도에 남기지 않는다
    assert any("초과" in reason for _, reason in vs.dropped)


def test_budget_scales_with_document_size():
    assert concept_budget(2) == (1, 2)          # 원자문서보다 많을 수 없다
    assert concept_budget(9)[1] == 8 and concept_budget(100)[1] == 25 and concept_budget(176)[1] == 33
    assert concept_budget(5000)[1] == 40


def test_overflow_drops_support_and_weakly_grounded_first():
    atoms = [AtomItem(i, f"A{i}", body, i + 1) for i, body in enumerate([
        "pipe pipe pipe and named pipe", "pipe again with shared memory", "pipe here; signal mask once"])]
    cs = [_c("pipe", [0]), _c("named pipe", [0], importance="support"), _c("shared memory", [1]),
          _c("signal mask", [2], importance="support")]
    vs = verify(_sk(cs), atoms, budget=2)
    assert [c.name for c in vs.concepts] == ["pipe", "shared memory"]         # 핵심 먼저, 근거가 많은 것 먼저
    assert sum(1 for _, why in vs.dropped if why.startswith("분량 상한")) == 2


def test_prompt_states_size_budget():
    assert "분량 기준: 원자문서 3개" in build_user_prompt("q.pdf", "quantitative", [], ATOMS, lang="en")


def test_prompt_pins_output_language():
    p = build_user_prompt("q.pdf", "quantitative", [], ATOMS, lang="en")
    assert "출력 언어: English" in p
    assert "출력 언어" not in build_user_prompt("k.pdf", "theory", [], ATOMS, lang="ko")


def test_prompt_shrinks_snippets_but_keeps_every_title():
    atoms = [AtomItem(i, f"Title {i}", "x" * 500, i) for i in range(200)]
    p = build_user_prompt("doc.pdf", "quantitative", [OutlineItem(1, "Lecture 10", 1)], atoms, max_chars=12_000)
    assert "[A199]" in p and "Title 199" in p and "수리형" in p and len(p) <= 12_000


GOLD = {"topics": [{"concepts": [
    {"id": "T1.1", "name": "infinite square well", "aliases": ["infinite well"], "importance": "core"},
    {"id": "T1.2", "name": "finite square well", "importance": "core"},
    {"id": "T1.3", "name": "node theorem", "importance": "support"}]}],
    "not_concepts": ["energy E", "x axis"]}


def test_same_matches_variants_not_generic_words():
    assert same("Infinite Square Wells", "infinite square well")
    assert not same("energy", "energy eigenstate")
    assert not same("finite square well", "infinite square well")


def test_score_recall_precision_noise_dup():
    r = score([["Infinite square well"], ["infinite well"], ["energy E"], ["Hermite polynomials"]], GOLD, n_topics=1)
    assert r["core_recall"] == 0.5 and r["all_recall"] == round(1 / 3, 3)
    assert r["precision"] == 0.5 and r["noise"] == 1 and r["dup_rate"] == 0.25
    assert r["missed_core"] == ["finite square well"] and r["unmatched"] == ["Hermite polynomials"]


def test_relaxed_edges_revive_obvious_drops_and_link_isolated_nodes_only():
    atoms = [AtomItem(0, "PCB", "The process control block stores the state of a process.", 1),
             AtomItem(1, "PCB 2", "Each process has a process control block and an address space.", 2),
             AtomItem(2, "Pipe", "A pipe connects two processes; a named pipe has a name in the file system.", 3),
             AtomItem(3, "Pipe 2", "A pipe is one-way; a named pipe persists.", 4),
             AtomItem(4, "Sched", "The scheduler picks the next process.", 5)]
    concepts = [("process", []), ("process control block", []), ("address space", []), ("pipe", []), ("named pipe", []),
                ("scheduler", [])]
    strict = [("pipe", "named pipe")]
    dropped = [("process control block -PART_OF-> process", "자명함(이름 포함)"),
               ("scheduler -USED_FOR-> named pipe", "자명함(이름 포함)"),          # 함께 나오는 근거가 없다 → 살리지 않는다
               ("process -REQUIRES-> address space", "함께 나오는 근거 없음")]      # 되살리는 대상이 아니다
    out = relaxed_edges(concepts, strict, dropped, atoms)
    got = {(r.source, r.predicate, r.target) for r in out}
    assert ("process control block", "PART_OF", "process") in got
    assert not any("scheduler" in (r.source, r.target) and r.predicate != "RELATED_TO" for r in out)
    assert not any({r.source, r.target} == {"pipe", "named pipe"} for r in out)       # 엄격 간선과 같은 쌍은 없다
    # address space는 연결이 0 → 2번 이상 함께 나온 상대가 없으면(1번뿐) 잇지 않는다 — 이전처럼 모든 공출현을 잇지 않는다
    assert not any("address space" in (r.source, r.target) for r in out)


def test_evidence_prefers_the_defining_atom_over_a_passing_mention():
    atoms = [AtomItem(0, "Boundary conditions", "We will later meet the delta function potential; first, continuity.", 4),
             AtomItem(1, "Finite well", "The finite square well has bound states.", 10),
             AtomItem(2, "Delta function potential", "The delta function potential is an infinitely narrow, deep well.", 34,
                      "definition")]
    vs = verify(_sk([_c("delta function potential", evidence=[0])]), atoms)   # 모델이 지나가는 언급을 근거로 줬다
    assert vs.concepts[0].evidence[0] == 2                                   # 정의하는 원자문서(p.34)가 앞
    assert 0 in vs.concepts[0].evidence                                      # 언급도 근거 목록에는 남는다


def test_shortcut_prerequisite_is_dropped_by_transitive_reduction():
    atoms = [AtomItem(0, "Wells", "Stationary states, the infinite square well and the finite square well appear together.", 1)]
    vs = verify(_sk([_c("Stationary states", [0]), _c("Infinite square well", [0]), _c("Finite square well", [0])]), atoms, budget=10)
    rels = verify_relations(_edges((2, "REQUIRES", 1), (1, "REQUIRES", 0), (2, "REQUIRES", 0)), vs, atoms)
    assert [(r.source, r.target) for r in rels] == [("Finite square well", "Infinite square well"),
                                                   ("Infinite square well", "Stationary states")]
    assert ("Finite square well -REQUIRES-> Stationary states", "다른 경로로 이미 이어짐") in vs.dropped


def test_relation_ids_problem_names_bad_edges_for_the_model():
    assert relation_ids_problem(_edges((0, "REQUIRES", 1)), 2) is None
    msg = relation_ids_problem(_edges((0, "REQUIRES", 5), (1, "IS_A", 1), (0, "PART_OF", 1)), 2)
    assert "C0~C1" in msg and "C0->C5" in msg and "C1->C1" in msg and "C0->C1" not in msg

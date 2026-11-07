"""문서별 학습 지도: 선수 순서·사이클·묶음 순서·PART_OF 접기·핵심 설명 고르기."""
from uuid import uuid4

from app.core.learning_map import PRIOR_GROUP, AtomIn, ConceptIn, build, first_sentences, pick_explanation


def _c(name, order, community=1, local=True, label="G1", pr=0.1):
    return ConceptIn(uuid4(), name, community, local, label, pr, order)


def _names(group):
    return [n.concept.name for n in group.concepts]


def test_requires_puts_prerequisite_first_even_if_introduced_later():
    mutex, sem = _c("Mutex", 1), _c("Semaphore", 5)
    groups = build([mutex, sem], [(mutex.id, sem.id, "REQUIRES")], {}, "prior")
    assert _names(groups[0]) == ["Semaphore", "Mutex"]
    assert groups[0].concepts[1].requires == [sem.id]


def test_cycle_breaks_by_first_appearance():
    a, b = _c("A", 2), _c("B", 1)
    groups = build([a, b], [(a.id, b.id, "REQUIRES"), (b.id, a.id, "REQUIRES")], {}, "prior")
    assert _names(groups[0]) == ["B", "A"]


def test_foreign_concepts_form_prior_group_first_and_groups_follow_requires():
    thread = _c("Thread", 0, community=9, local=False, label="6-concprog")
    race = _c("Race", 1, community=1, label="Sharing")
    sem = _c("Semaphore", 9, community=2, label="Semaphores")
    lock = _c("Lock", 3, community=3, label="Locks")
    rels = [(lock.id, sem.id, "REQUIRES"), (race.id, thread.id, "REQUIRES")]
    groups = build([thread, race, sem, lock], rels, {}, "먼저 알아둘 개념")
    assert groups[0].key == PRIOR_GROUP and groups[0].label == "먼저 알아둘 개념"
    labels = [g.label for g in groups[1:]]
    assert labels.index("Semaphores") < labels.index("Locks")  # Locks가 Semaphores에 기댄다


def test_part_of_nests_children_and_survives_cycles():
    whole, part = _c("Allocator", 0), _c("Free list", 1)
    g = build([whole, part], [(part.id, whole.id, "PART_OF")], {}, "p")[0]
    assert _names(g) == ["Allocator"] and [c.concept.name for c in g.concepts[0].children] == ["Free list"]
    x, y, z = _c("X", 0), _c("Y", 1), _c("Z", 2)
    g = build([x, y, z], [(x.id, y.id, "PART_OF"), (y.id, z.id, "PART_OF"), (z.id, x.id, "PART_OF")], {}, "p")[0]
    total = len(g.concepts) + sum(len(n.children) for n in g.concepts)
    assert total == 3  # 사이클이어도 개념이 사라지지 않는다


def test_explanation_prefers_named_definition_then_any_definition_then_first():
    sem = _c("Semaphore", 0)
    first = AtomIn(uuid4(), "Intro", "Threads share memory.", 0, "fact", 1)
    other_def = AtomIn(uuid4(), "Mutex", "A mutex is a lock.", 5, "definition", 3)
    named = AtomIn(uuid4(), "Semaphore basics", "A semaphore is a counter. It has P and V. Extra.", 9, "definition", 4)
    assert pick_explanation(sem, [first, other_def, named]) is named
    assert pick_explanation(sem, [first, other_def]) is other_def
    assert pick_explanation(sem, [first]) is first
    g = build([sem], [], {sem.id: [first, named]}, "p")[0]
    node = g.concepts[0]
    assert node.explanation == "A semaphore is a counter. It has P and V."
    assert node.explanation_atom.page == 4


def test_first_sentences_strips_markdown_and_caps_length():
    assert first_sentences("- 세마포어는 정수 변수다. P와 V 연산만 허용한다. 셋째.") == "세마포어는 정수 변수다. P와 V 연산만 허용한다."
    assert len(first_sentences("word " * 200, max_chars=50)) <= 50

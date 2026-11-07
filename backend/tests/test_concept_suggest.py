"""개념 추가 후보(core/concept_review.suggest) — 순수 함수, DB·LLM 없음."""
from app.core.concept_review import CandidateIn, name_variants, suggest

TOPICS = [
    {"title": "Process", "concepts": [
        {"name": "Process Control Block (PCB)", "aliases": []},
        {"name": "fork()", "aliases": []},
        {"name": "Zombie Process", "removed": True},
    ]},
    {"title": "Scheduling", "concepts": [{"name": "CPU Scheduling", "aliases": []}]},
]


def _c(name, n, heading=False, start=0):
    return CandidateIn(name, tuple(range(start, start + n)), heading)


def test_name_variants_cover_parens_calls_and_plural():
    assert {"pcb", "processcontrolblock"} <= name_variants("Process Control Block (PCB)")
    assert "fork" in name_variants("fork()")
    assert "queue" in name_variants("queues")


def test_existing_removed_and_variant_names_are_excluded():
    cands = [_c("PCB", 9), _c("fork", 9), _c("zombie process", 9), _c("child process", 5)]
    names = [s.name for s in suggest(cands, TOPICS, {}, set())]
    assert names == ["child process"]


def test_generic_words_and_single_atom_terms_are_dropped_or_ranked_low():
    cands = [_c("effects", 20), _c("offers several advantages", 20), _c("turnaround time", 1),
             _c("mechanism", 20, heading=True), _c("ready queue", 12)]
    out = suggest(cands, TOPICS, {}, set())
    names = [s.name for s in out]
    assert "effects" not in names and "offers several advantages" not in names and "turnaround time" not in names
    assert names.index("ready queue") < names.index("mechanism")


def test_name_fragments_rank_below_new_terms_and_topic_follows_evidence():
    cands = [_c("CPU", 20, heading=True), _c("response time", 12, start=10)]
    out = suggest(cands, TOPICS, {i: 1 for i in range(10, 30)}, {10, 11})
    assert [s.name for s in out] == ["response time", "CPU"]
    assert out[0].topic == 1 and out[0].evidence[:2] == (10, 11) and "정의 문장 2곳" in out[0].reason

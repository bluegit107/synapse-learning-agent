"""구조 우선 + 승격 게이트의 순수 함수들(~0027) — DB·네트워크 없이 돈다."""
import uuid

import numpy as np

from app.core import cost
from app.core.chunking import split_markdown
from app.core.extract import extract_keyword_candidates
from app.core.hierarchy import StructurePlacement, structure_partition
from app.core.normalize import norm_key, singularize
from app.core.promotion import (
    AtomInput,
    card_targets,
    collect_candidates,
    effective_threshold,
    promote,
    title_key_sets,
)
from app.core.relations import (
    ConceptOccurrence,
    Pair,
    Placement,
    check_part_of,
    cooccurring_pairs,
    make_batches,
    orient,
)
from app.core.structure import assign_section, build_sections, skeleton, text_density

# --- 표기 정규화 -------------------------------------------------------

def test_norm_key_unifies_case_plural_hyphen_space_and_call_parens():
    assert norm_key("Memory Leaks") == norm_key("memory leak")
    assert norm_key("multi-core processors") == norm_key("multicore processor") == norm_key("multi core processor")
    assert norm_key("fork()") == norm_key("Fork")
    assert norm_key("Processes") == norm_key("process")


def test_singularize_is_conservative():
    """틀려도 '병합 안 됨' 쪽으로만 틀린다 — 단수형 단어를 잘라 다른 단어와 합치지 않는다."""
    for w in ("status", "analysis", "process", "class", "bus", "linux", "series"):
        assert singularize(w) == w
    assert singularize("policies") == "policy"
    assert norm_key("caches") == norm_key("cache")


def test_norm_key_keeps_distinct_terms_distinct():
    assert norm_key("thread") != norm_key("thread stack")
    assert norm_key("IP address") != norm_key("IP")


# --- 통계 키프레이즈 (KeyBERT 대체) ---------------------------------------------------

def test_keyphrases_need_no_embedder_and_skip_stopword_edges():
    text = (
        "A zombie process is a terminated process that has not been reaped. "
        "The parent process reaps the zombie process by calling waitpid. "
        "If the parent terminates, init reaps the orphaned zombie process."
    )
    got = extract_keyword_candidates(text, top_n=8)
    assert any("zombie process" in g.lower() for g in got)
    assert all(g.split()[0].lower() not in {"the", "a", "is", "by"} for g in got)
    assert extract_keyword_candidates("") == []


# --- 후보 집계 + 승격 게이트 ------------------------------------------------------------

def _atoms():
    bodies = [
        ("Fork basics", "fork creates a child process. The child process gets a copy of memory.", ("tag1",)),
        ("Child process", "A child process runs concurrently with the parent process.", ()),
        ("Zombie", "A terminated child process becomes a zombie process until reaped.", ()),
        ("Reaping", "The parent calls waitpid to reap a child process.", ()),
        ("Signals", "A signal notifies a process. SIGCHLD is sent when a child process stops.", ()),
        ("Kinross example", "The example uses Kinross, Scotland as a host name once.", ()),
    ]
    return [AtomInput(i, t, b, ("Processes", t), tags) for i, (t, b, tags) in enumerate(bodies)]


def test_doc_frequency_counts_body_occurrences_across_atoms_after_normalization():
    cands = collect_candidates(_atoms(), headings=["Processes", "Zombie"])
    child = cands[norm_key("child process")]
    assert child.doc_freq == 5          # "child process" / "child processes" 모두 같은 키
    assert child.display.lower() == "child process"


def test_gate_promotes_frequent_or_heading_terms_and_drops_one_offs():
    cands = collect_candidates(_atoms(), headings=["Processes", "Zombie Process"])
    promoted = {p.key: p for p in promote(cands, threshold=3, total_atoms=6)}
    assert norm_key("child process") in promoted and promoted[norm_key("child process")].reason == "frequency"
    assert norm_key("Kinross, Scotland") not in promoted      # 한 번 나오는 예시 지명
    assert all(p.doc_freq >= 2 or p.reason != "heading" for p in promoted.values())


def test_pinned_terms_are_promoted_regardless_of_frequency():
    cands = collect_candidates(_atoms(), headings=[], forced=["Zombie Processes"])
    key = norm_key("zombie process")
    assert cands[key].doc_freq == 1
    got = promote(cands, threshold=99, pinned={key}, total_atoms=6)
    assert [(p.key, p.reason) for p in got] == [(key, "user")]


def test_effective_threshold_scales_down_for_small_corpora():
    assert effective_threshold(5, 20) == 2
    assert effective_threshold(5, 40) == 4
    assert effective_threshold(5, 90) == 5      # 강의 한 개(원자문서 수십~백 개)는 설정값 그대로
    assert effective_threshold(3, 5000) == 3


def test_card_targets_are_anchor_atoms_not_every_mention():
    cands = collect_candidates(_atoms(), headings=[])
    promoted = promote(cands, threshold=3, total_atoms=6)
    targets = card_targets(promoted, title_key_sets(_atoms()), per_concept=1)
    mentioned = {i for p in promoted for i in p.atom_indices}
    assert targets <= mentioned and len(targets) <= len(promoted)


# --- 구조 스켈레톤 ---------------------------------------------------------------------

def test_sections_follow_headings_and_skeleton_nests():
    text = "# Ch1 Cells\nintro\n## Organelles\nmito\n## Membrane\nlipid\n# Ch2 Energy\natp"
    sections = build_sections(text)
    assert [s.path for s in sections] == [
        ("Ch1 Cells",), ("Ch1 Cells", "Organelles"), ("Ch1 Cells", "Membrane"), ("Ch2 Energy",),
    ]
    tree = skeleton(sections)
    assert [n["title"] for n in tree] == ["Ch1 Cells", "Ch2 Energy"]
    assert [c["title"] for c in tree[0]["children"]] == ["Organelles", "Membrane"]


def test_packed_chunk_remembers_its_sections_and_atoms_map_by_overlap():
    text = "## Fork\nfork makes a child.\n\n## Exec\nexec replaces the program image."
    chunks = split_markdown(text)
    assert len(chunks) == 1 and chunks[0].sections == (("Fork",), ("Exec",))
    assert assign_section("Exec replaces image", "exec loads a new program", chunks[0].sections) == ("Exec",)
    assert assign_section("Fork", "fork creates", chunks[0].sections) == ("Fork",)


def test_text_density_flags_scanned_pdfs():
    assert text_density([0, 3, 0, 10]).looks_scanned
    assert not text_density([400, 350, 500]).looks_scanned


# --- 비용 추정 --------------------------------------------------------------------------

def test_fit_to_cap_raises_threshold_until_under_cap():
    unit = cost.UnitCosts(decompose=0.001, relate=0.01, card=0.002, embed_atom=0.0)
    curve = {5: cost.GateOutcome(400, 400, 3000), 6: cost.GateOutcome(200, 200, 900), 7: cost.GateOutcome(50, 50, 60)}
    base = cost.plan(100, 700, curve[5], unit, 5)
    fitted = cost.fit_to_cap(100, 700, curve, unit, 5, cap_usd=base.usd / 2)
    assert fitted.threshold > 5 and fitted.raised_from == 5 and fitted.usd <= base.usd / 2 and fitted.fits_cap


def test_fit_to_cap_reports_when_nothing_fits():
    unit = cost.UnitCosts(decompose=1.0, relate=0.0, card=0.0, embed_atom=0.0)
    curve = {5: cost.GateOutcome(1, 1, 0), 6: cost.GateOutcome(0, 0, 0)}
    p = cost.fit_to_cap(10, 10, curve, unit, 5, cap_usd=1.0)   # 분해만으로 $10
    assert not p.fits_cap


def test_unit_costs_use_history_over_defaults():
    hist = {"decompose": (1000.0, 1000.0)}
    u = cost.unit_costs("google/gemini-2.5-flash", "bge-m3", hist)
    assert abs(u.decompose - (1000 * 0.30 + 1000 * 2.50) / 1e6) < 1e-12


# --- 관계 쌍·배치·방향 -------------------------------------------------------------------

def test_pairs_put_earlier_concept_as_a_for_requires_hypothesis():
    occ = [ConceptOccurrence("thread", "thread", (5, 6, 9)), ConceptOccurrence("process", "process", (1, 5, 6))]
    pairs = cooccurring_pairs(occ)
    assert pairs == [Pair("process", "thread", (5, 6), 2)]      # process가 먼저 소개됨 → "thread REQUIRES process"
    assert orient(pairs[0], "REQUIRES", subject_is_a=False) == ("thread", "process")
    assert orient(pairs[0], "RELATED_TO", subject_is_a=False) == ("process", "thread")  # 대칭 관계는 고정 방향


def test_batches_respect_pair_and_token_budgets():
    occ = [ConceptOccurrence(f"c{i}", f"c{i}", (0, 1)) for i in range(12)]
    pairs = cooccurring_pairs(occ, budget=66)
    batches = make_batches(pairs, {0: 500, 1: 500})
    assert sum(len(b.pairs) for b in batches) == len(pairs)
    assert all(len(b.pairs) <= 30 for b in batches)


def test_part_of_check_flips_when_headings_nest_the_other_way():
    process = Placement(heading_paths=(("Processes",),), atom_paths=(("Processes",), ("Processes", "States")))
    running = Placement(heading_paths=(("Processes", "States: Running"),), atom_paths=(("Processes", "States: Running"),))
    assert check_part_of(child=running, parent=process) == "consistent"
    assert check_part_of(child=process, parent=running) == "flipped"      # "process PART_OF Running" — 뒤집는다


def test_part_of_check_queues_body_only_contradiction_and_leaves_unknown_alone():
    shell = Placement(heading_paths=(("Shell",),), atom_paths=(("Shell",),))
    fg = Placement(heading_paths=(), atom_paths=(("Shell",), ("Shell",)))
    assert check_part_of(child=shell, parent=fg) == "conflict"
    assert check_part_of(child=Placement((), ()), parent=Placement((), ())) == "unverified"


# --- 구조 우선 계층 --------------------------------------------------------------------

def test_structure_partition_groups_by_document_then_heading_and_labels_with_headings():
    ids = [uuid.uuid4() for _ in range(6)]
    names = ["fork", "exec", "wait", "socket", "bind", "listen"]
    places = [
        StructurePlacement("1-procs", "Process Control", ("Process Control",)),
        StructurePlacement("1-procs", "Process Control", ("Process Control",)),
        StructurePlacement("1-procs", "Reaping", ("Reaping",)),
        StructurePlacement("5-net", "Sockets", ("Sockets",)),
        StructurePlacement("5-net", "Sockets", ("Sockets",)),
        StructurePlacement("5-net", "Sockets", ("Sockets",)),
    ]
    out = structure_partition(ids, names, places, np.eye(6), [])
    assert {c.category for c in out[:3]} == {"1-procs"} and {c.category for c in out[3:]} == {"5-net"}
    assert out[0].community == out[1].community != out[2].community
    assert out[0].label == "Process Control" and out[3].label == "Sockets"


def test_cost_meter_accumulates_real_tokens_and_flags_cap():
    from app.agents.ingestion import CostMeter

    m = CostMeter(cap_usd=0.01, prices={"m": (1.0, 5.0)}, spent_usd=0.004)
    m.add("m", 1000, 1000)          # 0.001 + 0.005
    assert abs(m.spent_usd - 0.010) < 1e-9 and m.exceeded
    m2 = CostMeter(cap_usd=None, prices={}, spent_usd=0.0)
    m2.add("x", 10_000_000, 0)
    assert not m2.exceeded          # 상한 없음(확인 후 계속)
    m2.add("x", None, None)         # 토큰 없는 호출(임베딩)은 더하지 않는다

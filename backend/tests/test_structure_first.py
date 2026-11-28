"""구조 우선·용어 후보·비용 추정의 순수 함수들(~0025) — DB·네트워크 없이 돈다."""
import uuid

import numpy as np

from app.core import cost
from app.core.candidates import AtomInput, collect_candidates
from app.core.chunking import split_markdown
from app.core.extract import extract_keyword_candidates
from app.core.hierarchy import StructurePlacement, structure_partition
from app.core.normalize import norm_key, singularize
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

def test_cost_plan_counts_one_card_call_per_concept_and_flags_cap():
    """개념 수는 원자문서 수에 완만하게 늘고(실측 160~424개 → 22~35개), 카드는 개념마다 호출 1회(DECISIONS 0054) — 장수는 개념 × 1.6."""
    assert cost.estimate_concepts(30) == 12 and cost.estimate_concepts(424) == 36 and cost.estimate_concepts(5000) == 45
    assert cost.estimate_concepts(3) == 3                       # 원자문서보다 많을 수 없다
    unit = cost.UnitCosts(card=0.002, embed_atom=0.0)
    p = cost.plan(10, 160, unit, cap_usd=1.0)
    assert p.concepts == 20 and p.cards == 32 and abs(p.usd - 20 * 0.002) < 1e-9 and p.fits_cap
    assert cost.plan(10, 5000, unit, cap_usd=1.0).concepts == 45
    assert not cost.plan(10, 100, unit, cap_usd=0.01).fits_cap   # 개념 16개 × $0.002


def test_unit_costs_use_history_over_defaults():
    hist = {"concept_cards": (1000.0, 1000.0)}   # 개념 1개의 카드 호출 실측 평균
    u = cost.unit_costs("google/gemini-2.5-flash", "bge-m3", hist)
    assert abs(u.card - (1000 * 0.30 + 1000 * 2.50) / 1e6) < 1e-12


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

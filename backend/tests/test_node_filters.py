"""노드 품질 규칙(N2~N5, 2026-10-07 도메인 검증) — 분야마다 진짜 개념은 남기고 조각·기호·일반어는 거른다."""
import pytest

from app.core.candidates import AtomInput, _acceptable_term, collect_candidates, find_abbreviations


@pytest.mark.parametrize("term", [
    "general solution", "potential", "sgRNA", "dCas9", "SARS-CoV-2", "2009 recession", "DNA", "mutual exclusion", "I/O",
    "harmonic oscillator", "GDP per capita", "AI preparedness",
])
def test_domain_concepts_survive(term):
    assert _acceptable_term(term)


@pytest.mark.parametrize("term", [
    "effects", "high", "several advantages", "remains high", "offers several advantages", "Impact of Higher",
    "2 percent", "1 2 billion", "Five years", "2025 growth", "U S", "lel", "E2", "z0", "Hn(u)", "/a/", "open_listenfd",
])
def test_fragments_symbols_and_general_words_are_rejected(term):
    assert not _acceptable_term(term)


def test_schwartz_hearst_abbreviations():
    text = ("Growth in emerging market and developing economies (EMDEs) slowed. Low-income countries (LICs) face debt. "
            "Non-homologous end joining (NHEJ) repairs DNA. The value (x) is small.")
    found = find_abbreviations([text])
    assert found["EMDEs"] == "emerging market and developing economies"
    assert found["LICs"] == "Low-income countries" and found["NHEJ"] == "Non-homologous end joining"
    assert "x" not in found


def test_abbreviation_merges_with_long_form_and_drops_glued_fragments():
    atoms = [
        AtomInput(0, "Outlook", "Low-income countries (LICs) grew slowly. LICs face high debt.", tag_candidates=("LICs",)),
        AtomInput(1, "Debt", "Debt in LICs rose. Low-Income Countries LICs remain vulnerable.", tag_candidates=("Low-Income Countries LICs",)),
    ]
    cands = collect_candidates(atoms, [])
    displays = {c.display for c in cands.values()}
    assert "Low-income countries (LICs)" in displays
    assert not any(d in displays for d in ("LICs", "Low-Income Countries LICs"))
    merged = next(c for c in cands.values() if c.display == "Low-income countries (LICs)")
    assert merged.atom_indices == [0, 1]

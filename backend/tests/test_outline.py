"""저자 구조 복원(S0) — 본문 목차를 제목으로, OCR 잡음 제목은 내린다."""
from app.core.outline import clean_headings, inline_contents, parse_contents, restore_structure

LECTURE = """Lecture 11
Contents
1 The Infinite Square Well 1
2 The Finite Square Well 4
1 The Infinite Square Well
In our last lecture we examined a particle on a circle.
2 The Finite Square Well
Now the walls have finite height.
"""


def test_inline_contents_turns_entries_into_headings_after_the_block():
    assert [e[1] for e in parse_contents(LECTURE)] == ["The Infinite Square Well", "The Finite Square Well"]
    out, n = inline_contents(LECTURE)
    assert n == 2
    assert "## The Infinite Square Well\nIn our last lecture" in out
    assert "## The Finite Square Well\nNow the walls" in out
    assert "1 The Infinite Square Well 1" in out          # 목차 블록 자체는 그대로


def test_noise_headings_are_demoted_but_real_ones_kept():
    text = "## , , , . .\nbody\n## Unit 2 - Useful Phrases\nmore\n## I I l. I\nx"
    out, n = clean_headings(text)
    assert n == 2 and "## Unit 2 - Useful Phrases" in out and "## , , ," not in out


def test_no_contents_no_change():
    text = "# Semaphores\nP and V."
    assert restore_structure(text) == (text, {"headings_dropped": 0, "contents_inlined": 0})

"""본문이 아닌 부분 거르기 — 참고문헌·감사의 글 절, 제목 없는 인용 블록."""
from app.core.backmatter import is_reference_block, strip_back_matter

REFS = "\n".join(
    f"{i}. Zhang F, Cong L, Ran FA et al. Multiplex genome engineering. Science 2013; 339: 819-823. doi:10.1126/science.{i}"
    for i in range(1, 8)
)


def test_reference_section_is_removed_until_next_same_level_heading():
    text = f"# CRISPR\nCas9 cuts DNA.\n\n## Limitations\nOff-target effects.\n\n## References\n{REFS}\n\n# Appendix A\nKept text."
    out, removed = strip_back_matter(text)
    assert "References" in removed and "Zhang" not in out
    assert "Off-target effects." in out and "Kept text." in out


def test_korean_and_numbered_titles():
    _, removed = strip_back_matter("## 1. 서론\n본문\n\n## 참고문헌\n김철수(2020). 논문.\n\n## 감사의 글\n고마워요")
    assert removed == ["참고문헌", "감사의 글"]


def test_untitled_citation_block_is_removed_but_prose_with_years_is_kept():
    prose = ("The 2008 crisis and the 2020 pandemic both lowered growth. Central banks cut rates in 2020 and "
             "raised them again in 2022 as inflation rose above target in most economies.")
    out, removed = strip_back_matter(f"# Outlook\n{prose}\n\n{REFS}")
    assert "(인용 블록)" in removed and "Zhang" not in out and "pandemic" in out
    assert not is_reference_block(prose)


def test_nothing_removed_from_ordinary_text():
    text = "# Semaphores\nP and V operations.\n\n## Producer-consumer\nTwo semaphores count slots."
    assert strip_back_matter(text) == (text, [])

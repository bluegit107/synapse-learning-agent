"""구조 기반 분할 — LLM 이전 결정적 전처리."""
from app.core.chunking import MAX_CHUNK_TOKENS, split_markdown


def test_heading_path_is_tracked():
    md = "# 1장\n본문 A\n\n## 1.1절\n본문 B"
    chunks = split_markdown(md)
    paths = [c.heading_path for c in chunks]
    assert ("1장",) in paths
    assert ("1장", "1.1절") in paths


def test_preamble_before_first_heading_kept():
    """제목 없이 시작하는 문서의 앞부분을 버리면 안 된다."""
    chunks = split_markdown("서문입니다.\n\n# 1장\n본문")
    assert any("서문" in c.text for c in chunks)


def test_no_heading_document_returns_single_section():
    assert len(split_markdown("제목 없는 평문입니다.")) == 1


def test_long_section_split_at_paragraph_boundary():
    """문장 중간을 끊으면 이후 원자 분해가 망가진다."""
    para = "문단입니다. " * 200
    chunks = split_markdown(f"# 제목\n{para}\n\n{para}\n\n{para}")
    assert len(chunks) > 1
    for c in chunks:
        assert c.approx_tokens <= MAX_CHUNK_TOKENS * 1.6


def test_tiny_fragment_merged_into_previous():
    chunks = split_markdown("# 제목\n충분히 긴 본문입니다. " * 10 + "\n\n짧음")
    assert all(len(c.text) > 10 for c in chunks)


def test_order_is_monotonic():
    chunks = split_markdown("# A\n본문1\n\n# B\n본문2\n\n# C\n본문3")
    orders = [c.order for c in chunks]
    assert orders == sorted(orders)


def test_empty_document_yields_nothing():
    assert split_markdown("   \n\n  ") == []


def test_short_sibling_sections_are_packed_with_titles_kept():
    """슬라이드처럼 짧은 형제 섹션은 묶어서 LLM 호출 수를 줄이고, 제목은 청크 안에 남긴다."""
    md = "# 강의\n\n## 프로세스\n실행 중인 프로그램.\n\n## 스레드\n프로세스 안의 흐름.\n\n## 시그널\n비동기 알림."
    chunks = split_markdown(md)
    packed = [c for c in chunks if "### 프로세스" in c.text]
    assert len(packed) == 1
    assert "### 스레드" in packed[0].text and "### 시그널" in packed[0].text
    assert packed[0].heading_path == ("강의",)


def test_packing_never_exceeds_budget_or_mixes_parents():
    body = "문장입니다. " * 120   # 섹션 하나가 예산의 절반 남짓
    md = f"# A\n\n## a1\n{body}\n\n## a2\n{body}\n\n# B\n\n## b1\n짧음 본문입니다 충분히."
    chunks = split_markdown(md)
    assert all(c.approx_tokens <= MAX_CHUNK_TOKENS for c in chunks)
    assert not any("### a2" in c.text and "b1" in c.text for c in chunks)

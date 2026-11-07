"""원문 쪽 앵커: 파싱 텍스트의 쪽 경계 → 청크·목차 → 원본 쪽. LLM 없음."""
from app.core import parsing
from app.core.anchoring import (
    anchor_snippet,
    chunk_anchors,
    heading_pages,
    locate_chunks,
    locate_claim,
    pages_for,
)
from app.core.chunking import Chunk, split_markdown
from app.core.normalize import tokens


class _Page:
    def __init__(self, text):
        self.text = text

    def extract_text(self, visitor_text=None):
        return self.text


class _Item:
    def __init__(self, title):
        self.title = title


def _parse(pages, outline=None, dest=None):
    class _Reader:
        def __init__(self, _buf):
            self.pages = [_Page(t) for t in pages]
            if outline is not None:
                self.outline = outline

        def get_destination_page_number(self, item):
            return dest[item.title]

    orig = parsing.PdfReader
    parsing.PdfReader = _Reader
    try:
        return parsing._parse_pdf(b"%PDF")
    finally:
        parsing.PdfReader = orig


def test_page_spans_keep_original_page_numbers_after_blank_pages():
    parsed = _parse(["Cells are the unit of life.", "", "Mitochondria make ATP."])
    pages = [p for p, _, _ in parsed.page_spans]
    assert pages == [0, 2]  # 빈 2쪽(1)을 건너뛰어도 원래 번호
    for p, s, e in parsed.page_spans:
        assert parsed.text[s:e] in ("Cells are the unit of life.", "Mitochondria make ATP.")


def test_outline_heading_belongs_to_its_page_and_maps_section():
    parsed = _parse(
        ["Cells are the unit of life.", "Mitochondria make ATP."],
        outline=[_Item("Chapter 1 Cells"), [_Item("1.1 Organelles")]],
        dest={"Chapter 1 Cells": 0, "1.1 Organelles": 1},
    )
    assert heading_pages(parsed.text, parsed.page_spans) == {"Chapter 1 Cells": 0, "1.1 Organelles": 1}


def test_chunks_map_to_pages_in_order():
    names = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"]  # 숫자만 다르면 머리글로 지워진다
    parsed = _parse([f"# Part {n}\nTopic {n} explains a long idea about {n.lower()}." for n in names])
    chunks = split_markdown(parsed.text)
    anchors = chunk_anchors(parsed.text, chunks, parsed.page_spans)
    firsts = [anchors[c.order][0] for c in chunks]
    assert firsts == sorted(firsts) and None not in firsts
    assert anchors[chunks[0].order][2].startswith("Topic Alpha")


def test_repeated_line_does_not_pull_next_chunk_backwards():
    text = "# A\nsame line\nalpha\n\n# B\nsame line\nbeta"
    chunks = [Chunk("same line\nalpha", ("A",), 0), Chunk("same line\nbeta", ("B",), 1)]
    a, b = locate_chunks(text, chunks)
    assert b[0] > a[1]  # 두 번째 청크의 "same line"은 두 번째 것


def test_missing_chunk_is_none_and_no_pages_without_spans():
    assert locate_chunks("abc", [Chunk("zzz", (), 0)]) == [None]
    assert pages_for((0, 3), ()) is None


def test_anchor_snippet_drops_bullet_and_packed_heading():
    c = Chunk("### Fork\n- fork creates a child process", ("P",), 0)
    assert anchor_snippet(c) == "fork creates a child process"


# --- 인용 문장 → 원문 위치(locate_claim) ---

PAGES = [
    (10, "## What is a Process?\n- Process is a running program.\n- A program is a passive entity stored on disk."),
    (11, "## Process States\n- Running: executing instructions on a CPU.\n- Ready: ready to run but the OS has chosen not to.\n- Blocked: waiting for an I/O to complete."),
    (12, "## Process API\n- fork() creates a new child process.\n- exec() loads a different program into the process."),
]


def test_locate_claim_moves_to_page_with_the_cited_sentence():
    # 저장 쪽은 10(원자문서 전체와 겹침이 큰 쪽으로 추정)이지만 문장은 12쪽의 fork() 줄을 가리킨다
    hit = locate_claim(PAGES, "fork()는 새 자식 프로세스를 만든다(creates a new child process).",
                       "Process API: fork creates a child process; exec loads a program.", (10, 11), tokens)
    assert hit is not None
    page, anchor = hit
    assert page == 12
    assert anchor.startswith("fork() creates a new child process.")


def test_locate_claim_picks_line_not_slide_title():
    hit = locate_claim(PAGES, "Blocked 상태는 I/O 완료를 기다리는 상태다.", "Process states: running, ready, blocked.", (11, 11), tokens)
    assert hit is not None
    page, anchor = hit
    assert page == 11
    assert "Blocked: waiting for an I/O" in anchor
    assert not anchor.startswith("##")


def test_locate_claim_short_line_is_extended_to_min_length():
    pages = [(0, "## Title\n- PCB\n- holds register context for each process\n- other")]
    page, anchor = locate_claim(pages, "PCB", "PCB", (0, 0), tokens)
    assert page == 0 and anchor.startswith("PCB holds register context")
    assert len(anchor) >= 40


def test_locate_claim_returns_none_without_overlap_or_range():
    assert locate_claim(PAGES, "광합성은 엽록체에서 일어난다", "photosynthesis chloroplast", (10, 12), tokens) is None
    assert locate_claim(PAGES, "fork", "fork", (None, None), tokens) is None


def test_locate_claim_stays_within_slack():
    far = [(0, "fork() creates a new child process."), (20, "unrelated text here")]
    assert locate_claim(far, "fork creates a child process", "fork child process", (20, 20), tokens, slack=2) is None

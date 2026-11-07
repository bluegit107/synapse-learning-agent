"""파서: pdf/docx/txt/md → chunking.split_markdown이 먹을 수 있는 텍스트로 변환."""
import io

import pytest
from docx import Document
from pypdf import PdfWriter

from app.core.parsing import parse_source


def _docx_bytes() -> bytes:
    doc = Document()
    doc.add_heading("1주차", level=1)
    doc.add_paragraph("환경 구축을 먼저 한다.")
    doc.add_heading("소제목", level=2)
    doc.add_paragraph("인증 E2E를 확인한다.")
    doc.add_paragraph("")  # 빈 문단은 버려져야 한다
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_txt_is_utf8_decoded():
    assert parse_source("안녕하세요".encode(), "txt") == "안녕하세요"


def test_md_passthrough():
    raw = "# 제목\n\n본문"
    assert parse_source(raw.encode("utf-8"), "md") == raw


def test_docx_headings_become_markdown():
    text = parse_source(_docx_bytes(), "docx")
    assert "# 1주차" in text
    assert "## 소제목" in text
    assert "환경 구축을 먼저 한다." in text
    assert "\n\n\n" not in text  # 빈 문단이 버려졌는지


def test_pdf_blank_document_returns_empty_string():
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    assert parse_source(buf.getvalue(), "pdf") == ""


def test_unsupported_type_raises():
    with pytest.raises(ValueError):
        parse_source(b"data", "hwp")


def test_pdf_slide_deck_drops_running_header_and_marks_titles():
    """반복 머리글 제거 + 가장 큰 글자를 슬라이드 제목으로(도형 텍스트가 먼저 뽑혀도)."""
    from app.core import parsing

    titles = ["Processes", "Signals", "Exceptions", "Context Switch", "Fork", "Zombies"]
    points = ["fork creates", "kill sends", "traps are", "kernel saves", "child returns", "reap them"]

    class _Page:
        def __init__(self, i):
            self.i = i

        def extract_text(self, visitor_text=None):
            parts = [
                (10.0, f"box {titles[self.i].lower()}"),   # 도형 안 텍스트가 제목보다 먼저 나온다
                (40.0, titles[self.i]),
                (20.0, f"\uf06e {points[self.i]}"),
                (12.0, "Sogang University"),
                (12.0, f"{self.i}Bryant and O'Hallaron, CS:APP"),
            ]
            if visitor_text:
                for size, t in parts:
                    visitor_text(t, [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 0, 0], None, size)
            return "\n".join(t for _, t in parts)

    class _Reader:
        def __init__(self, _buf):
            self.pages = [_Page(i) for i in range(6)]

    orig = parsing.PdfReader
    parsing.PdfReader = _Reader
    try:
        parsed = parsing._parse_pdf(b"%PDF")
        text = parsed.text
    finally:
        parsing.PdfReader = orig
    assert "Sogang" not in text and "Bryant" not in text
    assert "## Processes\n" in text and "- fork creates" in text
    assert "## box" not in text


def test_pdf_reports_page_letters_and_uses_outline_as_headings():
    """책갈피(목차)가 있으면 그 제목이 상위 헤딩이 되고, 페이지별 글자 수를 스캔본 경고용으로 돌려준다."""
    from app.core import parsing

    class _Page:
        def __init__(self, text):
            self.text = text

        def extract_text(self, visitor_text=None):
            return self.text

    class _Item:
        def __init__(self, title):
            self.title = title

    class _Reader:
        def __init__(self, _buf):
            self.pages = [_Page("Cells are the unit of life."), _Page(""), _Page("Mitochondria make ATP.")]
            self.outline = [_Item("Chapter 1 Cells"), [_Item("1.1 Organelles")]]

        def get_destination_page_number(self, item):
            return {"Chapter 1 Cells": 0, "1.1 Organelles": 2}[item.title]

    orig = parsing.PdfReader
    parsing.PdfReader = _Reader
    try:
        parsed = parsing._parse_pdf(b"%PDF")
    finally:
        parsing.PdfReader = orig
    assert parsed.page_letters[1] == 0 and parsed.page_letters[0] > 10
    assert parsed.text.index("# Chapter 1 Cells") < parsed.text.index("Cells are")
    assert "## 1.1 Organelles\nMitochondria" in parsed.text.replace("\n\n", "\n")

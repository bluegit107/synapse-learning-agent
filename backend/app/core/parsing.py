"""문서 파서 — 업로드 원본 바이트를 마크다운 유사 텍스트로 바꾼다.

파이프라인의 맨 앞: 파싱 → [언어 감지] → 구조 분할(chunking.py) → 원자 분해.
여기서는 LLM을 부르지 않는다 — 결정적 전처리만 한다. docx의 제목 스타일을 `#` 마크다운
헤딩으로 바꿔두는 이유는 `core/chunking.split_markdown`이 헤딩 계층으로 분할하기 때문이다.
"""
from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass

from docx import Document as DocxDocument
from pypdf import PdfReader

from app.core.page_diagnosis import PageDiagnosis, diagnose

SUPPORTED_TYPES = frozenset({"pdf", "docx", "txt", "md", "markdown"})


@dataclass(frozen=True)
class ParsedSource:
    text: str
    # 페이지별 글자 수(문자만, 머리글 제거 전). PDF만 채운다 — 스캔본 사전 경고(core/structure.text_density)용
    page_letters: list[int] | None = None
    # 원본 쪽 경계: (쪽 번호 0-기준, text 안 start, end). PDF만 — 원자문서를 원문 쪽에 이어 준다.
    # text 자체는 이 정보가 없던 때와 바이트 단위로 같다(청크 순서·order_in_source가 바뀌면 안 된다).
    page_spans: tuple[tuple[int, int, int], ...] = ()
    # 쪽 진단: 쪽마다 글자·그림·수식·깨짐 — 비전으로 다시 읽을 쪽을 고른다. PDF만
    page_diagnoses: tuple[PageDiagnosis, ...] = ()


def parse_source(content: bytes, file_type: str) -> str:
    """file_type은 SourceDocument.file_type(확장자, 소문자)과 같은 값을 받는다."""
    return parse_source_detailed(content, file_type).text


def parse_source_detailed(content: bytes, file_type: str, page_texts: dict[int, str] | None = None) -> ParsedSource:
    """page_texts: {쪽(0-기준): 비전 전사 마크다운}(document_pages) — 그 쪽은 추출 글자 대신 이것을 쓴다. PDF만."""
    ft = file_type.lower()
    if ft == "pdf":
        return _parse_pdf(content, page_texts or {})
    if ft == "docx":
        return ParsedSource(_parse_docx(content))
    if ft in ("txt", "md", "markdown"):
        return ParsedSource(content.decode("utf-8", errors="replace"))
    raise ValueError(f"unsupported file_type: {file_type!r} (지원: {sorted(SUPPORTED_TYPES)})")


# 페이지 수가 이 이상일 때만 "반복 줄 = 머리글/바닥글"로 판정한다(짧은 문서에서 오탐 방지).
_MIN_PAGES_FOR_BOILERPLATE = 4
# 전체 페이지의 이 비율 이상에 나오는 줄은 본문이 아니라 머리글/바닥글이다.
_BOILERPLATE_RATIO = 0.5
# 페이지당 평균 글자 수가 이 미만이면 슬라이드로 본다 — 슬라이드는 페이지 첫 줄이 곧 제목이다.
_SLIDE_MAX_AVG_CHARS = 1200
# 슬라이드 PDF가 불릿으로 쓰는 사설 영역 글리프(Wingdings 계열) 등을 마크다운 불릿으로 바꾼다.
_BULLET = re.compile(r"^[\uf000-\uf8ff\u2022\u25aa\u25cf\u25e6\u2023\u2043\u2219]\s*")


def _norm_line(line: str) -> str:
    # 페이지 번호가 머리글에 붙어 나오는 경우("2Bryant and ...")까지 같은 줄로 보려고 숫자를 지운다.
    return re.sub(r"\d+", "", line).strip().lower()


def _page_lines_and_title(page) -> tuple[list[str], list[str]]:
    """(본문 줄들, 제목 조각들). 제목 = 이 페이지에서 가장 큰 글자로 쓰인 텍스트.

    pypdf는 도형 안의 글자를 제목보다 먼저 뽑는 경우가 많아 "첫 줄 = 제목"이 틀린다(실제 강의 슬라이드에서
    "0 1 2 … Exception Tables"가 제목이 됐다). 글자 크기가 본문보다 확실히 클 때(중앙값의 1.25배 이상)만
    제목으로 인정한다 — 제목 없는 페이지에 억지 제목을 붙이지 않는다.
    """
    frags: list[tuple[float, str]] = []

    def visit(text, cm, tm, _font, size):
        t = text.strip()
        if t and size:
            frags.append((size * abs(tm[3] or 1) * abs(cm[3] or 1), t))

    raw = page.extract_text(visitor_text=visit) or ""
    lines = [ln.rstrip() for ln in raw.splitlines() if ln.strip()]
    title: list[str] = []
    if frags:
        sizes = sorted(sz for sz, _ in frags)
        biggest, median = sizes[-1], sizes[len(sizes) // 2]
        if biggest >= 1.25 * median:
            title = [t for sz, t in frags if sz >= 0.95 * biggest]
    return lines, title


def _outline_headings(reader) -> dict[int, list[tuple[int, str]]]:
    """PDF 책갈피(목차) → {페이지 번호: [(수준, 제목)]}. 교재 PDF는 대부분 책갈피에 장·절 구조가 있다 —
    원문 목차를 계층의 L1/L2로 그대로 쓴다. 책갈피가 없거나 깨졌으면 빈 dict."""
    out: dict[int, list[tuple[int, str]]] = {}

    def walk(items, level: int) -> None:
        for it in items:
            if isinstance(it, list):
                walk(it, level + 1)
                continue
            try:
                page = reader.get_destination_page_number(it)
                title = str(it.title).strip()
            except Exception:  # noqa: BLE001, S112 — 깨진 책갈피 하나는 건너뛴다(책갈피는 제목 보조 신호일 뿐)
                continue
            if title and level <= 3:
                out.setdefault(page, []).append((level, title))

    try:
        walk(reader.outline, 1)
    except Exception:  # noqa: BLE001 — 책갈피 트리가 깨진 PDF는 책갈피 없이 처리한다
        return {}
    return out


def _parse_pdf(content: bytes, page_texts: dict[int, str] | None = None) -> ParsedSource:
    """PDF → 텍스트. 결정적 정리 3가지(LLM 전 단계라 비용 0):
    1) 머리글/바닥글 제거 — 거의 모든 페이지에 반복되는 줄(학교명·교재명·페이지 번호)은 원자문서와
       엔티티를 오염시킨다(실제 강의 슬라이드에서 "Sogang University"가 모든 청크에 들어갔다).
    2) 슬라이드 PDF면 각 페이지 제목(가장 큰 글자)을 `##` 헤딩으로 — split_markdown이 슬라이드 경계를 안다.
    3) 불릿 글리프 정규화.
    """
    reader = PdfReader(io.BytesIO(content))
    raw_pages = [_page_lines_and_title(pg) for pg in reader.pages]
    page_letters = [sum(ch.isalpha() for ln in lines for ch in ln) for lines, _ in raw_pages]
    diagnoses = tuple(diagnose(i, "\n".join(lines), _image_count(pg))
                      for i, ((lines, _), pg) in enumerate(zip(raw_pages, reader.pages, strict=True)))
    # 진단은 추출 글자 기준으로 남기고(왜 비전으로 갔는지), 본문은 전사로 바꾼다
    for i, md in (page_texts or {}).items():
        if 0 <= i < len(raw_pages):
            raw_pages[i] = _transcript_lines(md)
    outline = _outline_headings(reader)
    # 책갈피 제목을 페이지 앞에 붙여 둔다(빈 페이지를 걸러도 목차 위치가 유지되게 페이지 번호를 같이 들고 간다)
    pages = [(i, lines, title, outline.get(i, [])) for i, (lines, title) in enumerate(raw_pages) if lines]
    if not pages:
        return ParsedSource("", page_letters, page_diagnoses=diagnoses)

    if len(pages) >= _MIN_PAGES_FOR_BOILERPLATE:
        counts = Counter(norm for _, lines, _, _ in pages for norm in {_norm_line(ln) for ln in lines})
        threshold = _BOILERPLATE_RATIO * len(pages)
        boiler = {norm for norm, c in counts.items() if c >= threshold and norm}
        pages = [(i, [ln for ln in lines if _norm_line(ln) not in boiler], title, ol) for i, lines, title, ol in pages]
        pages = [p for p in pages if p[1]]
        if not pages:
            return ParsedSource("", page_letters, page_diagnoses=diagnoses)

    avg_chars = sum(len(" ".join(lines)) for _, lines, _, _ in pages) / len(pages)
    is_slides = len(pages) >= _MIN_PAGES_FOR_BOILERPLATE and avg_chars < _SLIDE_MAX_AVG_CHARS
    # 책갈피가 있으면 그 수준이 상위(#, ##…)를 차지하고 슬라이드 제목은 그 아래로 내려간다
    outline_depth = max((lv for _, _, _, ol in pages for lv, _ in ol), default=0)
    slide_level = "#" * min(6, max(2, outline_depth + 1))
    out: list[str] = []
    owner: list[int] = []  # out[k]가 나온 원본 쪽
    for i, lines, title, ol in pages:
        for level, heading in ol:
            out.append(f"{'#' * level} {heading}")
            owner.append(i)
        lines = [_BULLET.sub("- ", ln.strip()) for ln in lines]
        if is_slides and title:
            title_set = set(title)
            body = "\n".join(ln for ln in lines if ln not in title_set).strip()
            heading = " ".join(title)
            out.append(f"{slide_level} {heading}\n{body}" if body else f"{slide_level} {heading}")
        else:
            out.append("\n".join(lines))
        owner.append(i)
    spans: list[tuple[int, int, int]] = []
    pos = 0
    for k, piece in enumerate(out):
        start, end = pos, pos + len(piece)
        if spans and spans[-1][0] == owner[k]:
            spans[-1] = (owner[k], spans[-1][1], end)
        else:
            spans.append((owner[k], start, end))
        pos = end + 2  # "\n\n"
    return ParsedSource("\n\n".join(out), page_letters, tuple(spans), diagnoses)


def _transcript_lines(md: str) -> tuple[list[str], list[str]]:
    """비전 전사 → (줄들, 제목). 첫 마크다운 제목이 그 쪽 제목이다. 다른 쪽과 섞여 목차를 흔들지 않게
    '#' 표시는 지운다 — 추출 글자 쪽과 같은 모양(제목은 슬라이드 규칙이, 책갈피는 책갈피가 정한다)."""
    lines, title = [], []
    for ln in md.splitlines():
        if not ln.strip():
            continue
        m = re.match(r"^#{1,6}\s+(.*)$", ln.strip())
        if m:
            ln = m[1]
            if not title:
                title = [ln]
        lines.append(ln.rstrip())
    return lines, title


def _image_count(page) -> int:
    """쪽에 그려진 그림 수(이미지 바이트는 풀지 않는다). 깨진 리소스 사전이면 0."""
    try:
        return len(page.images)
    except Exception:  # noqa: BLE001 — 그림 수는 진단 보조 신호일 뿐이다
        return 0


def _parse_docx(content: bytes) -> str:
    doc = DocxDocument(io.BytesIO(content))
    parts: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = para.style.name if para.style else ""
        digits = "".join(ch for ch in style_name if ch.isdigit())
        if style_name.startswith("Heading") and digits:
            parts.append(f"{'#' * min(int(digits), 6)} {text}")
        else:
            parts.append(text)
    return "\n\n".join(parts)

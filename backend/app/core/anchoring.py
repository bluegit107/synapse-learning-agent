"""원문 쪽 앵커 — 청크가 원본 PDF의 몇 쪽에서 왔는지 결정적으로 찾는다. LLM 없음.

원자문서는 LLM이 다시 쓴 글이라 원문에서 그대로 찾을 수 없다. 대신 원자문서가 나온 **청크**는 파싱 텍스트의
부분 문자열이므로(헤딩 줄만 다르다), 청크 줄을 파싱 텍스트에서 앞에서부터 찾아 위치를 정하고 쪽 경계와 맞춘다.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence

from app.core.chunking import Chunk

ANCHOR_CHARS = 80
_PACKED_HEADING = re.compile(r"^#{1,6}\s")


def _body_lines(chunk_text: str) -> list[str]:
    # 묶인 청크의 "### 제목" 줄은 split_markdown이 만든 것이라 원문과 모양이 다를 수 있다 — 본문 줄로만 찾는다
    return [ln.strip() for ln in chunk_text.splitlines() if ln.strip() and not _PACKED_HEADING.match(ln.strip())]


def locate_chunks(text: str, chunks: Sequence[Chunk]) -> list[tuple[int, int] | None]:
    """청크마다 파싱 텍스트 안 (start, end). 청크는 문서 순서이므로 커서를 앞으로만 옮긴다. 못 찾으면 None."""
    out: list[tuple[int, int] | None] = []
    cursor = 0
    for c in chunks:
        lines = _body_lines(c.text)
        # 청크는 겹치지 않고 이어진다 — 앞 청크 끝부터 찾는다. 거기서 하나도 못 찾을 때만 처음부터 다시 본다
        span = _find_lines(text, lines, cursor) or _find_lines(text, lines, 0)
        out.append(span)
        if span:
            cursor = span[1]
    return out


def _find_lines(text: str, lines: list[str], pos: int) -> tuple[int, int] | None:
    start = end = -1
    for ln in lines:
        i = text.find(ln, pos)
        if i < 0:
            continue
        if start < 0:
            start = i
        end = i + len(ln)
        pos = end
    return (start, end) if start >= 0 else None


def pages_for(span: tuple[int, int], page_spans: Sequence[tuple[int, int, int]]) -> tuple[int, int] | None:
    """(start, end) → (첫 쪽, 끝 쪽), 0-기준 원본 쪽 번호. 쪽 정보가 없으면 None."""
    if not page_spans:
        return None
    starts = [s for _, s, _ in page_spans]

    def page_at(pos: int) -> int:
        k = max(0, bisect_right(starts, pos) - 1)
        return page_spans[k][0]

    return page_at(span[0]), page_at(max(span[0], span[1] - 1))


def anchor_snippet(chunk: Chunk) -> str | None:
    """뷰어가 텍스트 레이어에서 찾을 짧은 원문 조각 — 청크 본문 첫 줄 앞부분."""
    lines = _body_lines(chunk.text)
    if not lines:
        return None
    first = re.sub(r"^-\s+", "", lines[0])  # 불릿 정규화("- ")는 원본 PDF 텍스트 레이어에 없다
    return first[:ANCHOR_CHARS] or None


def heading_pages(text: str, page_spans: Sequence[tuple[int, int, int]]) -> dict[str, int]:
    """마크다운 헤딩 제목 → 처음 나온 쪽(0-기준). 목차(document_sections) 클릭 → 원문 쪽."""
    out: dict[str, int] = {}
    if not page_spans:
        return out
    for m in re.finditer(r"^#{1,6}\s+(.*)$", text, re.MULTILINE):
        title = m.group(1).strip()
        if title and title not in out:
            p = pages_for((m.start(), m.end()), page_spans)
            if p is not None:
                out[title] = p[0]
    return out


def chunk_anchors(
    text: str, chunks: Sequence[Chunk], page_spans: Sequence[tuple[int, int, int]],
) -> dict[int, tuple[int | None, int | None, str | None]]:
    """chunk.order → (page_start, page_end, anchor_text). 인제스천과 백필이 같이 쓴다."""
    out: dict[int, tuple[int | None, int | None, str | None]] = {}
    for c, span in zip(chunks, locate_chunks(text, chunks), strict=True):
        pages = pages_for(span, page_spans) if span else None
        out[c.order] = (pages[0] if pages else None, pages[1] if pages else None, anchor_snippet(c))
    return out


def refine_to_page(
    text: str,
    page_spans: Sequence[tuple[int, int, int]],
    page_range: tuple[int | None, int | None, str | None],
    atom_tokens: set[str],
    tokenize,
) -> tuple[int | None, int | None, str | None]:
    """청크 범위(여러 쪽) 안에서 원자문서와 단어가 가장 많이 겹치는 한 쪽으로 좁힌다 — 뷰어가 "바로 그 쪽"으로 간다.
    묶인 슬라이드 청크는 3~5쪽에 걸친다. 겹침이 없으면 범위를 그대로 둔다."""
    first, last, snippet = page_range
    if first is None or last is None or not atom_tokens:
        return page_range
    best, best_score, best_text = None, 0.0, ""
    for p, s, e in page_spans:
        if first <= p <= last:
            chunk = text[s:e]
            score = len(atom_tokens & set(tokenize(chunk))) / len(atom_tokens)
            if score > best_score:
                best, best_score, best_text = p, score, chunk
    if best is None:
        return page_range
    lines = _body_lines(best_text)
    page_snippet = re.sub(r"^-\s+", "", lines[0])[:ANCHOR_CHARS] if lines else snippet
    return best, best, page_snippet or snippet


def exact_span_anchor(
    text: str, page_spans: Sequence[tuple[int, int, int]], body: str, near: int = 0,
) -> tuple[int, int, str] | None:
    """원문 구간 원자문서(core/spans — 본문이 원문 그대로)의 정확한 쪽 범위. 본문 첫 줄·끝 줄을 파싱 텍스트에서 찾는다
    (near 이후부터 — 같은 문장이 앞에 또 있어도 문서 순서를 따른다). 못 찾으면 None(호출부가 단어 겹침 추정으로 간다)."""
    lines = _body_lines(body)
    if not lines or not page_spans:
        return None
    start = text.find(lines[0], near)
    if start < 0:
        return None
    end_at = text.find(lines[-1], start)
    end = (end_at + len(lines[-1])) if end_at >= 0 else start + len(lines[0])

    def page_at(pos: int) -> int | None:
        return next((p for p, s, e in page_spans if s <= pos < e), None)

    first, last = page_at(start), page_at(max(start, end - 1))
    if first is None:
        return None
    return first, last if last is not None else first, re.sub(r"^-\s+", "", lines[0])[:ANCHOR_CHARS]


# --- 인용 문장 → 원문 위치(2026-10-14, 계획) ------------------------------------------------------------
# 저장된 page_start·anchor_text는 "청크(또는 고른 쪽)의 첫 줄"이라 슬라이드 제목·머리글에 걸리고, 쪽도 원자문서 전체와
# 겹침이 큰 쪽으로 추정한 값이다. 답할 때는 **인용한 문장**을 알므로, 그 문장(+근거 원자문서)과 가장 겹치는 원문 줄을
# 저장 쪽 주변(± CLAIM_PAGE_SLACK)에서 다시 찾는다. 재처리 없이 원문 파일만 다시 읽는다. LLM 없음.
CLAIM_PAGE_SLACK = 2
CLAIM_ANCHOR_MIN = 40
LONG_LINE = 20
MIN_PAGE_SCORE = 0.15
_DECOR = re.compile(r"^(?:#{1,6}\s+|[-*•▪●◦‣⁃∙]\s*|[-]\s*)+")
_STOP = frozenset({
    "the", "a", "an", "of", "to", "in", "is", "are", "be", "and", "or", "for", "on", "by", "with", "as", "it", "that",
    "this", "which", "can", "from", "at", "its", "was", "were", "has", "have", "not", "but", "if", "then", "into",
})
_PARTICLE = re.compile(r"(?:으로|에서|에게|은|는|이|가|을|를|의|에|로|와|과|도|만)$")


def _claim_tokens(text: str, tokenize) -> set[str]:
    out = set()
    for w in tokenize(text):
        if w in _STOP or len(w) < 2:
            continue
        if "가" <= w[0] <= "힣":
            w = _PARTICLE.sub("", w) or w   # 한국어 조사 하나만 뗀다("프로세스는" → "프로세스")
        out.add(w)
    return out


def _clean_line(line: str) -> str:
    return _DECOR.sub("", line.strip()).strip()


def locate_claim(
    pages: Sequence[tuple[int, str]],
    claim: str,
    evidence: str,
    page_range: tuple[int | None, int | None],
    tokenize,
    *,
    slack: int = CLAIM_PAGE_SLACK,
) -> tuple[int, str] | None:
    """인용 문장의 원문 위치 → (쪽 0-기준, 원문 그대로의 앵커 40~80자). 못 찾으면 None(호출자가 저장값으로 되돌린다).

    pages = [(쪽 번호 0-기준, 그 쪽 파싱 텍스트)]. 점수는 문장 단어를 근거 단어의 두 배로 친다 — 원자문서는 여러 쪽을
    요약하므로 문장이 가리키는 곳이 더 정확하다. 한국어 답·영어 원문이어도 기술 용어(fork, PCB, 0x…)는 겹친다.
    저장된 쪽 범위 밖으로 갈수록 감점하고, 동점이면 저장 쪽에 가까운 쪽을 고른다.
    """
    first, last = page_range
    if first is None:
        return None
    last = first if last is None else last
    claim_t = _claim_tokens(claim, tokenize)
    atom_t = _claim_tokens(evidence, tokenize)
    total = 2 * len(claim_t) + len(atom_t)
    if not total:
        return None
    best: tuple[float, int, int, str] | None = None   # (점수, -거리, 쪽, 텍스트)
    for p, txt in pages:
        dist = max(first - p, p - last, 0)
        if dist > slack:
            continue
        pt = _claim_tokens(txt, tokenize)
        score = (2 * len(claim_t & pt) + len(atom_t & pt)) / total * (1 - 0.1 * dist)
        key = (score, -dist)
        if best is None or key > best[:2]:
            best = (score, -dist, p, txt)
    if best is None or best[0] < MIN_PAGE_SCORE:
        return None
    _score, _d, page, txt = best
    lines = [ln for ln in (_clean_line(x) for x in txt.splitlines()) if ln]
    if not lines:
        return None
    # 같은 점수면 한 줄로 충분히 긴 줄(이어 붙이지 않아도 되는 줄)을, 그다음 앞쪽 줄을 고른다 — 이어 붙인 앵커는 도표 글자처럼
    # 텍스트 레이어 순서가 다를 때 못 찾는다(당시 devtools/anchor_eval 실측 — git 기록: 놓친 앵커 대부분이 짧은 줄을 이어 붙인 것)
    scored = [(2 * len(claim_t & (lt := _claim_tokens(ln, tokenize))) + len(atom_t & lt), len(ln) >= LONG_LINE, -k)
              for k, ln in enumerate(lines)]
    top, _long, neg_k = max(scored)
    k = -neg_k if top > 0 else 0
    anchor = lines[k]
    j = k + 1
    while len(anchor) < CLAIM_ANCHOR_MIN and j < len(lines):   # 짧은 줄은 다음 줄을 이어 붙인다(뷰어는 공백을 빼고 찾는다)
        if lines[j] != lines[k]:   # 슬라이드 제목이 본문 첫 줄로 한 번 더 나오는 경우("X X")
            anchor = f"{anchor} {lines[j]}"
        j += 1
    return page, anchor[:ANCHOR_CHARS]

"""원문 구간 원자문서 — 청크를 제목·문단 경계에서 자른다. LLM 없음, 재작성 없음.

예전에는 청크마다 LLM이 원자문서를 "다시 써서" 만들었다(출력 토큰·호출 수·지연의 대부분, 원문과 미묘하게 달라짐).
여기서는 본문이 언제나 청크 원문의 연속 구간이다(body_md == chunk.text[start:end]) — 인용·원문 쪽 연결이 정확해진다.

- 경계: 마크다운 제목 줄(제목이 바뀌면 끊는다)과 빈 줄(문단).
- 크기: 짧은 문단은 같은 제목 아래에서 TARGET_CHARS가 될 때까지 이어 붙이고, MAX_CHARS를 넘는 문단은 문장 경계에서 나눈다.
- 용어 후보(tag_candidates): 굵은 글씨와 괄호 속 원어 — 개념 뽑기(④)가 들어오기 전까지 승격 게이트의 입력.
- 기능 태그: 단서어 규칙(정의·대조·절차…). 틀려도 카드 문제 방향만 바뀐다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.schemas import AtomicOut

TARGET_CHARS = 300    # cost.CHARS_PER_ATOM과 같은 크기 — 실측 원자문서 190~430자
MAX_CHARS = 1200      # decompose.MAX_ATOM_TOKENS(300) × CHARS_PER_TOKEN(≈2.2)의 두 배 남짓 — 넘으면 문장에서 나눈다

FUNCTION_CUES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("차이", "비교", "대조", " versus ", " vs. "), "contrast"),
    (("종류", "분류", "일종", " types of ", " kinds of "), "taxonomy"),
    (("단계", "절차", "순서", " step "), "procedure"),
    (("원리", "동작", "과정", " works by "), "mechanism"),
    (("란 ", "이란", "정의", " is a ", " is defined as "), "definition"),
)

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_PAREN_TERM = re.compile(r"[가-힣]{2,}\s*\(([A-Za-z][A-Za-z0-9 \-/]{1,40})\)")   # 프로세스(Process) — 한국어 문서의 원어 병기
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)\s+")


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    title: str


def _pieces(text: str) -> list[Span]:
    """(문단 시작, 끝, 그 문단의 제목). 제목 줄은 본문에 넣지 않는다. 인용문(>)만 있는 문단은 버린다."""
    out: list[Span] = []
    title = ""
    pos = 0
    start = end = None
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        m = _HEADING.match(line.rstrip("\n"))
        if m or not stripped:
            if start is not None:
                out.append(Span(start, end, title))
                start = end = None
            if m:
                title = m[1].strip()
        else:
            if start is None:
                start = pos + (len(line) - len(line.lstrip()))
            end = pos + len(line.rstrip())
        pos += len(line)
    if start is not None:
        out.append(Span(start, end, title))
    return [s for s in out if not all(ln.lstrip().startswith(">") for ln in text[s.start:s.end].splitlines() if ln.strip())]


def _split_long(text: str, s: Span) -> list[Span]:
    """MAX_CHARS를 넘는 문단을 문장 경계에서 TARGET_CHARS 이상씩 나눈다(경계가 없으면 그대로)."""
    if s.end - s.start <= MAX_CHARS:
        return [s]
    length = s.end - s.start
    size = max(TARGET_CHARS, length // -(-length // MAX_CHARS))   # 고르게: 필요한 조각 수로 나눈 길이
    cuts = [m.end() for m in _SENTENCE_END.finditer(text, s.start, s.end)]
    out, begin = [], s.start
    for c in cuts:
        if c - begin >= size:
            out.append(Span(begin, len(text[:c].rstrip()), s.title))
            begin = c
    out.append(Span(begin, s.end, s.title))
    return [x for x in out if x.end > x.start]


def _group(spans: list[Span]) -> list[Span]:
    """같은 제목 아래 짧은 문단을 TARGET_CHARS까지 잇는다(사이의 빈 줄까지 원문 그대로 포함)."""
    out: list[Span] = []
    for s in spans:
        if out and out[-1].title == s.title and out[-1].end - out[-1].start < TARGET_CHARS and s.end - out[-1].start <= MAX_CHARS:
            out[-1] = Span(out[-1].start, s.end, s.title)
        else:
            out.append(s)
    return out


def terms(body: str, limit: int = 5) -> list[str]:
    found = [t.strip() for t in _BOLD.findall(body)] + [t.strip() for t in _PAREN_TERM.findall(body)]
    return list(dict.fromkeys(t for t in found if t))[:limit]


def function_tag(body: str) -> str:
    padded = f" {body.lower()} "
    return next((tag for cues, tag in FUNCTION_CUES if any(c in padded for c in cues)), "fact")


def split_spans(chunk_text: str, heading_path: tuple[str, ...] = ()) -> list[tuple[AtomicOut, int, int]]:
    """청크 → [(원자문서, 청크 안 시작, 끝)]. 원자문서 body_md는 chunk_text[시작:끝] 그대로다."""
    fallback = heading_path[-1] if heading_path else "개요"
    spans = _group([x for s in _pieces(chunk_text) for x in _split_long(chunk_text, s)])
    out = []
    for s in spans:
        body = chunk_text[s.start:s.end]
        out.append((AtomicOut(title=s.title or fallback, body_md=body, tag_candidates=terms(body),
                              function_tag=function_tag(body)), s.start, s.end))
    return out

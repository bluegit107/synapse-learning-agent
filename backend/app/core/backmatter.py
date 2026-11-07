"""본문이 아닌 부분 걸러내기 — 참고문헌·감사의 글·색인 등(2026-10-07 도메인 검증· N1). LLM 없음.

유전공학 리뷰 논문에서 "References" 절이 원자문서·개념으로 처리돼 가장 큰 개념 묶음(133개)이 저자명·저널명이 됐다.
분야와 무관한 문제라 파싱 직후 두 겹으로 거른다:
  1) 제목으로: "References"·"참고문헌" 같은 제목의 절을 다음 같은 수준 이상의 제목까지 통째로 뺀다.
  2) 모양으로: 제목이 없어도 줄 대부분이 인용 형식(저자, 연도, 저널·DOI)인 블록은 뺀다.
원문 텍스트·쪽 경계는 그대로 두고(원문 뷰어·앵커), 분해·개념 추출에 넣을 텍스트만 줄인다 — 비용도 그만큼 준다.
"""
from __future__ import annotations

import re

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)
_BACK_TITLES = re.compile(
    r"^\s*(?:\d+[.)]?\s*)?(references?|bibliography|works cited|literature cited|citations?|sources|further reading|"
    r"acknowledge?ments?|funding|author contributions?|competing interests?|conflicts? of interest|data availability|"
    r"additional information|ethics declarations?|index|참고\s*문헌|참고\s*자료|인용\s*문헌|사사|감사의\s*글|색인|찾아보기)\s*:?\s*$",
    re.IGNORECASE,
)
# 인용 한 줄의 흔적: 연도, et al., 저널 권호·쪽, DOI, PMID, "Retrieved from", 저자 이니셜 목록
_CITE_SIGNS = [
    re.compile(r"\b(?:19|20)\d{2}[a-z]?\b"),
    re.compile(r"\bet al\.?", re.IGNORECASE),
    re.compile(r"\bdoi\b|10\.\d{4,}/", re.IGNORECASE),
    re.compile(r"\b\d+\s*\(\d+\)\s*[:,]\s*\d+|\b\d+\s*:\s*\d+\s*[-–]\s*\d+"),
    re.compile(r"\bpmid\b|\bisbn\b|retrieved from|https?://", re.IGNORECASE),
    re.compile(r"(?:\b[A-Z][a-z]+,?\s(?:[A-Z]\.\s?){1,3},?\s*){2,}"),
]
REFERENCE_LINE_SIGNS = 2      # 한 줄에 흔적이 이만큼 있으면 인용 줄
REFERENCE_BLOCK_SHARE = 0.6   # 블록 줄의 이 비율 이상이 인용 줄이면 참고문헌 블록
MIN_LINES_FOR_BLOCK = 4


def is_back_title(title: str) -> bool:
    return bool(_BACK_TITLES.match(title))


def is_reference_line(line: str) -> bool:
    return sum(1 for p in _CITE_SIGNS if p.search(line)) >= REFERENCE_LINE_SIGNS


def is_reference_block(text: str) -> bool:
    lines = [ln for ln in text.splitlines() if len(ln.strip()) > 20]
    if len(lines) < MIN_LINES_FOR_BLOCK:
        return False
    return sum(is_reference_line(ln) for ln in lines) / len(lines) >= REFERENCE_BLOCK_SHARE


def strip_back_matter(text: str) -> tuple[str, list[str]]:
    """(걸러낸 텍스트, 뺀 절 제목들). 제목으로 절을 빼고, 남은 문단 중 인용 블록도 뺀다."""
    removed: list[str] = []
    matches = list(_HEADING.finditer(text))
    # 절 = (제목 수준 또는 None, 그 절의 텍스트 — 제목 줄 포함). 첫 제목 앞 머리말은 수준 None
    segments: list[tuple[int | None, str, str]] = []
    if not matches or matches[0].start() > 0:
        segments.append((None, "", text[: matches[0].start()] if matches else text))
    for k, m in enumerate(matches):
        end = matches[k + 1].start() if k + 1 < len(matches) else len(text)
        segments.append((len(m.group(1)), m.group(2).strip(), text[m.start():end]))
    kept: list[str] = []
    skip_level: int | None = None
    for level, title, body in segments:
        if skip_level is not None and level is not None and level <= skip_level:
            skip_level = None              # 같은 수준 이상의 다음 제목에서 끝난다
        if skip_level is None and level is not None and is_back_title(title):
            skip_level = level
            removed.append(title)
        if skip_level is None:
            kept.append(body)
    # 제목 없는 인용 블록(2단 논문 끝의 참고문헌 목록 등) — 빈 줄로 나뉜 문단 단위로 본다
    cleaned: list[str] = []
    for part in re.split(r"(\n\s*\n)", "".join(kept)):
        if part.strip() and not part.lstrip().startswith("#") and is_reference_block(part):
            removed.append("(인용 블록)")
            continue
        cleaned.append(part)
    return "".join(cleaned), removed

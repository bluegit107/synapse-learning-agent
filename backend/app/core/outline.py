"""저자 구조 복원(S0, 2026-10-08) — 책갈피가 없어도 본문 안 목차를 제목으로 쓰고, 잡음 제목은 내린다. LLM 없음.

실측:
- MIT 강의노트는 PDF 책갈피가 없지만 각 강의 첫머리에 "Contents / 1 Stationary States 1 / 2 Solving for …" 목차가 있다.
  이것을 못 써서 학습 지도 묶음이 저자 구조와 무관한 그래프 군집("coefficient", "right-hand side")이 됐다.
- 스캔본(FSI)은 슬라이드 제목 규칙(가장 큰 글자)이 OCR 잡음(", , , . .")을 제목으로 만들었다 — 지도 묶음 이름이 쓰레기가 된 원인.
원문 텍스트·쪽 경계는 그대로 두고(원문 뷰어·앵커), 분해·구조에 넣을 텍스트만 고친다(core/backmatter와 같은 위치).
"""
from __future__ import annotations

import re

_CONTENTS = re.compile(r"(?im)^\s*(?:table of contents|contents|목차|차례)\s*$")
# "1 Stationary States 1", "2.3 Sketching wavefunction behavior 8" — 번호 · 제목 · (쪽)
_ENTRY = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+(.{3,90}?)\s*\.*\s*(\d{1,4})?\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)
MIN_HEADING_LETTERS = 2          # 한국어 두 글자 제목("좀비", "인덱스")은 진짜 제목이다
MIN_HEADING_LETTER_SHARE = 0.5


def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", s.lower())


def parse_contents(text: str) -> list[tuple[str, str, int]]:
    """본문 목차 블록 → [(번호, 제목, 블록 끝 위치)]. 블록은 "Contents" 줄 다음의 연속된 항목 줄(최소 2개)."""
    out: list[tuple[str, str, int]] = []
    for m in _CONTENTS.finditer(text):
        pos = m.end() + 1
        entries: list[tuple[str, str, int]] = []
        for line in text[pos:].splitlines(keepends=True):
            e = _ENTRY.match(line.rstrip("\n"))
            if not e or not any(ch.isalpha() for ch in e.group(2)):
                break
            if entries and entries[-1][2] and not e.group(3) and _norm(e.group(2)) == _norm(entries[0][1]):
                break                     # 쪽 번호 없이 첫 항목이 다시 나오면 본문이 시작된 것
            pos += len(line)
            entries.append((e.group(1), e.group(2).strip(), pos))
        if len(entries) >= 2:
            out.extend(entries)
    return out


def inline_contents(text: str) -> tuple[str, int]:
    """목차 항목과 같은 본문 줄("1 Stationary States")을 마크다운 제목으로 바꾼다. 반환 (텍스트, 바꾼 수).
    번호 깊이로 수준을 정한다(1 → ##, 1.2 → ###). 목차 블록 자체의 줄은 건드리지 않는다(블록 뒤에서만 찾는다)."""
    entries = parse_contents(text)
    if not entries:
        return text, 0
    lines = text.split("\n")
    starts, acc = [], 0
    for ln in lines:
        starts.append(acc)
        acc += len(ln) + 1
    changed = 0
    for num, title, block_end in entries:
        want = _norm(f"{num}{title}")
        level = "#" * min(6, 1 + num.count(".") + 1)
        for k, ln in enumerate(lines):
            if starts[k] < block_end or ln.startswith("#"):
                continue
            if _norm(ln) == want or (_norm(ln).startswith(want) and len(_norm(ln)) <= len(want) + 2):
                lines[k] = f"{level} {title}"
                changed += 1
                break
    return "\n".join(lines), changed


def clean_headings(text: str) -> tuple[str, int]:
    """글자가 거의 없는 제목(OCR 잡음 ", , , . .")은 제목 표시를 지운다 — 구조·지도 묶음 이름으로 쓰이지 않게."""
    removed = 0

    def fix(m: re.Match) -> str:
        nonlocal removed
        title = m.group(2)
        letters = sum(ch.isalpha() for ch in title)
        visible = sum(not ch.isspace() for ch in title) or 1
        toks = title.split()
        short_share = sum(1 for t in toks if len(t.strip(".,;:")) <= 1) / max(1, len(toks))
        if letters < MIN_HEADING_LETTERS or letters / visible < MIN_HEADING_LETTER_SHARE or (len(toks) >= 3 and short_share > 0.5):
            removed += 1
            return title
        return m.group(0)

    return _HEADING.sub(fix, text), removed


def restore_structure(text: str) -> tuple[str, dict[str, int]]:
    """S0 전체: 잡음 제목 내리기 → 본문 목차를 제목으로."""
    text, dropped = clean_headings(text)
    text, inlined = inline_contents(text)
    return text, {"headings_dropped": dropped, "contents_inlined": inlined}

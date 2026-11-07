"""구조 기반 분할 — LLM 이전 단계의 결정적 전처리.

의 분류 매트릭스대로, "섹션 분리와 길이 검사"는 코드가 하고
"독립 명제로 재작성"만 LLM이 한다. 여기서 최대한 잘라두면 LLM에 보내는 토큰이 줄고,
결과의 재현성도 올라간다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 한국어/영어 혼용을 가정한 보수적 근사. 정확한 토큰 수는 임베딩 단계에서 다시 잰다.
CHARS_PER_TOKEN = 2.2
MAX_CHUNK_TOKENS = 700      # LLM 분해 입력 상한
MIN_CHUNK_CHARS = 40        # 이보다 짧은 조각은 앞 조각에 붙인다

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)


@dataclass(frozen=True)
class Chunk:
    text: str
    heading_path: tuple[str, ...]  # 상위 제목 경로. 원자 문서의 맥락 복원에 쓴다.
    order: int
    # 이 청크가 담은 섹션들의 제목 경로(문서 순서). 형제 섹션을 묶은 청크는 여러 개다 —
    # 원자문서를 섹션(목차 노드)에 배정할 때 후보로 쓴다(core/structure.assign_section).
    sections: tuple[tuple[str, ...], ...] = field(default=())

    @property
    def approx_tokens(self) -> int:
        return int(len(self.text) / CHARS_PER_TOKEN)


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN)


def split_markdown(text: str) -> list[Chunk]:
    """제목 계층을 따라 나누고, 너무 긴 섹션은 문단 경계에서 더 쪼갠 뒤,
    짧은 형제 섹션은 토큰 예산 안에서 하나로 묶는다(_pack_siblings)."""
    return _pack_siblings(_split_sections(text))


def _pack_siblings(chunks: list[Chunk]) -> list[Chunk]:
    """같은 부모 아래 연속된 짧은 섹션을 MAX_CHUNK_TOKENS까지 묶는다.

    슬라이드 PDF는 페이지(=섹션)마다 본문이 몇 줄뿐이라, 섹션마다 LLM 분해를 한 번씩 부르면 호출 수가
    슬라이드 수만큼 늘어난다(강의 11개 ≈ 500회). 묶어서 보내면 호출이 몇 분의 1로 줄고, 각 섹션 제목은
    청크 안에 `###` 줄로 남아 LLM이 개념 경계를 그대로 볼 수 있다. 서로 다른 부모의 섹션은 섞지 않는다.
    """
    out: list[Chunk] = []
    packed: list[bool] = []  # out[i]가 여러 섹션을 묶은 청크인가(그러면 heading_path는 부모 경로)
    for c in chunks:
        if out and c.heading_path and _can_pack(out[-1], packed[-1], c):
            prev = out[-1]
            prev_text = prev.text if packed[-1] else f"### {prev.heading_path[-1]}\n{prev.text}"
            out[-1] = Chunk(
                f"{prev_text}\n\n### {c.heading_path[-1]}\n{c.text}", c.heading_path[:-1], prev.order,
                prev.sections + c.sections,
            )
            packed[-1] = True
            continue
        out.append(Chunk(c.text, c.heading_path, len(out), c.sections))
        packed.append(False)
    return out


def _can_pack(prev: Chunk, prev_packed: bool, c: Chunk) -> bool:
    parent = c.heading_path[:-1]
    if prev_packed:
        same_parent = prev.heading_path == parent
    else:
        same_parent = bool(prev.heading_path) and prev.heading_path[:-1] == parent
    return same_parent and estimate_tokens(prev.text) + estimate_tokens(c.text) <= MAX_CHUNK_TOKENS


def _split_sections(text: str) -> list[Chunk]:
    sections = _split_by_heading(text)
    chunks: list[Chunk] = []
    order = 0
    for path, body in sections:
        body = body.strip()
        if not body:
            continue
        for piece in _split_long(body):
            if (
                chunks
                and len(piece) < MIN_CHUNK_CHARS
                and chunks[-1].heading_path == path
            ):
                merged = Chunk(chunks[-1].text + "\n\n" + piece, path, chunks[-1].order, (path,))
                chunks[-1] = merged
                continue
            chunks.append(Chunk(piece, path, order, (path,)))
            order += 1
    return chunks


def _split_by_heading(text: str) -> list[tuple[tuple[str, ...], str]]:
    matches = list(_HEADING.finditer(text))
    if not matches:
        return [((), text)]

    out: list[tuple[tuple[str, ...], str]] = []
    preamble = text[: matches[0].start()].strip()
    if preamble:
        out.append(((), preamble))

    stack: list[tuple[int, str]] = []
    for i, m in enumerate(matches):
        level, title = len(m.group(1)), m.group(2).strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        out.append((tuple(t for _, t in stack), text[start:end]))
    return out


def _split_long(body: str) -> list[str]:
    """문단 경계에서만 자른다. 문장 중간을 끊으면 이후 원자 분해가 망가진다."""
    if estimate_tokens(body) <= MAX_CHUNK_TOKENS:
        return [body]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    pieces, current = [], ""
    for p in paragraphs:
        candidate = f"{current}\n\n{p}" if current else p
        if current and estimate_tokens(candidate) > MAX_CHUNK_TOKENS:
            pieces.append(current)
            current = p
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces

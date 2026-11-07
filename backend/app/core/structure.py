"""문서 구조 스켈레톤 — 원문의 제목·목차를 그대로 계층으로 쓴다(1단계, LLM 없음).

이전에는 상위 계층(노드군·대분류)을 추출이 끝난 뒤 임베딩 kNN/Leiden으로 새로 만들었다. 그 결과 노드군 라벨이
"val", "statement"처럼 대표성이 없었고, 포함관계 방향이 뒤집힌 추출 결과가 대분류를 오염시켰다.
원문 제목은 저자가 이미 정한 뼈대다 — 비용 0, 환각 0이고, 업로드 직후(청킹 완료 시점) 바로 보여줄 수 있다.

계층: L0 = 원본 문서, L1 = 문서 안 최상위 제목, L2+ = 하위 제목. 슬라이드 PDF는 페이지 제목이 곧 L1이다.
원자문서는 LLM 분해 결과라 어느 섹션에서 나왔는지 직접 알 수 없다 — 청크가 담은 섹션 중 본문이 가장 많이 겹치는
섹션으로 결정적으로 배정한다(assign_section).

순수 함수만 둔다(DB·HTTP 없음).
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.chunking import _split_by_heading
from app.core.normalize import tokens

# 스캔본 판정(사전 경고용). 글자가 이보다 적은 페이지를 "텍스트 없는 페이지"로 본다.
MIN_PAGE_LETTERS = 40
# 텍스트 없는 페이지 비율이 이 이상이거나 페이지당 평균 글자가 SCAN_AVG_LETTERS 미만이면 스캔본으로 보인다고 경고한다.
SCAN_EMPTY_PAGE_RATIO = 0.5
SCAN_AVG_LETTERS = 120


@dataclass(frozen=True)
class Section:
    order: int
    path: tuple[str, ...]           # 제목 경로(L1부터). 빈 튜플 = 첫 제목 이전의 머리말

    @property
    def level(self) -> int:
        return len(self.path)

    @property
    def title(self) -> str:
        return self.path[-1] if self.path else ""


def build_sections(text: str) -> list[Section]:
    """제목 경로 목록(문서 순서, 중복 경로는 첫 등장만). 본문이 빈 제목도 목차의 일부라 남긴다."""
    seen: set[tuple[str, ...]] = set()
    out: list[Section] = []
    for path, _body in _split_by_heading(text):
        # 상위 경로도 목차 노드로 등록한다(### 만 있고 ## 가 본문 없이 지나간 경우)
        for depth in range(1, len(path) + 1):
            p = path[:depth]
            if p not in seen:
                seen.add(p)
                out.append(Section(len(out), p))
    return out


def skeleton(sections: list[Section], max_level: int = 2) -> list[dict]:
    """UI용 목차 트리(업로드 직후 표시). 너무 깊은 제목은 접는다."""
    root: list[dict] = []
    stack: list[tuple[int, list[dict]]] = [(0, root)]
    for s in sections:
        if not s.path or s.level > max_level:
            continue
        node = {"title": s.title, "level": s.level, "order": s.order, "children": []}
        while stack and stack[-1][0] >= s.level:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((s.level, node["children"]))
    return root


def assign_section(title: str, body: str, candidates: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
    """원자문서 → 섹션 경로. 후보(청크가 담은 섹션들) 중 제목 단어가 원자문서와 가장 많이 겹치는 것, 동률이면 앞의 것."""
    if not candidates:
        return ()
    if len(candidates) == 1:
        return candidates[0]
    atom = set(tokens(f"{title}\n{body}"))

    def overlap(path: tuple[str, ...]) -> float:
        words = set(tokens(path[-1])) if path else set()
        return len(words & atom) / len(words) if words else 0.0

    best = max(range(len(candidates)), key=lambda i: (overlap(candidates[i]), -i))
    return candidates[best]


@dataclass(frozen=True)
class DensityReport:
    pages: int
    avg_letters: float
    empty_page_ratio: float

    @property
    def looks_scanned(self) -> bool:
        return self.pages > 0 and (self.empty_page_ratio >= SCAN_EMPTY_PAGE_RATIO or self.avg_letters < SCAN_AVG_LETTERS)


def text_density(page_letters: list[int]) -> DensityReport:
    """페이지별 글자 수 → 밀도 보고. PDF가 아니면(페이지 개념 없음) 호출하지 않는다."""
    n = len(page_letters)
    if n == 0:
        return DensityReport(0, 0.0, 1.0)
    empty = sum(1 for c in page_letters if c < MIN_PAGE_LETTERS)
    return DensityReport(n, sum(page_letters) / n, empty / n)

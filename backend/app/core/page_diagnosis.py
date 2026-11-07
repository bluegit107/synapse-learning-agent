"""쪽 진단 — 쪽마다 글자·그림·수식·깨짐을 재고, 비전으로 다시 읽을 쪽만 고른다.

LLM 없음, 결정적. 비전 전사는 비싸므로 문서 전체가 아니라 여기서 표시한 쪽만 보낸다(호출 수 = 표시된 쪽 수).
지금의 '스캔본 의심'(core/structure.text_density)은 문서 전체 평균이라 수식·그림 많은 쪽 몇 장을 놓친다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 이 미만이면 글자가 거의 없는 쪽(structure.MIN_PAGE_LETTERS와 같은 값)
MIN_PAGE_LETTERS = 40
# 그림이 있고 글자가 이 미만이면 그림이 본문인 쪽(도표·다이어그램 슬라이드)
FIGURE_PAGE_LETTERS = 200
# 공백 뺀 글자 중 수식 기호 비율이 이 이상이면 수식이 많은 쪽 — pypdf가 첨자·분수·근호를 일렬로 펴서 뜻이 깨진다
MATH_RATIO = 0.03
# 공백 뺀 글자 중 깨진 글자(대체 문자·제어 문자·글리프 번호·사설 영역) 비율이 이 이상이면 글꼴 매핑이 깨진 쪽
GARBLED_RATIO = 0.05

# 수학 연산자·그리스 문자(화살표는 슬라이드 흐름 표시로 흔해 뺀다)·수학 영숫자(𝑥 같은 이탤릭 글리프)
_MATH = re.compile(r"[\u0391-\u03a9\u03b1-\u03c9\u2200-\u22ff\u2a00-\u2aff\u00b1\u00d7\u00f7\U0001d400-\U0001d7ff]")
_CID = re.compile(r"\(cid:\d+\)")
# 줄 머리의 사설 영역 글리프는 불릿(Wingdings)이라 깨짐으로 세지 않는다(parsing._BULLET과 같은 판단)
_BULLET_HEAD = re.compile(r"^[\uf000-\uf8ff]\s*", re.MULTILINE)
_BROKEN = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f\uf000-\uf8ff]")


@dataclass(frozen=True)
class PageDiagnosis:
    page: int            # 0-기준
    letters: int         # 문자(isalpha) 수
    images: int          # 쪽에 그려진 그림 수
    math_ratio: float
    garbled_ratio: float

    @property
    def reason(self) -> str | None:
        """비전으로 읽어야 하는 까닭(없으면 None). 앞의 것이 우선 — 화면·로그에 하나만 보인다."""
        if self.garbled_ratio >= GARBLED_RATIO:   # 깨진 쪽은 남은 글자 수가 적어도 깨짐이 까닭이다
            return "garbled"
        if self.letters < MIN_PAGE_LETTERS:
            if not self.images:
                return None                          # 그림도 글자도 없으면 빈 쪽 — 읽을 것이 없다
            return "figure" if self.letters else "scanned"
        if self.math_ratio >= MATH_RATIO:
            return "math"
        if self.images and self.letters < FIGURE_PAGE_LETTERS:
            return "figure"
        return None

    @property
    def needs_vision(self) -> bool:
        return self.reason is not None


def diagnose(page: int, text: str, images: int = 0) -> PageDiagnosis:
    body = re.sub(r"\s+", "", _BULLET_HEAD.sub("", text))
    n = len(body) or 1
    broken = len(_BROKEN.findall(body)) + sum(len(m) for m in _CID.findall(body))
    return PageDiagnosis(
        page=page,
        letters=sum(ch.isalpha() for ch in _CID.sub("", text)),
        images=images,
        math_ratio=round(len(_MATH.findall(body)) / n, 4),
        garbled_ratio=round(broken / n, 4),
    )


def summarize(pages: list[PageDiagnosis]) -> dict:
    """SourceDocument.progress["pages"]에 넣는 요약 — 비전 대상 쪽 번호와 까닭별 수."""
    vision = [p for p in pages if p.needs_vision]
    reasons: dict[str, int] = {}
    for p in vision:
        reasons[p.reason] = reasons.get(p.reason, 0) + 1   # type: ignore[index]
    return {"total": len(pages), "vision": [p.page for p in vision], "reasons": reasons}

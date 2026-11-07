"""OCR 포트 — 텍스트 층이 없거나 깨진 쪽·이미지 업로드에서 글자를 읽는다(2단계 ①).

결과는 쪽 단위 텍스트와(있으면) 단어 위치(bbox, 0~1 정규화). 위치는 원문 뷰어가 OCR 쪽에서 하이라이트할 때 쓴다 —
PDF.js 텍스트 층에는 OCR 글자가 없기 때문이다.

구현:
  - `NoOCR`   — 끔(기본). 빈 결과 — 호출자는 "글자를 읽지 못한 쪽"으로 다룬다.
  - `MockOCR` — 네트워크 없이 고정 텍스트. 배선·화면 확인용.
  - 실제 구현은 2단계에서: 비전 LLM 전사(LLM 포트의 vision 역할, 구조화 출력) 또는 로컬 OCR 엔진.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.core.llm import ImageInput


@dataclass(frozen=True)
class OCRWord:
    text: str
    bbox: tuple[float, float, float, float]   # (x0, y0, x1, y1), 쪽 크기 대비 0~1


@dataclass
class OCRPage:
    text: str
    words: list[OCRWord] = field(default_factory=list)
    engine: str = ""


class OCRProvider(Protocol):
    name: str

    def read(self, image: ImageInput) -> OCRPage: ...


@dataclass
class NoOCR:
    name: str = "none"

    def read(self, image: ImageInput) -> OCRPage:
        return OCRPage(text="", engine=self.name)


@dataclass
class MockOCR:
    name: str = "mock/ocr"
    text: str = "모의 OCR 결과입니다. 이 쪽의 글자를 읽었다고 가정한 고정 문장입니다."

    def read(self, image: ImageInput) -> OCRPage:
        words = [OCRWord(w, (0.1, 0.1, 0.2, 0.15)) for w in self.text.split()]
        return OCRPage(text=self.text, words=words, engine=self.name)


def build_ocr_provider(kind: str, **kwargs) -> OCRProvider:
    if kind == "none":
        return NoOCR()
    if kind == "mock":
        return MockOCR(**kwargs)
    raise ValueError(f"unknown ocr provider: {kind}")

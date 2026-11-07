"""PDF 쪽 → PNG(비전 전사 입력). LLM 없음.

pypdfium2(PDFium, Apache-2.0/BSD)로 그린다 — 파이썬 휠에 바이너리가 들어 있어 시스템 패키지가 필요 없다.
긴 변을 LONG_SIDE 픽셀로 맞춘다: 작으면 첨자·기호가 뭉개지고, 크면 이미지 토큰(=비용)만 늘어난다.
"""
from __future__ import annotations

import io
from collections.abc import Iterable

import pypdfium2 as pdfium

LONG_SIDE = 1600


def render_pages(content: bytes, pages: Iterable[int], *, long_side: int = LONG_SIDE) -> dict[int, bytes]:
    """{쪽(0-기준): PNG 바이트}. 범위 밖 쪽은 건너뛴다."""
    pdf = pdfium.PdfDocument(content)
    out: dict[int, bytes] = {}
    try:
        for i in pages:
            if not 0 <= i < len(pdf):
                continue
            page = pdf[i]
            w, h = page.get_size()
            image = page.render(scale=long_side / max(w, h, 1)).to_pil()
            buf = io.BytesIO()
            image.save(buf, format="PNG", optimize=True)
            out[i] = buf.getvalue()
            page.close()
    finally:
        pdf.close()
    return out

"""답의 근거 → 원문 위치 다시 찾기(계획, 2026-10-14). 계산은 core/anchoring.locate_claim, 여기서는 파일·DB 읽기만. LLM 없음.

저장된 page_start·anchor_text는 청크(또는 추정한 쪽)의 첫 줄이라 "p.N"을 누르면 슬라이드 제목이나 옆 쪽으로 갔다.
답할 때는 그 근거를 인용한 문장을 알므로, 원문 파일의 쪽 텍스트에서 문장이 가리키는 줄을 찾아 page·anchor_text를 바꾼다.
못 찾거나 파일이 없으면 저장값을 그대로 둔다(근거 목록 자체는 바뀌지 않는다 — 검증 결과에 손대지 않는다).
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.anchoring import locate_claim
from app.core.normalize import tokens
from app.core.parsing import parse_source_detailed
from app.models import AtomicDocument, SourceDocument
from app.schemas import QASourceOut

log = logging.getLogger(__name__)


@lru_cache(maxsize=16)
def _pages_cached(path: str, mtime_ns: int, size: int) -> tuple[tuple[int, str], ...]:
    # 122쪽 슬라이드 파싱이 수 초 걸린다 — 문서마다 한 번만(파일이 바뀌면 키가 바뀐다)
    parsed = parse_source_detailed(Path(path).read_bytes(), "pdf")
    return tuple((p, parsed.text[s:e]) for p, s, e in parsed.page_spans)


def page_texts(path: Path) -> tuple[tuple[int, str], ...]:
    st = path.stat()
    return _pages_cached(str(path), st.st_mtime_ns, st.st_size)


def refine_sources(
    db: Session,
    user_id: UUID,
    sources: list[QASourceOut],
    claims_by_source: dict[UUID, Sequence[str]],
    bodies: dict[UUID, str],
) -> list[QASourceOut]:
    """sources의 page·anchor_text를 인용 문장 기준으로 고친다. page_end는 뷰어가 더 찾을 범위(1-기준)."""
    if not sources:
        return sources
    rows = {
        r.id: r for r in db.execute(
            select(AtomicDocument.id, AtomicDocument.page_start, AtomicDocument.page_end,
                   SourceDocument.storage_path, SourceDocument.file_type)
            .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
            .where(AtomicDocument.id.in_([s.id for s in sources]), AtomicDocument.user_id == user_id)
        ).all()
    }
    for s in sources:
        r = rows.get(s.id)
        if r is None or r.page_start is None:
            continue
        s.page_end = (r.page_end if r.page_end is not None else r.page_start) + 1
        if r.file_type != "pdf" or not r.storage_path:
            continue
        try:
            pages = page_texts(Path(r.storage_path))
        except (OSError, ValueError) as exc:   # 파일이 없거나 깨졌다 — 저장값으로 간다
            log.info("source_anchor: 원문을 읽지 못함 %s: %s", s.source_id, exc)
            continue
        except Exception:   # pypdf 내부 예외가 답 전체를 깨면 안 된다
            log.exception("source_anchor: 원문 파싱 실패 %s", s.source_id)
            continue
        claim = " ".join(claims_by_source.get(s.id, ()))
        hit = locate_claim(pages, claim, bodies.get(s.id, s.title), (r.page_start, r.page_end), tokens)
        if hit is not None:
            s.page, s.anchor_text = hit[0] + 1, hit[1]
            s.page_end = max(s.page_end, s.page)
    return sources

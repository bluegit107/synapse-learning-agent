"""관계 단계만 다시 — 노트북의 처리된 자료마다 판단 모델 1회(개념·정의는 그대로). ⚠ --yes를 주면 과금.

    cd backend && DATABASE_URL=... uv run python devtools/relink.py <노트북 id 또는 이름>          # 예상 비용만
    cd backend && DATABASE_URL=... uv run python devtools/relink.py <노트북> --yes                   # 실제로 다시 + 전후 지표

관계 프롬프트·검증 규칙을 고친 뒤 전체 재처리(개념 지도 맵-리듀스) 없이 효과를 잰다. 사람이 고친 골격은 건너뛴다.
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from quality_report import _collection, _print, report
from sqlalchemy import select

from app.agents import skeleton as skeleton_agent
from app.agents._shared import default_llm_provider
from app.config import get_settings
from app.core.cost import call_cost
from app.core.doc_profile import brief
from app.core.skeleton import AtomItem, VerifiedConcept, VerifiedSkeleton, build_relation_prompt
from app.db import SessionLocal
from app.models import AtomicDocument, DocumentSkeleton, SourceDocument

OUT_PER_CONCEPT = 70     # 관계 출력 토큰 어림(개념당 선수 0~2개 + reason 한 문장)


def _estimate(db, src: SourceDocument, sk: DocumentSkeleton, model: str) -> float:
    atoms = list(db.scalars(select(AtomicDocument).where(AtomicDocument.source_id == src.id).order_by(AtomicDocument.order_in_source)))
    items = [AtomItem(i, a.title, a.body_md, None, a.function_tag) for i, a in enumerate(atoms)]
    pos = {str(a.id): i for i, a in enumerate(atoms)}
    cs = [VerifiedConcept(ti, c["name"], c.get("aliases", []), "concept", "core", c.get("definition", ""),
                          [pos[a] for a in c["evidence_atomic_ids"] if a in pos])
          for ti, t in enumerate(sk.topics) for c in t["concepts"] if not c.get("removed")]
    vs = VerifiedSkeleton("", [], [t["title"] for t in sk.topics], [None] * len(sk.topics), cs, [])
    prompt = skeleton_agent.RELATION_SYSTEM_PROMPT + build_relation_prompt(vs, items, lang=src.lang, brief=brief(src.doc_profile))
    return call_cost((len(prompt) / 3.2, OUT_PER_CONCEPT * len(cs)), model, get_settings().llm_prices())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("notebook")
    ap.add_argument("--yes", action="store_true", help="실제로 판단 모델을 부른다(과금)")
    a = ap.parse_args()
    llm = default_llm_provider("judge")
    model = getattr(llm, "model", "?")
    with SessionLocal() as db:
        col = _collection(db, a.notebook)
        docs = db.scalars(select(SourceDocument).where(SourceDocument.collection_id == col.id, SourceDocument.status == "ready")).all()
        targets = [(d, sk) for d in docs if (sk := db.get(DocumentSkeleton, d.id)) is not None and sk.reviewed_at is None]
        total = 0.0
        for d, sk in targets:
            c = _estimate(db, d, sk, model)
            total += c
            print(f"- {d.filename}: 예상 ${c:.3f}")
        print(f"합계 예상 ${total:.3f} · 모델 {model} · 호출 {len(targets)}번")
        if not a.yes:
            return
        before = report(db, col)
        rel_llm = dataclasses.replace(llm, reasoning_effort="") if dataclasses.is_dataclass(llm) and getattr(llm, "reasoning_effort", "") \
            and not getattr(llm, "is_openrouter", True) else llm
        for d, _sk in targets:
            skeleton_agent.relink(db, d.id, rel_llm=rel_llm)
            db.commit()
            print(f"  다시 함: {d.filename}")
        print("\n=== 전 ===")
        _print(before)
        print("\n=== 후 ===")
        _print(report(db, col))


if __name__ == "__main__":
    main()

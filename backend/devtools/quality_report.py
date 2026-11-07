"""문서 처리 품질 지표 — 노트북(자료 묶음) 하나의 처리 결과를 DB에서 읽어 숫자로 보인다. LLM 호출 없음(과금 0).

    cd backend && DATABASE_URL=... uv run python devtools/quality_report.py <노트북 id 또는 이름> [--json]

고치기 전후를 같은 명령으로 재서 비교한다(계산은 app/core/quality.py). 개념 이름은 화면에만 찍고 파일로 남기지 않는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.quality import doc_quality, notebook_quality
from app.db import SessionLocal
from app.models import AtomicDocument, Collection, DocumentSkeleton, Entity, Mention, Relation, SourceDocument


def _collection(db, key: str) -> Collection:
    try:
        c = db.get(Collection, UUID(key))
    except ValueError:
        c = db.execute(select(Collection).where(Collection.name == key)).scalars().first()
    if c is None:
        sys.exit(f"노트북을 찾지 못했다: {key}")
    return c


def report(db, col: Collection) -> dict:
    docs = db.execute(select(SourceDocument).where(SourceDocument.collection_id == col.id, SourceDocument.status == "ready")
                      .order_by(SourceDocument.filename)).scalars().all()
    out: dict = {"notebook": col.name, "docs": []}
    for d in docs:
        sk = db.get(DocumentSkeleton, d.id)
        if sk is None:
            out["docs"].append({"filename": d.filename, "skeleton": False})
            continue
        q = doc_quality(sk.topics, sk.relations, sk.dropped)
        out["docs"].append({"filename": d.filename, "skeleton": True, **asdict(q)})
    ids = [d.id for d in docs]
    rows = db.execute(
        select(Mention.entity_id, AtomicDocument.source_id, Entity.name)
        .join(AtomicDocument, AtomicDocument.id == Mention.atomic_id)
        .join(Entity, Entity.id == Mention.entity_id)
        .where(AtomicDocument.source_id.in_(ids), AtomicDocument.user_id == col.user_id)
    ).all()
    entities: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for eid, sid, name in rows:
        entities.setdefault(str(eid), set()).add(str(sid))
        names[str(eid)] = name
    edges = [(str(s), str(t)) for s, t in db.execute(
        select(Relation.subject_id, Relation.object_id).where(
            Relation.user_id == col.user_id, Relation.tier.is_distinct_from("relaxed"),
            Relation.subject_id.in_([UUID(e) for e in entities]), Relation.object_id.in_([UUID(e) for e in entities]))
    ).all()]
    out["notebook_quality"] = asdict(notebook_quality(entities, names, edges))
    return out


def _print(r: dict) -> None:
    print(f"# {r['notebook']}")
    for d in r["docs"]:
        if not d["skeleton"]:
            print(f"\n## {d['filename']} — 골격 없음")
            continue
        n = d["concepts"] or 1
        print(f"\n## {d['filename']}")
        print(f"- 개념 {d['concepts']} · 정의 검증 {d['definition_ok']}/{d['concepts']} ({d['definition_ok'] / n:.0%})"
              f" · 중요도 {d['importance']}")
        print(f"- 관계 {d['relations']} · REQUIRES {d['requires']} · 선수 있는 개념 {d['with_prereq']}/{d['concepts']} ({d['with_prereq'] / n:.0%})")
        print(f"- 단원 크기 {d['unit_sizes']}")
        print(f"- 버린 것 {d['dropped']}")
        if d["definition_failed"]:
            print(f"- 정의 검증 실패: {', '.join(d['definition_failed'])}")
    q = r["notebook_quality"]
    n = q["concepts"] or 1
    print(f"\n## 노트북 전체\n- 개념 {q['concepts']} · 연결 없음 {len(q['isolated'])} ({len(q['isolated']) / n:.0%}) · 자료를 넘는 간선 {q['cross_doc_edges']}")
    if q["isolated"]:
        print(f"- 연결 없음: {', '.join(q['isolated'])}")
    for a, b in q["near_duplicates"]:
        print(f"- 같은 개념 후보: {a} ↔ {b}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("notebook")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    with SessionLocal() as db:
        r = report(db, _collection(db, a.notebook))
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1, default=list))
    else:
        _print(r)


if __name__ == "__main__":
    main()

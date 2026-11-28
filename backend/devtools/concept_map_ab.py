"""개념 지도 단계 모델 A/B(11-28 처리 비용 줄이기) — 처리비의 68%(개념 지도·리듀스·관계, 판단 모델)를 더 싼 모델로 바꿔도 되는가.

같은 문서(이미 처리된 원자문서)로 skeleton.extract를 후보 모델로 다시 돌려 Sonnet 결과(기준)와 코드로 비교한다. 정답지가 아니라
기준과의 비교라는 점에 주의(기준도 틀릴 수 있다) — 그래서 기준과 무관한 품질 지표(정의 인용 검증 통과율·근거 있는 관계)를 함께 본다.
복사한 DB에서만 돈다(원본 측정 DB를 덮지 않게). 과금 — 승인 뒤.

    createdb -T synapse_timing synapse_cmab
    DATABASE_URL=…/synapse_cmab .venv/bin/python devtools/concept_map_ab.py --model anthropic/claude-haiku-4.5 --model google/gemini-2.5-flash
"""
from __future__ import annotations

import argparse
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select

from app.agents import skeleton
from app.agents._shared import default_embedding_provider
from app.config import get_settings
from app.core.llm import build_llm_provider
from app.core.skeleton import norm
from app.db import SessionLocal
from app.models import DocumentSkeleton, LLMCall, SourceDocument


def summary(sk: DocumentSkeleton) -> dict:
    cs = [c for t in sk.topics for c in t["concepts"]]
    names = {norm(c["name"]) for c in cs}
    core = {norm(c["name"]) for c in cs if c.get("importance") == "core"}
    req = [r for r in sk.relations if r["predicate"] == "REQUIRES"]
    return {"concepts": len(cs), "core": len(core), "topics": len(sk.topics), "names": names, "core_names": core,
            "def_ok": sum(1 for c in cs if c.get("definition_ok")), "relations": len(sk.relations), "requires": len(req)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="append", required=True)
    ap.add_argument("--dump-dir", help="후보마다 개념·관계 목록을 남길 곳(저장소 밖)")
    ap.add_argument("--rel-model", help="관계 단계만 다른 모델로(혼합: 개념 지도·리듀스 = --model, 관계 = 이것)")
    ap.add_argument("--source", help="문서 이름(여러 문서가 있는 DB에서 하나 고르기)")
    a = ap.parse_args()
    s = get_settings()
    db = SessionLocal()
    q = select(SourceDocument).where(SourceDocument.status == "ready")
    src = db.scalars(q.where(SourceDocument.filename == a.source) if a.source else q).one()
    base = summary(db.get(DocumentSkeleton, src.id))
    base_cost = float(db.scalar(select(func.sum(LLMCall.cost_usd)).where(
        LLMCall.source_id == src.id, LLMCall.purpose.in_(("concept_map", "concept_reduce", "skeleton_relations")))) or 0)
    rows = [("anthropic/claude-sonnet-4.5(기준, 처리 때)", base, base_cost, None)]
    emb = default_embedding_provider()
    for model in a.model:
        llm = build_llm_provider("openrouter", api_key=s.openrouter_api_key, model=model)
        rel = build_llm_provider("openrouter", api_key=s.openrouter_api_key, model=a.rel_model) if a.rel_model else None
        t0, start = time.monotonic(), datetime.now(UTC)
        sk = skeleton.extract(db, src.id, llm=llm, rel_llm=rel, embedder=emb)
        model = f"{model} + 관계 {a.rel_model}" if a.rel_model else model
        db.commit()
        cost = float(db.scalar(select(func.sum(LLMCall.cost_usd)).where(LLMCall.source_id == src.id, LLMCall.created_at >= start)) or 0)
        rows.append((model, summary(sk), cost, time.monotonic() - t0))
        # 후보마다 개념·관계 목록을 저장소 밖에 남긴다 — 같은 DB에서 다음 후보가 덮어써 읽을 수 없었다(11-28). 강의 내용이라 커밋하지 않는다
        if a.dump_dir:
            d = Path(a.dump_dir)
            d.mkdir(parents=True, exist_ok=True)
            body = [f"# {t['title']}: " + ", ".join(c["name"] for c in t["concepts"]) for t in sk.topics]
            body += [f"{r['source']} -{r['predicate']}-> {r['target']}" for r in sk.relations]
            (d / f"{src.filename[:20]}-{model.replace('/', '_').replace(' ', '')}.txt").write_text("\n".join(body), encoding="utf-8")
        print(model, {k: v for k, v in rows[-1][1].items() if not isinstance(v, set)}, f"${cost:.3f}", flush=True)

    lines = [f"# 개념 지도 단계 모델 A/B — {datetime.now():%Y-%m-%d %H:%M}", "",
             f"문서: {src.filename}({src.page_count}쪽). 같은 원자문서로 개념 지도·리듀스·관계를 후보 모델로 다시. 기준 = 처리 때 Sonnet 결과(정답지 아님).", "",
             "| 모델 | 개념 | 핵심 | 주제 | 정의 인용 검증 통과 | 관계(REQUIRES) | 기준 핵심 개념 재현 | 기준과 개념 겹침(자카드) | 비용(정가) | 시간 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for model, r, cost, sec in rows:
        rec = len(r["core_names"] & base["core_names"]) / max(1, len(base["core_names"]))
        jac = len(r["names"] & base["names"]) / max(1, len(r["names"] | base["names"]))
        lines.append(f"| {model} | {r['concepts']} | {r['core']} | {r['topics']} | {r['def_ok']}/{r['concepts']} | "
                     f"{r['relations']}({r['requires']}) | {rec:.0%} | {jac:.0%} | ${cost:.3f} | {'-' if sec is None else f'{sec:.0f}s'} |")
    out = Path(__file__).parents[1] / "eval" / "results" / f"conceptmap-ab-{datetime.now():%Y%m%d-%H%M%S}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()

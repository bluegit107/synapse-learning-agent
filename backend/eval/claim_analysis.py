"""Citation Precision 하락 원인 분석 — 답변 claim 단위 진단 데이터 수집(2026-09-26, 재설계 1단계).

eval/run.py와 같은 골든셋·같은 answer 경로(qa.answer_detailed)를 쓰되, claim마다 다음을 남긴다:
  - verdict / support(인용 문서 최대 유사도 — citation.verify가 본 값)
  - claim 언어 vs 인용 문서 언어(교차 언어 여부)
  - 검색된 전체 컨텍스트와의 최대 유사도(인용 누락 검사)
  - 인용 문서들을 이어붙인 텍스트와의 유사도(여러 문서를 종합한 문장 검사)
검증 규칙·임계치는 바꾸지 않는다 — 관측만 한다. 질문마다 primary 모델 답변 1회 과금.

    DATABASE_URL=... python -m eval.claim_analysis --email ... --label old --reps 2 --out eval/results/claims-old.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--golden", type=Path, default=Path(__file__).parent / "golden_lectures.jsonl")
    args = ap.parse_args()

    from sqlalchemy import select, text

    from app.agents import qa
    from app.agents._shared import default_embedding_provider
    from app.core.citation import ENTAILMENT_THRESHOLD
    from app.core.lang import detect_language
    from app.core.resolve import cosine_similarity
    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    user = db.scalar(select(User).where(User.email == args.email))
    embedder = default_embedding_provider()
    cases = [json.loads(x) for x in args.golden.read_text(encoding="utf-8").splitlines() if x.strip()]
    cases = [c for c in cases if not c.get("must_abstain")]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as fh:
        for rep in range(args.reps):
            for case in cases:
                trace = qa.answer_detailed(case["q"], user.id, db=db)
                if trace.verification is None or not trace.context_ids:
                    continue
                rows = db.execute(
                    text("SELECT id, title, body_md, lang FROM atomic_documents WHERE id = ANY((:ids)::uuid[])"),
                    {"ids": [str(i) for i in trace.context_ids]},
                ).all()
                ctx = {r.id: r for r in rows}
                claims = trace.verification.claims
                cited_sets = [[s for s in c.claim.source_ids if s in ctx] for c in claims]
                concat = ["\n\n".join(ctx[s].body_md for s in ids) for ids in cited_sets]
                bodies = [ctx[i].body_md for i in trace.context_ids]
                vecs = embedder.embed([c.claim.text for c in claims] + bodies + [t for t in concat if t])
                n = len(claims)
                claim_v, body_v = vecs[:n], dict(zip(trace.context_ids, vecs[n:n + len(bodies)], strict=True))
                concat_v = iter(vecs[n + len(bodies):])
                for c, cv, ids, cat in zip(claims, claim_v, cited_sets, concat, strict=True):
                    sims = {str(i): round(cosine_similarity(cv, body_v[i]), 4) for i in trace.context_ids}
                    cited_max = max((sims[str(i)] for i in ids), default=None)
                    all_max_id = max(sims, key=sims.get)
                    fh.write(json.dumps({
                        "label": args.label, "rep": rep, "case": case["id"], "q": case["q"],
                        "claim": c.claim.text, "verdict": c.verdict.value, "support": c.support,
                        "claim_lang": detect_language(c.claim.text),
                        "cited": [str(i) for i in ids],
                        "cited_langs": sorted({ctx[i].lang or "?" for i in ids}),
                        "cited_titles": [ctx[i].title for i in ids],
                        "cited_max_fresh": cited_max,
                        "all_max": sims[all_max_id], "all_max_id": all_max_id,
                        "all_max_is_cited": all_max_id in {str(i) for i in ids},
                        "all_max_title": ctx[next(i for i in trace.context_ids if str(i) == all_max_id)].title,
                        "concat_sim": round(cosine_similarity(cv, next(concat_v)), 4) if cat else None,
                        "threshold": ENTAILMENT_THRESHOLD,
                        "cited_bodies": [ctx[i].body_md for i in ids],
                    }, ensure_ascii=False) + "\n")
                fh.flush()
                print(f"{args.label} rep{rep} {case['id']}: {sum(c.verdict.value == 'ok' for c in claims)}/{n} ok", flush=True)
    db.close()


if __name__ == "__main__":
    main()

"""평가 러너 —.

지표가 나쁘다고 임계치를 낮추지 않는다. 임계치 변경은 ADR을 먼저 쓴다.

실제 DB(인제스천이 끝난 계정)에 골든셋 질문을 던져 agents.qa.answer_detailed의 경과로 지표를 잰다.
질문마다 primary 모델 답변 1회 + 임베딩·재랭크가 과금된다(24문항 ≈ $0.2).

    make eval ARGS="--email e2e-xxx@synapse.dev"                         # 기본 골든셋(강의 코퍼스)
    make eval ARGS="--email ... --golden eval/golden.jsonl -k single"     # 유형 필터
    DATABASE_URL=...synapse_e2e make eval ARGS="--email ..."             # 대상 DB 지정

지표:
- citation_precision: 생성된 claim 중 citation.verify 통과 비율(답할 수 있는 문항만)
- unknown_source_rate: 검색되지 않은 id를 인용한 claim 비율. 0이 아니면 회귀
- answer_recall_at_10: 정답 근거(기대 원본 문서 + 근거 키워드를 담은 원자문서)가 RRF 상위 10에 든 문항 비율
- answer_keyword_recall: 답변이 must_include 그룹(동의어 묶음)을 몇 개 담았는가의 평균 — 참고 지표
- source_precision: 인용된 원자문서 중 기대 원본 문서에서 온 비율 — 참고 지표
- card_validity: 카드 생성 LLM 성공 호출 중 검증을 통과해 저장된 카드 비율
- abstain_accuracy: 답이 코퍼스에 없는 문항에서 실제로 기권했는가
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

GOLDEN = Path(__file__).parent / "golden_lectures.jsonl"
RESULTS = Path(__file__).parent / "results"
RECALL_K = 10


def load_golden(path: Path = GOLDEN) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _has_any(text: str, words: list[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True, help="인제스천이 끝난 평가 대상 계정")
    ap.add_argument("--golden", type=Path, default=GOLDEN)
    ap.add_argument("-k", dest="type_filter", help="문항 유형 부분일치 필터(single/multi/unanswerable)")
    ap.add_argument("--label", default="", help="결과 파일에 남길 설명(예: baseline, adr-0024)")
    args = ap.parse_args()

    from sqlalchemy import func, select

    from app.agents import qa
    from app.db import SessionLocal
    from app.models import AtomicDocument, Card, LLMCall, SourceDocument, User

    cases = load_golden(args.golden)
    if args.type_filter:
        cases = [c for c in cases if args.type_filter in c.get("type", "")]

    db = SessionLocal()
    user = db.scalar(select(User).where(User.email == args.email))
    if user is None:
        raise SystemExit(f"계정 없음: {args.email}")
    rows = db.execute(
        select(AtomicDocument.id, SourceDocument.filename, AtomicDocument.title, AtomicDocument.body_md)
        .join(SourceDocument, SourceDocument.id == AtomicDocument.source_id)
        .where(AtomicDocument.user_id == user.id)
    ).all()
    atom_source = {r.id: r.filename for r in rows}
    atom_text = {r.id: f"{r.title}\n{r.body_md}" for r in rows}
    db.commit()

    per_case = []
    claims_total = claims_ok = unknown = 0
    recall_hits = answerable = 0
    kw_scores: list[float] = []
    src_prec_num = src_prec_den = 0
    abstain_ok = abstain_total = 0
    for case in cases:
        t0 = time.monotonic()
        trace = qa.answer_detailed(case["q"], user.id, db=db)
        elapsed = time.monotonic() - t0
        res = trace.response
        row = {"id": case["id"], "type": case["type"], "grounded": res.grounded,
               "citations": len(res.citations), "rejected": res.rejected_count, "sec": round(elapsed, 1)}
        if case.get("must_abstain"):
            abstain_total += 1
            abstain_ok += int(not res.grounded)
            row["abstained"] = not res.grounded
        else:
            answerable += 1
            expected = set(case["expected_sources"])
            hit = any(
                atom_source.get(a) in expected and _has_any(atom_text.get(a, ""), case["evidence_keywords"])
                for a in trace.candidate_ids[:RECALL_K]
            )
            recall_hits += int(hit)
            if trace.verification is not None:
                claims_total += len(trace.verification.claims)
                claims_ok += len(trace.verification.publishable)
                unknown += sum(c.verdict.value == "unknown_source" for c in trace.verification.claims)
            groups = case.get("must_include", [])
            kw = sum(_has_any(res.answer, g) for g in groups) / len(groups) if groups and res.grounded else 0.0
            kw_scores.append(kw)
            src_prec_den += len(res.citations)
            src_prec_num += sum(atom_source.get(c) in expected for c in res.citations)
            row.update(recall_hit=hit, keyword_recall=round(kw, 2))
        per_case.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)

    ok_cards = db.scalar(
        select(func.count()).select_from(LLMCall)
        .where(LLMCall.user_id == user.id, LLMCall.purpose == "generate_card", LLMCall.ok.is_(True))
    ) or 0
    cards = db.scalar(select(func.count()).select_from(Card).where(Card.user_id == user.id)) or 0
    db.close()

    metrics = {
        "label": args.label,
        "email": args.email,
        "golden": args.golden.name,
        "citation_precision": round(claims_ok / claims_total, 4) if claims_total else None,
        "unknown_source_rate": round(unknown / claims_total, 4) if claims_total else None,
        f"answer_recall_at_{RECALL_K}": round(recall_hits / answerable, 4) if answerable else None,
        "answer_keyword_recall": round(sum(kw_scores) / len(kw_scores), 4) if kw_scores else None,
        "source_precision": round(src_prec_num / src_prec_den, 4) if src_prec_den else None,
        "card_validity": round(cards / ok_cards, 4) if ok_cards else None,
        "abstain_accuracy": round(abstain_ok / abstain_total, 4) if abstain_total else None,
        "n_cases": len(cases),
        "claims": claims_total,
        "cases": per_case,
    }
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}{'-' + args.label if args.label else ''}.json"
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2))
    summary = {k: v for k, v in metrics.items() if k != "cases"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"→ {out}")


if __name__ == "__main__":
    main()

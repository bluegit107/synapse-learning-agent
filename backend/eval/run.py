"""평가 러너 —.

지표가 나쁘다고 임계치를 낮추지 않는다. 임계치 변경은 ADR을 먼저 쓴다.

실제 DB(처리가 끝난 계정)에 골든셋 질문을 던져 **제품의 질문 경로(agents/assistant.run)**로 지표를 잰다 — 수집(검색 먼저 +
도구 걸음) → 작성 → 검증. 실행 기록(assistant_runs)의 근거 목록·탈락 문장으로 재현율·정밀도를 센다.
2026-11-16 전에는 쓰는 화면이 없는 옛 /qa 경로(검색 → 재랭킹 → 답 1회)를 쟀다 — 그 경로는 지웠다.
질문마다 판단 모델 걸음·작성이 과금된다(노트북 질문 1개 ≈ $0.015~0.035, 웹 보충은 기본 끔).

    make eval ARGS="--email e2e-xxx@synapse.dev"                         # 기본 골든셋(강의 코퍼스), 서재 전체 범위
    make eval ARGS="--email ... --notebook 운영체제"                       # 노트북 범위(화면의 노트북 채팅과 같은 경로)
    make eval ARGS="--email ... --golden eval/golden.jsonl -k single"     # 유형 필터

지표:
- citation_precision: 작성된 근거 문장(claims) 중 검증을 통과한 비율(답할 수 있는 문항만)
- unknown_source_rate: 이번 실행에 없던 근거 번호를 인용한 문장 비율. 0이 아니면 회귀
- answer_recall_at_10: 정답 근거(기대 원본 문서 + 근거 키워드를 담은 원자문서)가 이번 실행이 모은 원자문서 앞 10개에 든 문항 비율
- answer_keyword_recall: 답변이 must_include 그룹(동의어 묶음)을 몇 개 담았는가의 평균 — 참고 지표
- source_precision: 인용된 원자문서 중 기대 원본 문서에서 온 비율 — 참고 지표
- card_validity: 카드 생성 LLM 성공 호출 중 검증을 통과해 저장된 카드 비율
- abstain_accuracy: 답이 코퍼스에 없는 문항에서 근거 답을 내지 않았는가(자료 밖 보충은 근거 답이 아니다)
- usd·llm_calls·sec: 문항당 평균 비용(실행 기록의 토큰 × 단가)·LLM 호출 수·시간
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

GOLDEN = Path(__file__).parent / "golden_lectures.jsonl"
RESULTS = Path(__file__).parent / "results"
RECALL_K = 10
CLAIM_REJECTS = {"no_ref", "unknown_ref", "numbers_mismatch"}   # 근거 문장(claims) 검증에서 떨어진 사유(그 밖은 인용 검증 verdict)


def load_golden(path: Path = GOLDEN) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _has_any(text: str, words: list[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def claim_rejects(rejected: list[dict]) -> list[dict]:
    """실행 기록의 탈락 문장 중 근거 문장(S·T 번호)의 것만 — 일반 설명(번호 없음)·웹 보충(W 번호) 탈락은 뺀다."""
    out = []
    for r in rejected:
        refs = [str(x).upper() for x in r.get("refs") or []]
        if r.get("reason") in CLAIM_REJECTS or (refs and not all(x.startswith("W") for x in refs)):
            out.append(r)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True, help="처리가 끝난 평가 대상 계정")
    ap.add_argument("--golden", type=Path, default=GOLDEN)
    ap.add_argument("--notebook", help="이 노트북 범위로 묻는다(없으면 서재 전체)")
    ap.add_argument("-k", dest="type_filter", help="문항 유형 부분일치 필터(single/multi/unanswerable)")
    ap.add_argument("--label", default="", help="결과 파일에 남길 설명(예: baseline, adr-0024)")
    ap.add_argument("--web", action="store_true", help="자료 밖 웹 보충을 켠다(기본 끔 — 문서 근거 지표만)")
    args = ap.parse_args()

    from sqlalchemy import func, select

    from app.agents import assistant
    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import AssistantRun, AtomicDocument, Card, Collection, LLMCall, SourceDocument, User

    if not args.web:
        get_settings().web_search_provider = "none"
    cases = load_golden(args.golden)
    if args.type_filter:
        cases = [c for c in cases if args.type_filter in c.get("type", "")]

    db = SessionLocal()
    user = db.scalar(select(User).where(User.email == args.email))
    if user is None:
        raise SystemExit(f"계정 없음: {args.email}")
    collection_id = None
    if args.notebook:
        col = db.scalar(select(Collection).where(Collection.user_id == user.id, Collection.name == args.notebook))
        if col is None:
            raise SystemExit(f"노트북 없음: {args.notebook}")
        collection_id = col.id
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
    usd = calls = secs = 0.0
    for case in cases:
        t0 = time.monotonic()
        res = assistant.run(case["q"], user.id, db=db, collection_id=collection_id, record=True)
        elapsed = time.monotonic() - t0
        run = db.get(AssistantRun, res.run_id)
        evidence = [UUID(e["atom_id"]) for e in (run.evidence if run else []) if e.get("kind") == "atom"]
        rejects = claim_rejects(run.rejected if run else [])
        cost = run.cost_usd if run else 0.0
        usd, calls, secs = usd + cost, calls + res.llm_calls, secs + elapsed
        cited = [s.id for s in res.sources]
        row = {"id": case["id"], "type": case["type"], "grounded": res.grounded, "citations": len(cited),
               "rejected": len(rejects), "llm_calls": res.llm_calls, "usd": round(cost, 4), "sec": round(elapsed, 1)}
        if case.get("must_abstain"):
            abstain_total += 1
            abstain_ok += int(not res.grounded)
            row["abstained"] = not res.grounded
        else:
            answerable += 1
            expected = set(case["expected_sources"])
            hit = any(
                atom_source.get(a) in expected and _has_any(atom_text.get(a, ""), case["evidence_keywords"])
                for a in evidence[:RECALL_K]
            )
            recall_hits += int(hit)
            claims_total += len(res.claims) + len(rejects)
            claims_ok += len(res.claims)
            unknown += sum(r.get("reason") in ("unknown_ref", "unknown_source") for r in rejects)
            groups = case.get("must_include", [])
            kw = sum(_has_any(res.answer, g) for g in groups) / len(groups) if groups and res.grounded else 0.0
            kw_scores.append(kw)
            src_prec_den += len(cited)
            src_prec_num += sum(atom_source.get(c) in expected for c in cited)
            row.update(recall_hit=hit, keyword_recall=round(kw, 2))
        per_case.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)

    ok_cards = db.scalar(
        select(func.count()).select_from(LLMCall)
        .where(LLMCall.user_id == user.id, LLMCall.purpose == "generate_card", LLMCall.ok.is_(True))
    ) or 0
    cards = db.scalar(select(func.count()).select_from(Card).where(Card.user_id == user.id)) or 0
    db.close()

    n = len(cases) or 1
    metrics = {
        "label": args.label,
        "path": "assistant" + (f" · notebook={args.notebook}" if args.notebook else " · library"),
        "email": args.email,
        "golden": args.golden.name,
        "citation_precision": round(claims_ok / claims_total, 4) if claims_total else None,
        "unknown_source_rate": round(unknown / claims_total, 4) if claims_total else None,
        f"answer_recall_at_{RECALL_K}": round(recall_hits / answerable, 4) if answerable else None,
        "answer_keyword_recall": round(sum(kw_scores) / len(kw_scores), 4) if kw_scores else None,
        "source_precision": round(src_prec_num / src_prec_den, 4) if src_prec_den else None,
        "card_validity": round(cards / ok_cards, 4) if ok_cards else None,
        "abstain_accuracy": round(abstain_ok / abstain_total, 4) if abstain_total else None,
        "usd_per_case": round(usd / n, 4), "llm_calls_per_case": round(calls / n, 2), "sec_per_case": round(secs / n, 1),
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

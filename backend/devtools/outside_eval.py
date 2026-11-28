"""자료 밖 보충 평가(4a 끝 조건) — 실제 모델로 20건을 돌려 분기와 블록 분리를 잰다. ⚠ 과금(작성·웹 검색).

문항: eval/outside_cases.jsonl(예전에 기권하던 범위 밖 10 + 자료 주제 심화 10). 심화 문항은 '교착 상태' 자료가 있는 계정 기준이다
(다른 계정이면 심화 문항이 범위 밖처럼 동작한다 — 리포트에 그대로 남는다).
재는 것(테스트의 mock 검사와 같은 규칙, 이번엔 실제 모델의 판단):
  ① 보충 제공   supplement가 비지 않은 비율(목표 20/20)
  ② 블록 섞임   문서 근거 문장에 W번호 · 보충 문장에 S/T번호(목표 0)
  ③ 분기       outside가 기대(general·web)와 같은 비율, 웹 호출은 web 문항에서만(불필요한 웹 호출 0)
  ④ 지연·비용   문항별 지연, llm_calls 비용 합
리포트에는 분기·수치만, 답 문장은 같은 이름의 .json(커밋 제외)에.

    cd backend && uv run python devtools/outside_eval.py --account domain-v2 # 실행 전 예상 비용을 보고·승인
    → backend/eval/results/outside-<시각>.md (+ .json)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select

from app.agents import assistant
from app.db import SessionLocal
from app.models import LLMCall, ToolCallLog, User

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", required=True, help="계정 이메일 앞부분(예: domain-v2)")
    ap.add_argument("--limit", type=int, default=0, help="앞에서 n건만(0 = 전부)")
    ap.add_argument("--ids", nargs="*", help="이 문항만(예: o4 d6 — 고친 뒤 실패 건 재측정)")
    a = ap.parse_args()
    cases = [json.loads(x) for x in (ROOT / "eval/outside_cases.jsonl").read_text().splitlines() if x.strip()]
    cases = cases[: a.limit] if a.limit else cases
    cases = [c for c in cases if c["id"] in a.ids] if a.ids else cases
    db = SessionLocal()
    uid = db.execute(select(User.id).where(User.email.like(f"{a.account}%"))).scalar_one()
    rows, raw = [], []
    for c in cases:
        t0 = time.monotonic()
        out = assistant.run(c["q"], uid, db=db)
        ms = int((time.monotonic() - t0) * 1000)
        web_calls = db.scalar(select(func.count()).select_from(ToolCallLog)
                              .where(ToolCallLog.session_id == out.run_id, ToolCallLog.tool == "web_search"))
        cost = db.scalar(select(func.coalesce(func.sum(LLMCall.cost_usd), 0)).where(LLMCall.run_id == out.run_id))
        mixed = sum(any(r.startswith("W") for r in cl.tool_refs) for cl in out.claims) + sum(
            any(r[:1] in "ST" for r in s.refs) for s in out.supplement)
        rows.append({"id": c["id"], "kind": c["kind"], "expect": c["expect"], "outside": out.outside, "grounded": out.grounded,
                     "claims": len(out.claims), "supplement": len(out.supplement), "web_calls": web_calls, "mixed": mixed,
                     "ms": ms, "cost_usd": float(cost or 0)})
        raw.append({"id": c["id"], "q": c["q"], "response": out.model_dump(mode="json")})
        print(f"{c['id']:>4} {c['expect']:>7} → {out.outside:>7} 보충 {len(out.supplement)} 웹 {web_calls} {ms}ms", flush=True)
    n = len(rows)
    supplied = sum(r["supplement"] > 0 for r in rows)
    routed = sum(r["outside"] == r["expect"] for r in rows)
    needless_web = sum(r["web_calls"] > 0 and r["expect"] != "web" for r in rows)
    mixed = sum(r["mixed"] for r in rows)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    out_dir = ROOT / "eval/results"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [f"# 자료 밖 보충 평가 {stamp}", "",
          f"- 보충 제공 {supplied}/{n} · 블록 섞임 {mixed} · 분기 일치 {routed}/{n} · 불필요한 웹 호출 {needless_web}",
          f"- 비용 합 ${sum(r['cost_usd'] for r in rows):.4f} · 지연 중앙값 {sorted(r['ms'] for r in rows)[n // 2]}ms", "",
          "| id | 종류 | 기대 | 분기 | 근거 답 | 보충 | 웹 호출 | 섞임 | 지연(ms) |", "|---|---|---|---|---|---|---|---|---|"]
    md += [f"| {r['id']} | {r['kind']} | {r['expect']} | {r['outside']} | {r['claims']} | {r['supplement']} | {r['web_calls']} | {r['mixed']} | {r['ms']} |"
           for r in rows]
    (out_dir / f"outside-{stamp}.md").write_text("\n".join(md) + "\n")
    (out_dir / f"outside-{stamp}.json").write_text(json.dumps({"rows": rows, "raw": raw}, ensure_ascii=False, indent=1))
    print("\n".join(md[:4]))
    return 0 if supplied == n and mixed == 0 and needless_web == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

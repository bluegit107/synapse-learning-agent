"""구조 비교 벤치 — 단일 에이전트(지금 제품) vs 감독자(supervisor) 다중 에이전트. '멀티에이전트가 맞지 않았다'의 근거.

같은 질문(tool_bench.BENCH 17개)·같은 모델(judge)·같은 도구·같은 작성·검증으로 구조만 바꾼다.
  single      제품 경로 그대로 — ReAct 하나가 도구 10개 중에서 고른다(assistant.run)
  supervisor  감독자(judge 1회)가 질문을 전문 에이전트에 나눠 준다 → 전문 에이전트마다 같은 ReAct 루프(도구를 자기 몫만)
              → 작성·검증까지 각자 → 코드가 근거 문장을 합친다(합치는 LLM 호출은 두지 않는다 = 다중 에이전트의 가장 싼 형태)
    material  자료 담당: search_documents · get_concept · get_learning_map · search_lecture
    study     학습 관리 담당: get_review_status · get_schedule · get_quiz_results · list_notebooks · get_course_info · propose_task
  전문 에이전트가 둘이면 동시에 돌린다(스레드·세션 따로) — 다중 에이전트에 유리한 쪽으로 쟀다.

지표는 tool_bench.score 그대로 + 문항별 비용(llm_calls.cost_usd = 정가, 실행 id 기준)·청구 추정(캐시 읽기 10%, `_billed`)·LLM 호출 수·지연. 답 문장은 리포트에 남기지 않는다.
판단 모델 과금 — 실행 전 예상 금액을 보이고 승인받는다.

    cd backend && DATABASE_URL=postgresql+psycopg://synapse:synapse@localhost:5432/synapse_ab \\
        .venv/bin/python devtools/arch_bench.py --account domain-v2 [--only x] [--arch single|supervisor]
    → backend/eval/results/archbench-<시각>.md (+ .json, 커밋 제외)
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.agents import assistant, planning
from app.agents._shared import default_llm_provider, llm_call_row
from app.config import get_settings
from app.core.tools import ToolRegistry
from app.db import SessionLocal
from app.models import LLMCall, ToolCallLog, User
from app.schemas import AssistantResponse
from devtools import tool_bench

OUT = Path(__file__).resolve().parents[1] / "eval" / "results"

SPECIALISTS = {
    "material": frozenset({"search_documents", "get_concept", "get_learning_map", "search_lecture"}),
    "study": frozenset({"get_review_status", "get_schedule", "get_quiz_results", "list_notebooks", "get_course_info",
                        "propose_task"}),
}


class Route(BaseModel):
    agent: Literal["material", "study"]
    question: str = Field(description="그 에이전트에게 맡길 질문(사용자 말 그대로 또는 그 부분)")


class SupervisorOut(BaseModel):
    routes: list[Route] = Field(min_length=1, max_length=2)


SUPERVISOR_PROMPT = (
    "당신은 학습 도우미의 감독자입니다. 사용자 질문을 전문 에이전트에게 나눠 맡깁니다. 직접 답하지 않습니다.\n"
    "- material: 사용자가 올린 자료의 내용·개념·개념 사이 관계·학습 순서(학습 지도)·수업 녹음 전사\n"
    "- study: 복습할 카드·일정·퀴즈 기록·노트북 현황·수업 정보(과제·시험)·할 일 만들기 제안\n"
    "질문이 두 영역에 걸치면 둘로 나눠 각각의 부분 질문을 적습니다. 한 영역이면 하나만. 자료에 없을 것 같은 개념 질문도 material입니다."
)


class _ScopedRegistry:
    """assistant 모듈의 REGISTRY 자리에 넣는 대리 — 스레드마다 전문 에이전트 몫의 도구만 보이게(벤치 전용, 제품 코드는 그대로)."""

    def __init__(self, base: ToolRegistry):
        self.base, self.local = base, threading.local()

    def __getattr__(self, name: str):
        return getattr(getattr(self.local, "reg", None) or self.base, name)


SCOPED = _ScopedRegistry(assistant.REGISTRY)
assistant.REGISTRY = SCOPED
SUB_REGISTRY = {k: ToolRegistry([s for s in assistant.SPECS if s.name in names], allowed=frozenset({"read", "propose"}))
                for k, names in SPECIALISTS.items()}


def _specialist(agent: str, question: str, uid, run_id) -> AssistantResponse:
    SCOPED.local.reg = SUB_REGISTRY[agent]
    try:   # 스레드마다 세션·공급자 따로(db=None → run이 자기 세션을 연다)
        return assistant.run(question, uid, llm=default_llm_provider("judge"), compose_llm=default_llm_provider("judge"),
                             run_id=run_id, record=False)
    finally:
        SCOPED.local.reg = None


def run_supervisor(question: str, uid, db, run_id) -> tuple[AssistantResponse, list[str]]:
    sup = default_llm_provider("judge")
    t0 = time.monotonic()
    res = sup.structured(SupervisorOut, system=SUPERVISOR_PROMPT, user=question)
    db.add(llm_call_row(user_id=uid, agent="arch_bench", purpose="supervisor_route", model=res.model, usage=res.usage,
                        latency_ms=int((time.monotonic() - t0) * 1000), attempts=res.attempts, run_id=run_id))
    db.commit()
    routes = res.parsed.routes
    with ThreadPoolExecutor(max_workers=len(routes)) as pool:
        outs = list(pool.map(lambda r: _specialist(r.agent, r.question, uid, run_id), routes))
    merged = AssistantResponse(
        answer="\n\n".join(o.answer for o in outs if o.answer),
        grounded=any(o.grounded for o in outs),
        rejected_count=sum(o.rejected_count for o in outs),
        claims=[c for o in outs for c in o.claims],
        trace=[t for o in outs for t in o.trace],            # 걸음 번호는 전문 에이전트마다 1부터(첫 걸음 적중을 각자 센다)
        steps=max(o.steps for o in outs),                     # 동시에 돈다 — 걸음 상한 검사는 가장 긴 쪽
        proposals=[p for o in outs for p in o.proposals],
        stop_reason="done" if all(o.stop_reason == "done" for o in outs) else next(o.stop_reason for o in outs if o.stop_reason != "done"),
        llm_calls=1 + sum(o.llm_calls for o in outs),
        run_id=run_id,
    )
    return merged, [r.agent for r in routes]


def bench(arch: str, uid, db) -> list[dict]:
    rows = []
    for q in tool_bench.BENCH:
        rid = uuid.uuid4()
        t0 = time.perf_counter()
        routes: list[str] = []
        try:
            if arch == "single":
                out = assistant.run(q.question, uid, db=db, llm=default_llm_provider("judge"),
                                    compose_llm=default_llm_provider("judge"), run_id=rid, record=False)
            else:
                out, routes = run_supervisor(q.question, uid, db, rid)
            for p in out.proposals:   # 시연 계정 제안 큐를 어지럽히지 않게
                planning.dismiss_suggestion(db, uid, p.id)
            db.commit()
            ms = int((time.perf_counter() - t0) * 1000)
            r = {"id": q.id, "kind": q.kind, **tool_bench.score(q, out), "ms": ms, "routes": routes, "llm_calls": out.llm_calls,
                 "trace": [{"step": s.step, "tool": s.tool, "args": s.arguments, "ok": s.ok} for s in out.trace],
                 "answer": out.answer, "error": None}
        except Exception as exc:  # noqa: BLE001 — 벤치는 실패도 결과로
            db.rollback()
            r = {"id": q.id, "kind": q.kind, "tool_hit": False, "tool_precision": 0.0, "first_ok": False, "args_valid": 0.0,
                 "key_args": False if q.args else None, "stopped": False, "answer_ok": False, "calls": 0, "steps": 0,
                 "stop": "exception", "rejected": 0, "claims": 0, "ms": int((time.perf_counter() - t0) * 1000),
                 "routes": routes, "llm_calls": 0, "trace": [], "answer": "", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        r["cost_usd"] = float(db.scalar(select(func.coalesce(func.sum(LLMCall.cost_usd), 0)).where(LLMCall.run_id == rid)) or 0)
        r["cached_tokens"], r["billed_usd"] = _billed(db, rid)
        r["prompt_tokens"] = int(db.scalar(select(func.coalesce(func.sum(LLMCall.prompt_tokens), 0)).where(LLMCall.run_id == rid)) or 0)
        r["unknown_tool"] = db.scalar(select(func.count()).select_from(ToolCallLog).where(
            ToolCallLog.session_id == rid, ToolCallLog.ok.is_(False), ToolCallLog.error.like("알 수 없는 도구%")))
        rows.append(r)
        print(f"  {arch:<10} {q.id:<20} 도구{'✓' if r['tool_hit'] or not q.tools else '✗'} 답{'✓' if r['answer_ok'] else '✗'} "
              f"{r['ms']:>6}ms ${r['cost_usd']:.4f} {'+'.join(routes)}", flush=True)
    return rows


CACHE_READ = 0.10   # Anthropic 캐시 읽기 = 입력 정가의 10%. 캐시 쓰기 할증(1.25배)은 공급자가 따로 알려 주지 않아 빼고 셈한다(그만큼 낮게 나옴)


def _billed(db, rid) -> tuple[int, float]:
    """청구 추정 = 정가 − 캐시 읽기 토큰 × 입력 단가 × 90%. llm_calls.cached_tokens(alembic 0034)로."""
    prices = get_settings().llm_prices()
    cached, saved = 0, 0.0
    for model, n in db.execute(select(LLMCall.model, LLMCall.cached_tokens).where(LLMCall.run_id == rid, LLMCall.cached_tokens > 0)):
        cached += n
        saved += n * prices.get(model, (0.0, 0.0))[0] * (1 - CACHE_READ) / 1_000_000
    total = float(db.scalar(select(func.coalesce(func.sum(LLMCall.cost_usd), 0)).where(LLMCall.run_id == rid)) or 0)
    return cached, total - saved


def _pct(xs) -> str:
    return tool_bench._pct(xs)


def _cache_share(rows: list[dict]) -> str:
    return f"{sum(r.get('cached_tokens', 0) for r in rows) / max(1, sum(r.get('prompt_tokens', 0) for r in rows)):.0%}"


def report(results: dict[str, list[dict]]) -> str:
    with_tools = [q.id for q in tool_bench.BENCH if q.tools]
    L = [f"# 구조 비교 벤치 — {datetime.now(UTC).astimezone():%Y-%m-%d %H:%M}", "",
         f"질문 {len(tool_bench.BENCH)}개(tool_bench와 같음) · 모델 judge(걸음·작성·감독자 모두) · 작성·검증 같음 · 답 문장은 남기지 않는다(D3).", "",
         "| 구조 | 필수 도구 | 첫 걸음 적중 | 도구 정밀도 | 핵심 인자 | 멈춤 | 답/기권 정답 | 복합 2 | 모르는 도구 호출 | LLM 호출 평균 | 지연 중앙값 | 비용 합(정가) | 질문당(정가) | 캐시 읽기 비율 | 질문당(청구 추정) | 오류 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for arch, rows in results.items():
        tr = [r for r in rows if r["id"] in with_tools]
        comp = [r for r in rows if r["kind"] == "composite"]
        cost = sum(r["cost_usd"] for r in rows)
        L.append(f"| {arch} | {_pct([r['tool_hit'] for r in tr])} | {_pct([r['first_ok'] for r in tr])} | {_pct([r['tool_precision'] for r in rows])} | "
                 f"{_pct([r['key_args'] for r in rows])} | {_pct([r['stopped'] for r in rows])} | {_pct([r['answer_ok'] for r in rows])} | "
                 f"{_pct([r['answer_ok'] and r['tool_hit'] for r in comp])} | {sum(r['unknown_tool'] for r in rows)} | "
                 f"{statistics.mean(r['llm_calls'] for r in rows):.1f} | {int(statistics.median(r['ms'] for r in rows)) / 1000:.1f}s | "
                 f"${cost:.3f} | ${cost / len(rows):.4f} | {_cache_share(rows)} | ${sum(r.get('billed_usd', 0) for r in rows) / len(rows):.4f} | "
                 f"{sum(1 for r in rows if r['error'])} |")
    L += ["", "## 질문별", "", "| 질문 | " + " | ".join(f"{a} 도구·답·비용·지연" for a in results) + " | 감독자 배정 |",
          "|---|" + "---|" * (len(results) + 1)]
    by_id = {a: {r["id"]: r for r in rows} for a, rows in results.items()}
    for q in tool_bench.BENCH:
        cells = []
        for a in results:
            r = by_id[a].get(q.id)
            cells.append("-" if r is None else f"{'✓' if r['tool_hit'] or not q.tools else '✗'} {'✓' if r['answer_ok'] else '✗'} "
                         f"${r['cost_usd']:.3f} {r['ms'] / 1000:.1f}s")
        sup = by_id.get("supervisor", {}).get(q.id)
        L.append(f"| {q.id} ({q.kind}) | " + " | ".join(cells) + f" | {'+'.join(sup['routes']) if sup else '-'} |")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", required=True, help="시연 계정 이메일 앞부분(예: domain-v2)")
    ap.add_argument("--arch", choices=["single", "supervisor"], action="append", help="기본: 둘 다")
    ap.add_argument("--only", help="질문 id 앞부분으로 거르기(예: x)")
    a = ap.parse_args()
    if a.only:
        tool_bench.BENCH = [q for q in tool_bench.BENCH if q.id.startswith(a.only)]
    db = SessionLocal()
    uid = db.execute(select(User.id).where(User.email.like(f"{a.account}%"))).scalar_one()
    results = {arch: bench(arch, uid, db) for arch in (a.arch or ["single", "supervisor"])}
    OUT.mkdir(parents=True, exist_ok=True)
    stem = OUT / f"archbench-{datetime.now(UTC).astimezone():%Y%m%d-%H%M}"
    stem.with_suffix(".md").write_text(report(results), encoding="utf-8")
    stem.with_suffix(".json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n리포트: {stem.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

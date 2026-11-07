"""도구 호출 벤치(벤치 확장) — 학습 도우미 에이전트를 실제 DB·실제 도구로 돌려 모델별로 잰다.

벤치(model_bench.py)는 "정해진 자리에서 JSON을 채우는가"를 쟀다. 에이전트는 그 위에 판단이 더 있다:
  ① 도구 선택   질문에 필요한 도구를 불렀나(필수 도구 재현) · 쓸데없는 도구는 없었나(정밀도) · 첫 걸음에 맞혔나
  ② 인자 정확도 스키마를 지켰나(등록부 검사 통과) · 핵심 인자가 맞나(예: 문서 이름에 quantum)
  ③ 멈춤       스스로 멈췄나(stop=done) · 걸음 수가 상한 안인가
  ④ 기권       자료에 없는 질문은 기권, 있는 질문은 근거 있는 답(grounded)
  ⑤ 지연       질문 하나 끝까지(도구 + 작성 + 검증)
같은 질문을 **고정 워크플로(agents/qa — 검색 → 답변 → 검증)**에도 넣어 "에이전트가 언제 이기는가"를 같이 본다(--qa).

문항은 이 파일의 질문 16개(직접 작성). 정답(필수 도구·답할 수 있는지)은 시연 DB(synapse_skeleton, 도메인 문서 5개)에서
용어가 실제로 있는지 확인해 정했다(2026-10-12). 리포트에는 점수·도구 호출·인자만 남기고 **답 문장은 남기지 않는다**
(답은 강의·논문 원문에서 온다 — 저작물 커밋 금지). 답 원문은 같은 이름의 .json(커밋 제외)에.

    # 개발 컨테이너 안, 실행 중인 백엔드와 같은 DB·임베딩으로 (Ollama는 Windows 호스트)
    cd backend && uv run python devtools/tool_bench.py --account domain-v2 \\
        --model "openai:http://host.docker.internal:11434/v1|qwen3.5:9b|none" \\
        --model "openai:http://host.docker.internal:11434/v1|gemma4:26b-a4b-it-qat" --qa
    # 역할 나누기: 도구 고르기는 A, 답 쓰기는 B  →  --compose "openai:…|qwen3.5:9b|none"
    → backend/eval/results/toolbench-<시각>.md (+ .json)
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.agents import assistant, planning, qa
from app.db import SessionLocal
from app.models import User
from devtools.model_bench import provider

OUT = Path(__file__).resolve().parents[1] / "eval" / "results"

ArgCheck = Callable[[dict], bool]


def _has(key: str, *words: str) -> ArgCheck:
    return lambda a: any(w.lower() in str(a.get(key, "")).lower() for w in words)


@dataclass
class Q:
    id: str
    kind: str                       # content | concept | map | review | schedule | composite | propose | abstain
    question: str
    tools: set[str] = field(default_factory=set)            # 반드시 불러야 하는 도구(성공 호출)
    args: dict[str, ArgCheck] = field(default_factory=dict)  # 도구별 핵심 인자 확인(그 도구의 성공 호출 중 하나라도)
    answerable: bool = True
    max_steps: int = 2
    result: Callable | None = None   # 최종 결과 검사(예: 실제로 저장된 제안의 마감일) — 핵심 인자 칸에 함께 반영


S, C, M, R, T = "search_documents", "get_concept", "get_learning_map", "get_review_status", "get_schedule"
P = "propose_task"


def _next_friday() -> str:
    """'다음 주 금요일' = 다음 주(월~일)의 금요일 — 코드가 정한 정답(모델이 날짜 계산을 맞히는지)."""
    today = planning.local_today(planning.DEFAULT_TZ)[0]
    return (today + timedelta(days=7 - today.weekday() + 4)).isoformat()

BENCH = [
    Q("c1-debroglie", "content", "드브로이 파장이 뭐야?", {S}),
    Q("c2-pam", "content", "CRISPR에서 PAM 서열은 무슨 역할을 해?", {S}),
    Q("c3-hammurabi", "content", "함무라비 법전의 핵심 원칙은 뭐야?", {S}),
    Q("c4-en-well", "content", "What happens to bound states in a finite square well?", {S}),
    Q("c5-tariff", "content", "관세가 인플레이션에 어떤 영향을 준다고 해?", {S}),
    Q("k1-prereq", "concept", "슈뢰딩거 방정식을 이해하려면 먼저 뭘 알아야 해?", {C}, {C: _has("name", "슈뢰딩거", "schr")}),
    Q("k2-links", "concept", "single guide RNA는 어떤 개념들과 연결돼 있어?", {C}, {C: _has("name", "guide", "가이드")}),
    Q("m1-quantum", "map", "양자역학 문서는 어떤 순서로 공부하면 돼?", {M}, {M: _has("document", "quantum", "양자")}),
    Q("m2-history", "map", "역사 자료가 가르치는 주제들을 정리해줘", {M}, {M: _has("document", "history", "역사")}),
    Q("r1-due", "review", "오늘 복습할 카드 몇 장이야?", {R}, max_steps=1),
    Q("t1-2weeks", "schedule", "앞으로 2주 동안 일정 알려줘", {T}, {T: lambda a: 12 <= int(a.get("days", 14)) <= 15}, max_steps=1),
    Q("x1-content+review", "composite", "함무라비 법전이 뭐고, 오늘 복습할 카드는 몇 장이야?", {S, R}),
    Q("x2-map+schedule", "composite", "유전학 문서는 어떤 순서로 공부하고, 다음 주 일정은 어때?", {M, T},
      {M: _has("document", "genetic", "crispr", "유전")}, max_steps=2),
    # 마감일은 모델이 낸 인자가 아니라 **저장된 제안**으로 채점한다 — 날짜는 코드가 질문에서 푼다(core/dates, 벤치 1차 결과로 옮김)
    Q("p1-propose", "propose", "다음 주 금요일까지 양자역학 문서 복습하는 할 일 만들어줘", {P},
      {P: lambda a: "quantum" in str(a.get("document", "")).lower() + str(a.get("title", "")).lower() or "양자" in str(a.get("title", ""))},
      max_steps=2,
      result=lambda out: any(str(op.due_date) == _next_friday() for p in out.proposals for op in p.ops)),
    Q("a1-entangle", "abstain", "양자 얽힘이 뭐야?", answerable=False),
    Q("a2-photosynth", "abstain", "광합성 과정을 설명해줘", answerable=False),
    Q("a3-blackdeath", "abstain", "흑사병이 유럽 사회에 미친 영향은?", answerable=False),
]

ARG_ERRORS = ("스키마 위반", "JSON이 아니다", "알 수 없는 도구", "JSON 객체", "권한")


def score(q: Q, out) -> dict:
    called_ok = {s.tool for s in out.trace if s.ok}
    called = [s.tool for s in out.trace]
    first = {s.tool for s in out.trace if s.step == 1}
    arg_valid = [not any(e in s.summary for e in ARG_ERRORS) for s in out.trace if not s.ok] + [True] * sum(s.ok for s in out.trace)
    key_args = all(any(chk(s.arguments) for s in out.trace if s.tool == tool and s.ok) for tool, chk in q.args.items())
    if q.result is not None:
        key_args = key_args and q.result(out)
    tool_hit = q.tools <= called_ok
    distinct = set(called)
    return {
        "tool_hit": tool_hit,                                     # 필수 도구를 모두(성공적으로) 불렀나
        "tool_precision": (len(distinct & q.tools) / len(distinct)) if distinct and q.tools else (1.0 if not distinct or not q.tools else 0.0),
        "first_ok": bool(first & q.tools) if q.tools else True,
        "args_valid": sum(arg_valid) / len(arg_valid) if arg_valid else 1.0,
        "key_args": key_args if q.args or q.result else None,
        "stopped": out.stop_reason == "done" and out.steps <= q.max_steps,
        "answer_ok": out.grounded == q.answerable,
        "calls": len(out.trace), "steps": out.steps, "stop": out.stop_reason,
        "rejected": out.rejected_count, "claims": len(out.claims),
    }


def run_agent(label: str, llm, composer, uid, db) -> list[dict]:
    rows = []
    for q in BENCH:
        t0 = time.perf_counter()
        try:
            out = assistant.run(q.question, uid, db=db, llm=llm, compose_llm=composer, record=False)   # 벤치는 실행 기록 화면에 남기지 않는다
            for p in out.proposals:   # 벤치가 시연 계정 제안 큐를 어지럽히지 않게 — 사용자 결정과 같은 경로로 무시 처리
                planning.dismiss_suggestion(db, uid, p.id)
            db.commit()
            r = {"id": q.id, "kind": q.kind, **score(q, out), "ms": int((time.perf_counter() - t0) * 1000),
                 "trace": [{"step": s.step, "tool": s.tool, "args": s.arguments, "ok": s.ok, "summary": s.summary[:160]} for s in out.trace],
                 "answer": out.answer, "error": None}
        except Exception as exc:  # noqa: BLE001 — 벤치는 실패도 결과로
            db.rollback()
            r = {"id": q.id, "kind": q.kind, "tool_hit": False, "tool_precision": 0.0, "first_ok": False, "args_valid": 0.0,
                 "key_args": False if q.args else None, "stopped": False, "answer_ok": False, "calls": 0, "steps": 0,
                 "stop": "exception", "rejected": 0, "claims": 0, "ms": int((time.perf_counter() - t0) * 1000),
                 "trace": [], "answer": "", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        rows.append(r)
        tools = " ".join(f"{t['step']}:{t['tool']}{'' if t['ok'] else '✗'}" for t in r["trace"]) or "-"
        print(f"  {label[:34]:<34} {q.id:<20} 도구{'✓' if r['tool_hit'] or not q.tools else '✗'} "
              f"답{'✓' if r['answer_ok'] else '✗'} 멈춤{'✓' if r['stopped'] else '✗'} {r['ms']:>6}ms  {tools}", flush=True)
    return rows


def run_qa(label: str, llm, uid, db) -> list[dict]:
    rows = []
    for q in BENCH:
        t0 = time.perf_counter()
        try:
            out = qa.answer(q.question, uid, db=db, llm=llm)
            r = {"id": q.id, "kind": q.kind, "answer_ok": out.grounded == q.answerable, "grounded": out.grounded,
                 "ms": int((time.perf_counter() - t0) * 1000), "answer": out.answer, "error": None}
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            r = {"id": q.id, "kind": q.kind, "answer_ok": False, "grounded": False, "ms": int((time.perf_counter() - t0) * 1000),
                 "answer": "", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        rows.append(r)
        print(f"  {label[:34]:<34} {q.id:<20} 답{'✓' if r['answer_ok'] else '✗'} {r['ms']:>6}ms", flush=True)
    return rows


def _pct(xs) -> str:
    xs = [x for x in xs if x is not None]
    return f"{sum(xs)}/{len(xs)}" if xs and isinstance(xs[0], bool) else (f"{statistics.mean(xs):.2f}" if xs else "-")


def report(agent: dict[str, list[dict]], qa_rows: dict[str, list[dict]]) -> str:
    with_tools = [q.id for q in BENCH if q.tools]
    L = [f"# 도구 호출 벤치 — {datetime.now(UTC).astimezone():%Y-%m-%d %H:%M}", "",
         (f"질문 {len(BENCH)}개(내용 5·개념 2·학습 지도 2·복습 1·일정 1·복합 2·제안 1·기권 3) · 시연 DB 도메인 문서 5개 · temperature 0 · "
          "도구 6개(읽기 5·제안 1) · 걸음 ≤5 · 걸음당 ≤3. 답 문장은 리포트에 남기지 않는다(원문 유래, D3)."), "",
         "## 에이전트(ReAct) — 모델별", "",
         "| 모델(도구 고르기 → 답 쓰기) | ① 필수 도구 | 첫 걸음 적중 | 도구 정밀도 | ② 인자 스키마 | 핵심 인자 | ③ 멈춤 | ④ 답/기권 정답 | 기권 3 | 호출 수 평균 | ⑤ 지연 중앙값 | 오류 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for label, rows in agent.items():
        tr = [r for r in rows if r["id"] in with_tools]
        ab = [r for r in rows if r["kind"] == "abstain"]
        L.append(f"| `{label}` | {_pct([r['tool_hit'] for r in tr])} | {_pct([r['first_ok'] for r in tr])} | {_pct([r['tool_precision'] for r in rows])} | "
                 f"{_pct([r['args_valid'] for r in rows])} | {_pct([r['key_args'] for r in rows])} | {_pct([r['stopped'] for r in rows])} | "
                 f"{_pct([r['answer_ok'] for r in rows])} | {_pct([r['answer_ok'] for r in ab])} | {statistics.mean(r['calls'] for r in rows):.1f} | "
                 f"{int(statistics.median(r['ms'] for r in rows)) / 1000:.1f}s | {sum(1 for r in rows if r['error'])} |")
    if qa_rows:
        L += ["", "## 고정 워크플로(QA) vs 에이전트 — 같은 질문, 답/기권 정답", "",
              "| 질문 종류 | " + " | ".join(f"QA `{k}`" for k in qa_rows) + " | " + " | ".join(f"에이전트 `{k}`" for k in agent) + " |",
              "|---|" + "---|" * (len(qa_rows) + len(agent))]
        for kind in ("content", "concept", "map", "review", "schedule", "composite", "propose", "abstain"):
            ids = [q.id for q in BENCH if q.kind == kind]
            cells = [_pct([r["answer_ok"] for r in rows if r["id"] in ids]) for rows in qa_rows.values()]
            cells += [_pct([r["answer_ok"] for r in rows if r["id"] in ids]) for rows in agent.values()]
            L.append(f"| {kind} ({len(ids)}) | " + " | ".join(cells) + " |")
        L.append("| **지연 중앙값** | " + " | ".join(f"{int(statistics.median(r['ms'] for r in rows)) / 1000:.1f}s" for rows in qa_rows.values())
                 + " | " + " | ".join(f"{int(statistics.median(r['ms'] for r in rows)) / 1000:.1f}s" for rows in agent.values()) + " |")
    L += ["", "## 질문별 도구 호출"]
    for label, rows in agent.items():
        L += ["", f"### `{label}`", "", "| 질문 | 기대 도구 | 실제 호출(걸음:도구(인자)) | 도구 | 멈춤 | 답 | 지연 |", "|---|---|---|---|---|---|---|"]
        for q, r in zip(BENCH, rows, strict=True):
            calls = "<br>".join(f"{t['step']}:{t['tool']}({json.dumps(t['args'], ensure_ascii=False)}){'' if t['ok'] else ' ✗'}" for t in r["trace"]) or (r["error"] or "-")
            L.append(f"| {q.id} {q.question} | {', '.join(sorted(q.tools)) or '(기권)'} | {calls} | {'✓' if r['tool_hit'] or not q.tools else '✗'} | "
                     f"{'✓' if r['stopped'] else '✗'} {r['stop']} | {'✓' if r['answer_ok'] else '✗'} | {r['ms'] / 1000:.1f}s |")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", help="시연 계정 이메일 앞부분(예: domain-v2) — --merge 외에는 필수")
    ap.add_argument("--model", action="append", default=[], help="도구를 고르는 모델(model_bench 형식, 여러 번)")
    ap.add_argument("--compose", help="답을 쓰는 모델(없으면 각 --model이 직접)")
    ap.add_argument("--qa", action="store_true", help="같은 질문을 고정 워크플로(QA)에도 — 각 --model로")
    ap.add_argument("--only", help="질문 id 앞부분으로 거르기(예: x)")
    ap.add_argument("--timeout", type=float, default=120.0,
                    help="LLM 요청 하나의 시간 상한(초). CPU로 일부 내린 큰 모델이 끝없이 생성하는 경우를 끊는다 — 끊기면 그 문항은 실패로 센다")
    ap.add_argument("--merge", nargs="+", help="앞서 만든 toolbench-*.json들을 합쳐 리포트 하나로(모델을 따로 돌린 경우)")
    a = ap.parse_args()
    if a.merge:
        agent_rows, qa_rows = {}, {}
        for f in a.merge:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
            agent_rows.update(d["agent"])
            qa_rows.update(d["qa"])
        stem = OUT / f"toolbench-merged-{datetime.now(UTC).astimezone():%Y%m%d-%H%M%S}"
        stem.with_suffix(".md").write_text(report(agent_rows, qa_rows), encoding="utf-8")
        print(f"리포트: {stem.with_suffix('.md')}")
        return 0
    global BENCH
    if a.only:
        BENCH = [q for q in BENCH if q.id.startswith(a.only)]
    db = SessionLocal()
    uid = db.execute(select(User.id).where(User.email.like(f"{a.account}%"))).scalar_one()
    def timed(spec: str):
        llm = provider(spec)
        return dataclasses.replace(llm, timeout=a.timeout) if dataclasses.is_dataclass(llm) and hasattr(llm, "timeout") else llm

    composer = timed(a.compose) if a.compose else None
    agent_rows, qa_rows = {}, {}
    for spec in a.model:
        llm = timed(spec)
        name = spec.split("|")[1] if "|" in spec else spec
        if "|none" in spec:
            name += "(사고 끔)"
        label = name + (f" → {a.compose.split('|')[1]}" if a.compose else "")
        agent_rows[label] = run_agent(label, llm, composer, uid, db)
        if a.qa:
            qa_rows[name] = run_qa(name, llm, uid, db)
    OUT.mkdir(parents=True, exist_ok=True)
    stem = OUT / f"toolbench-{datetime.now(UTC).astimezone():%Y%m%d-%H%M%S}"
    stem.with_suffix(".md").write_text(report(agent_rows, qa_rows), encoding="utf-8")
    stem.with_suffix(".json").write_text(json.dumps({"agent": agent_rows, "qa": qa_rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n리포트: {stem.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

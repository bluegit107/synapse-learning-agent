"""문서 처리 숫자(예전 대비 개선 효과) — llm_calls 기록만 읽어 쪽당 호출·토큰·비용·시간을 낸다. 과금 0.

    # 지금 방식: 자료 이름 일부(호출 기록에 source_id가 있다)
    DATABASE_URL=… .venv/bin/python devtools/processing_numbers.py --docs part2 part3
    # 옛 기록(source_id 열이 없던 때): 처리 시간 창과 그때 처리한 자료들의 쪽 수
    DATABASE_URL=… .venv/bin/python devtools/processing_numbers.py --window "2026-09-25 16:40" "2026-09-25 17:00" --all-docs

처리 단계 호출만 센다(질문·재정렬·개념 설명 열람·퀴즈 제외). 비용 열이 없던 기록은 토큰 × 지금 단가(core/cost)로 다시 셈한다.
시간 = 그 자료의 첫 처리 호출부터 마지막 호출까지(여러 자료를 함께 처리한 창이면 창 전체).
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from app.config import get_settings
from app.core.cost import call_cost
from app.db import SessionLocal

# 첫 화면(ready)까지 / 그 뒤 — DECISIONS 0054부터 카드·설명은 ready 뒤
FIRST = {"vision_page", "doc_profile", "concept_map", "concept_reduce", "skeleton_relations", "skeleton", "expressions",
         "decompose", "relate", "embed"}
AFTER = {"generate_card", "concept_cards", "concept_explain"}
SKIP = {"answer", "rerank", "assistant_step", "assistant_compose", "assistant_web_compose", "web_search", "quiz",
        "lecture_note", "course_info", "stt"}


def _rows(db, where: str, params: dict) -> list:
    cols = {c for (c,) in db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='llm_calls'"))}
    cost = "cost_usd" if "cost_usd" in cols else "NULL"
    return db.execute(text(f"SELECT purpose, model, prompt_tokens, completion_tokens, {cost} AS cost, created_at, latency_ms "
                           f"FROM llm_calls WHERE {where}"), params).all()


def summarize(rows, pages: int, label: str) -> dict:
    prices = get_settings().llm_prices()
    by: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0, 0.0])   # 호출, 입력, 출력, USD
    times = []
    for purpose, model, pt, ct, cost, at, _ms in rows:
        if purpose in SKIP:
            continue
        b = by[purpose]
        b[0] += 1
        b[1] += pt or 0
        b[2] += ct or 0
        b[3] += float(cost) if cost is not None else call_cost((pt or 0, ct or 0), model, prices)
        times.append(at)
    def part(keys):
        return [sum(by[k][i] for k in by if k in keys) for i in range(4)]
    first, after = part(FIRST), part(AFTER)
    llm_calls = sum(v[0] for k, v in by.items() if k != "embed")
    span = (max(times) - min(times)).total_seconds() if times else 0
    return {"label": label, "pages": pages, "llm_calls": llm_calls, "llm_calls_per_page": round(llm_calls / pages, 2),
            "out_tokens_per_page": round(sum(v[2] for v in by.values()) / pages), "usd": round(first[3] + after[3], 3),
            "usd_per_page": round((first[3] + after[3]) / pages, 4), "usd_first_screen": round(first[3], 3),
            "usd_after_ready": round(after[3], 3), "wall_s": round(span), "by_purpose": {k: [int(v[0]), round(v[3], 4)] for k, v in by.items()}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", nargs="*", help="자료 파일 이름 일부(호출 기록에 source_id가 있는 DB)")
    ap.add_argument("--window", nargs=2, metavar=("FROM", "TO"), help="옛 기록: 처리 시간 창")
    ap.add_argument("--all-docs", action="store_true", help="--window와 함께: 그 DB 자료 전체의 쪽 수로 나눈다")
    ap.add_argument("--before", help="--docs와 함께: 이 시각 전 호출만(나중의 재실행·설명 열람을 빼고 처음 처리만)")
    a = ap.parse_args()
    with SessionLocal() as db:
        out = []
        if a.window:
            pages = db.scalar(text("SELECT coalesce(sum(page_count),0) FROM source_documents")) if a.all_docs else 0
            out.append(summarize(_rows(db, "created_at BETWEEN :a AND :b", {"a": a.window[0], "b": a.window[1]}),
                                 max(1, pages), f"창 {a.window[0]} ~ {a.window[1]}"))
        for key in a.docs or []:
            src = db.execute(text("SELECT id, filename, page_count FROM source_documents WHERE filename ILIKE :k"),
                             {"k": f"%{key}%"}).all()
            if len(src) != 1:
                sys.exit(f"'{key}'에 맞는 자료가 {len(src)}개")
            sid, name, pages = src[0]
            where, params = "source_id = :s", {"s": sid}
            if a.before:
                where, params = where + " AND created_at < :t", {**params, "t": a.before}
            out.append(summarize(_rows(db, where, params), max(1, pages or 1), name))
    for r in out:
        print(f"\n## {r['label']} — {r['pages']}쪽")
        for k in ("llm_calls", "llm_calls_per_page", "out_tokens_per_page", "usd", "usd_per_page", "usd_first_screen",
                  "usd_after_ready", "wall_s"):
            print(f"  {k}: {r[k]}")
        print("  " + " · ".join(f"{p} {n}회 ${c}" for p, (n, c) in sorted(r["by_purpose"].items())))


if __name__ == "__main__":
    main()

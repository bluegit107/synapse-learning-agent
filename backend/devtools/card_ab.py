"""카드·설명 측정(DECISIONS 0054) — 처리 끝난 자료의 개념 지도 위에서 운영과 같은 코드로 카드(·설명)를 만들어 숫자로 본다.
DB에 쓰지 않는다(카드·설명·호출 기록 모두 메모리에만). 프롬프트·규칙을 바꾸기 전후를 같은 자료로 잴 때 쓴다.

    카드  agents/cards.draft_cards_for_concept(개념 1회 → core 2·support 1장) + 문서 단위 중복 거름(core/concept_cards)
    설명  --explain core|all|none — core/explain 프롬프트·검증 그대로(개념 패널의 쉬운 설명)

    cd backend && DATABASE_URL=postgresql+psycopg://…/synapse_ab .venv/bin/python devtools/card_ab.py part3 --llm mock
    cd backend && DATABASE_URL=… .venv/bin/python devtools/card_ab.py part2 part3 quantum --llm real --estimate   # 예상 비용(호출 없음)
    cd backend && DATABASE_URL=… .venv/bin/python devtools/card_ab.py … --llm real --yes                          # ⚠ 실제(과금)

결과: 화면에 표, backend/eval/results/card-ab-<시각>.json(카드·설명 표본 — 강의 발췌라 커밋하지 않는다, .gitignore)과 .md(숫자만).
2026-11-21 A/B(원자문서마다 vs 개념마다 vs 설명 묶음)의 결과는 docs/plans/concept-centric.md
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.agents import cards
from app.agents._shared import default_embedding_provider, default_llm_provider, llm_slot
from app.config import get_settings
from app.core import citation
from app.core import concept_cards as cc
from app.core import explain as explain_rules
from app.core.cost import DEFAULT_TOKENS, call_cost
from app.core.doc_profile import brief
from app.core.lang import detect_language
from app.core.llm import StructuredOutputError
from app.core.mock_llm import HeuristicMockLLMProvider
from app.core.providers import build_embedding_provider
from app.db import SessionLocal
from app.models import DocumentSkeleton, SourceDocument
from app.schemas import ConceptExplainGen

CHARS_PER_TOKEN = 3.2
RESULTS = Path(__file__).resolve().parents[1] / "eval" / "results"


@dataclass
class Call:
    kind: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    ok: bool = True


def find_source(db, key: str) -> SourceDocument:
    try:
        src = db.get(SourceDocument, UUID(key))
    except ValueError:
        src = None
    if src is None:
        rows = db.scalars(select(SourceDocument).join(DocumentSkeleton, DocumentSkeleton.source_id == SourceDocument.id)
                          .where(SourceDocument.filename.ilike(f"%{key}%"), DocumentSkeleton.mode == "concepts")).all()
        if len(rows) != 1:
            sys.exit(f"'{key}'에 맞는 처리된 자료가 {len(rows)}개 — 더 정확히: {[r.filename for r in rows]}")
        src = rows[0]
    return src


def explain_one(c: cc.ConceptIn, llm, embedder, ui_lang: str, profile: str) -> tuple[Call, list[dict], int]:
    """설명 1회 — agents/explain과 같은 프롬프트·검증(doc = 인용 검증, general = 번호·숫자 금지·최대 2문장)."""
    ev, _why = cc.pick_evidence(c)
    t = time.monotonic()
    try:
        with llm_slot():
            res = llm.structured(ConceptExplainGen, system=explain_rules.SYSTEM_PROMPT, user=explain_rules.build_prompt(
                c.name, c.definition or None, [explain_rules.Evidence(e.atomic_id, e.title, e.body) for e in ev], [],
                lang=ui_lang, brief=profile), check=lambda o: explain_rules.problem(o, len(ev)))
    except StructuredOutputError:
        return Call("explain", latency_ms=int((time.monotonic() - t) * 1000), ok=False), [], 0
    docs, general, dropped = explain_rules.tidy(res.parsed)
    claims = [citation.Claim(text, tuple(ev[r - 1].atomic_id for r in refs if 1 <= r <= len(ev))) for text, refs in docs]
    checked = citation.verify(claims, {e.atomic_id: e.body for e in ev}, similarity_fn=cards.make_similarity_fn(embedder),
                              lang_fn=detect_language)
    kept = [{"kind": "doc", "text": x.claim.text} for x in checked.claims if x.is_publishable and x.claim.source_ids]
    kept += [{"kind": "general", "text": g} for g in general]
    return (Call("explain", res.usage.prompt_tokens, res.usage.completion_tokens, int((time.monotonic() - t) * 1000)),
            kept, len(dropped) + sum(1 for x in checked.claims if not x.is_publishable))


def run(db, src, llm, embedder, pool, explain: str, ui_lang: str, model: str, mock: bool) -> tuple[dict, dict]:
    concepts = cards.concepts_for_source(db, src.id)
    if mock:   # mock 임베딩은 저장된 bge-m3 벡터와 공간이 다르다 — 원문 벡터를 쓰지 않고 새로 잰다
        for c in concepts:
            for e in c.evidence:
                e.dense = None
    lang, translate_to = cards.card_language(db, src.id)
    profile = brief(src.doc_profile)
    t0 = time.monotonic()
    drafts = list(pool.map(lambda c: cards.draft_cards_for_concept(c, llm, embedder, lang=lang, translate_to=translate_to,
                                                                    brief=profile), concepts))
    card_wall = time.monotonic() - t0
    calls, rows, answers, no_card = [], [], [], {}
    for d in drafts:
        if d.skipped:
            no_card[d.concept.name] = d.skipped
            continue
        res = d.result
        calls.append(Call("cards", res.usage.prompt_tokens if res else 0, res.usage.completion_tokens if res else 0,
                          d.latency_ms, res is not None))
        kept = 0
        for k, atom, ok in d.cards:
            dup = ok and cc.is_near_duplicate(k.answer, answers)
            if ok and not dup:
                answers.append(k.answer)
                kept += 1
            rows.append({"concept": d.concept.name, "page": atom.page, "type": k.type, "question": k.question,
                         "answer": k.answer, "verified": ok, "duplicate": dup})
        if not kept:
            no_card[d.concept.name] = "생성 실패" if res is None else "카드가 모두 검증 실패·중복"
    explained: dict[str, list[dict]] = {}
    dropped = 0
    t1 = time.monotonic()
    scope = [] if explain == "none" else [c for c in concepts if (explain == "all" or c.importance == "core")
                                          and not cc.pick_evidence(c)[1]]   # 근거가 얇은 개념은 설명도 부르지 않는다
    for c, (call, kept, drop) in zip(scope, pool.map(lambda c: explain_one(c, llm, embedder, ui_lang, profile), scope),
                                     strict=True):
        calls.append(call)
        explained[c.name] = kept
        dropped += drop
    explain_wall = time.monotonic() - t1
    prices = get_settings().llm_prices()
    by_kind = {k: [c for c in calls if c.kind == k] for k in ("cards", "explain")}
    usd = {k: round(call_cost((sum(c.prompt_tokens for c in v), sum(c.completion_tokens for c in v)), model, prices), 4)
           for k, v in by_kind.items()}
    core = {c.name for c in concepts if c.importance == "core"}
    covered = {r["concept"] for r in rows if r["verified"] and not r["duplicate"]}
    m = {
        "concepts": len(concepts), "core": len(core), "covered": len(covered), "core_covered": len(covered & core),
        "cards": len(rows), "verified": sum(r["verified"] for r in rows),
        "kept": sum(r["verified"] and not r["duplicate"] for r in rows), "duplicates": sum(r["duplicate"] for r in rows),
        "card_calls": len(by_kind["cards"]), "failed_calls": sum(not c.ok for c in calls),
        "max_completion": max((c.completion_tokens for c in calls), default=0),
        "usd_cards": usd["cards"], "usd_explain": usd["explain"], "wall_cards_s": round(card_wall, 1),
        "wall_explain_s": round(explain_wall, 1), "explained": len(explained),
        "explain_sentences": sum(len(v) for v in explained.values()), "explain_dropped": dropped,
        "no_card": dict(Counter(no_card.values())),
    }
    return m, {"cards": rows, "explained": explained, "calls": [asdict(c) for c in calls]}


def estimate(db, src, model: str, explain: str) -> dict:
    """호출 없이 예상 비용 — 카드는 프롬프트 길이로, 설명은 cost.DEFAULT_TOKENS의 실측 평균으로."""
    prices = get_settings().llm_prices()
    concepts = cards.concepts_for_source(db, src.id)
    lang, translate_to = cards.card_language(db, src.id)
    tin = n = 0
    for c in concepts:
        ev, why = cc.pick_evidence(c)
        if not why:
            tin += len(cc.CARDS_SYSTEM_PROMPT) + len(cc.build_cards_prompt(c, ev, lang=lang, translate_to=translate_to))
            n += 1
    out = DEFAULT_TOKENS["concept_cards"][1] * n
    ex = 0 if explain == "none" else sum(1 for c in concepts if explain == "all" or c.importance == "core")
    return {"card_calls": n, "usd_cards": round(call_cost((tin / CHARS_PER_TOKEN, out), model, prices), 4),
            "explain_calls": ex, "usd_explain": round(ex * call_cost(DEFAULT_TOKENS["concept_explain"], model, prices), 4)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("docs", nargs="+", help="자료 파일 이름 일부 또는 id")
    ap.add_argument("--explain", choices=("none", "core", "all"), default="all")
    ap.add_argument("--ui-lang", default="ko")
    ap.add_argument("--llm", choices=("mock", "real"), default="mock")
    ap.add_argument("--estimate", action="store_true", help="호출 없이 예상 비용만")
    ap.add_argument("--yes", action="store_true", help="--llm real일 때 실제로 부른다(과금)")
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()
    real = a.llm == "real"
    if real and not (a.yes or a.estimate):
        sys.exit("실제 모델은 과금된다 — 먼저 --estimate로 금액을 보고, 승인 뒤 --yes")
    llm = default_llm_provider("bulk") if real else HeuristicMockLLMProvider()
    model = getattr(llm, "model", "mock") if real else get_settings().llm_model_bulk
    embedder = default_embedding_provider() if real else build_embedding_provider("mock")
    report: dict = {"at": datetime.now(UTC).isoformat(), "llm": a.llm, "model": model, "explain": a.explain, "docs": {}}
    with SessionLocal() as db, ThreadPoolExecutor(max_workers=max(1, a.concurrency)) as pool:
        for key in a.docs:
            src = find_source(db, key)
            if a.estimate:
                print(f"{src.filename}: {estimate(db, src, model, a.explain)}")
                continue
            m, samples = run(db, src, llm, embedder, pool, a.explain, a.ui_lang, model, mock=not real)
            print(f"\n## {src.filename}\n" + "\n".join(f"  {k}: {v}" for k, v in m.items()))
            report["docs"][src.filename] = {"metrics": m, "samples": samples}
        db.rollback()   # 아무것도 쓰지 않는다
    if a.estimate:
        return
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"card-ab-{stamp}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    md = [f"# 카드·설명 측정 {stamp} — {a.llm} · {model} · 설명 {a.explain}", "",
          "| 자료 | 덮음 | core 덮음 | 남긴 카드/만든 | 중복 거름 | 카드 호출 | 최대 출력 토큰 | 카드 USD | 설명 USD | 카드 s | 설명 s |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, d in report["docs"].items():
        m = d["metrics"]
        md.append(f"| {name} | {m['covered']}/{m['concepts']} | {m['core_covered']}/{m['core']} | {m['kept']}/{m['cards']} | "
                  f"{m['duplicates']} | {m['card_calls']} | {m['max_completion']} | {m['usd_cards']} | {m['usd_explain']} | "
                  f"{m['wall_cards_s']} | {m['wall_explain_s']} |")
    (RESULTS / f"card-ab-{stamp}.md").write_text("\n".join(md) + "\n")
    print(f"\n→ {RESULTS / f'card-ab-{stamp}.md'} (숫자) · .json(표본, 커밋 금지)")


if __name__ == "__main__":
    main()

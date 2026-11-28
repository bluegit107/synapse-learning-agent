"""공부 방식별 카드 문항 방식 A/B(11-28) — 같은 개념으로 A(지금 규칙) · B(지금 규칙 + 공부 방식 안내)를 만들어 비교. DB에 쓰지 않는다.

지표(코드로 센다): 근거 대조 통과율 · 의도한 문항 꼴 비율(이해형 = 왜·어떻게·차이, 풀이형 = 조건·다음 단계·결과, 암기형 = 답이 용어인
'설명 → 용어' 카드가 개념마다 있나) · 객관식 비율 · 문서 안 답 중복. 결과는 숫자만 eval/results/cardmode-*.md에(카드 글은 남기지 않음).
실행: DATABASE_URL=…/synapse_ab .venv/bin/python devtools/card_mode_ab.py [--per-doc 8]
"""
from __future__ import annotations

import argparse
import re
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.agents._shared import default_embedding_provider, default_llm_provider
from app.agents.cards import card_language, concepts_for_source, draft_cards_for_concept
from app.config import get_settings
from app.core import concept_cards as cc
from app.core.cost import call_cost
from app.db import SessionLocal
from app.models import SourceDocument

DOCS = {   # 공부 방식마다 처리된 자료 하나(synapse_ab)
    "concept": "04_Model-based Recommender Systems_part2.pdf",
    "procedure": "quantum-schrodinger-1d.pdf",
    "memorize": "history-near-east-early-civilizations.pdf",
}
FORM = {
    "concept": re.compile(r"왜|어떻게|차이|다른|비교|이유|why|how|differ|compare|contrast|instead|rather than|advantage|purpose", re.IGNORECASE),
    "procedure": re.compile(r"다음 단계|결과|출력|구하|계산|조건|적용|언제|step|result|output|comput|calculat|condition|when|what happens|yield|value|appl|boundary|solve", re.IGNORECASE),
}


def is_term_answer(k, concept) -> bool:
    """'설명 → 용어' 카드 — 답에 개념 이름(또는 별칭)이 들어 있고 질문에는 없다."""
    names = [concept.name, *concept.aliases]
    low = lambda s: s.lower()
    return any(low(n) in low(k.answer) for n in names if n) and not any(low(n) in low(k.question) for n in names if n)


def run(per_doc: int, only: set[str] | None = None) -> str:
    db = SessionLocal()
    llm, emb = default_llm_provider("bulk"), default_embedding_provider()
    rows, t_start, spent = [], datetime.now(), 0.0
    prices = get_settings().llm_prices()
    for mode, fn in DOCS.items():
        # 같은 파일 이름이 여럿이면(다시 올린 것) 개념 지도가 있는 것
        src = next((d for d in db.scalars(select(SourceDocument).where(SourceDocument.filename == fn, SourceDocument.status == "ready"))
                    if concepts_for_source(db, d.id)), None)
        if src is None or (only and mode not in only):
            continue
        lang, _tr = card_language(db, src.id)
        concepts = sorted(concepts_for_source(db, src.id), key=lambda c: c.importance != "core")[:per_doc]
        for variant in ("A", "B"):
            brief = cc.mode_guide(mode) if variant == "B" else ""
            cards, ok, form, mcq, term_concepts, answers, dup, t0 = 0, 0, 0, 0, 0, [], 0, time.monotonic()
            for c in concepts:
                d = draft_cards_for_concept(c, llm, emb, lang=lang, translate_to=None, brief=brief)
                if d.skipped or d.error:
                    continue
                u = d.result.usage
                spent += call_cost((u.prompt_tokens or 0, u.completion_tokens or 0), getattr(llm, "model", ""), prices)
                has_term = False
                for k, _atom, passed in d.cards:
                    cards += 1
                    ok += passed
                    mcq += k.type == "mcq"
                    if mode in FORM:
                        form += bool(FORM[mode].search(k.question))
                    if is_term_answer(k, c):
                        has_term = True
                    dup += cc.is_near_duplicate(k.answer, answers)
                    answers.append(k.answer)
                term_concepts += has_term
            n = len(concepts)
            rows.append((mode, variant, n, cards, ok, form if mode in FORM else None, term_concepts, mcq, dup, time.monotonic() - t0))
            print(rows[-1], flush=True)
    lines = [f"# 공부 방식별 카드 문항 방식 A/B — {t_start:%Y-%m-%d %H:%M}", "",
             "A = 지금 카드 규칙, B = 지금 규칙 + 공부 방식 안내(core/concept_cards.MODE_CARD_GUIDE). 같은 개념·같은 모델. 카드 글은 남기지 않는다.", "",
             "| 공부 방식 | 판 | 개념 | 카드 | 근거 대조 통과 | 의도한 꼴(이해: 왜·어떻게·차이 / 풀이: 조건·단계·결과) | '설명→용어' 카드가 있는 개념 | 객관식 | 답 중복 | 시간 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for mode, v, n, cards, ok, form, term, mcq, dup, sec in rows:
        lines.append(f"| {mode} | {v} | {n} | {cards} | {ok}/{cards} | {'-' if form is None else f'{form}/{cards}'} | {term}/{n} | {mcq} | {dup} | {sec:.0f}s |")
    lines += ["", f"카드 생성 비용(정가, 토큰으로 계산): ${spent:.3f} — 검증 임베딩은 별도(아주 적음)"]
    out = Path(__file__).parents[1] / "eval" / "results" / f"cardmode-{t_start:%Y%m%d-%H%M}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-doc", type=int, default=8)
    ap.add_argument("--only", action="append", help="공부 방식 하나만(여러 번 가능)")
    a = ap.parse_args()
    print(run(a.per_doc, set(a.only) if a.only else None))

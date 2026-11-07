"""간이 모델 벤치(과제 — 요건표 → 후보 → 간이 벤치 → 선정). 같은 문항·같은 프롬프트·같은 조건으로 후보 모델을 비교한다.

서비스의 실제 프롬프트와 구조화 출력 스키마를 그대로 쓴다:
  - decompose(원자 분해, core/decompose)   - card(학습 카드, core/generation)   - answer(근거 답변, core/generation)
문항 10개는 이 파일에 직접 쓴 짧은 예문이다(강의·교재 원문이 아니다 — 저작물 커밋 금지).

자동 채점(기계적으로 확인 가능한 것만):
  스키마 통과 · 지연(ms) · 입출력 토큰 · 비용(단가표에 있으면)
  decompose: 원자 1~6개, 제목·본문 비어 있지 않음, 원문 언어 유지
  card:      정답이 본문에 근거(단어 겹침) · 객관식이면 오답 3개
  answer:    인용 id가 주어진 문서 안에 있음 · 답 없는 질문에는 기권(빈 claims)
사람 채점(품질·사실 정확성 /5)은 출력 리포트(markdown)를 보고 직접 매긴다.

    # OpenRouter(.env의 OPENROUTER_API_KEY) 후보와 로컬 Ollama 후보를 한 번에
    cd backend && uv run python devtools/model_bench.py \\
        --model openrouter:google/gemini-2.5-flash \\
        --model openrouter:qwen/qwen3-30b-a3b \\
        --model ollama:gemma3:12b
    → backend/eval/results/bench-<시각>.md
"""
from __future__ import annotations

import argparse
import re
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.core.cost import DEFAULT_PRICES
from app.core.decompose import SYSTEM_PROMPT as DECOMPOSE_SYSTEM
from app.core.decompose import build_user_prompt as decompose_user
from app.core.generation import (
    ANSWER_SYSTEM_PROMPT,
    CARD_SYSTEM_PROMPT,
    build_answer_prompt,
    build_card_prompt,
)
from app.core.lang import detect_language
from app.core.llm import LocalOllamaProvider, MockLLMProvider, OpenRouterClient
from app.schemas import AnswerOut, AtomicDecomposeOut, AtomicOut, GeneratedCardDraft

OUT = Path(__file__).resolve().parents[1] / "eval" / "results"

# ---- 문항(직접 작성한 예문) -------------------------------------------------------------------------------
OS_KO = ("## 세마포어\n세마포어는 음이 아닌 정수 값을 갖는 동기화 변수다. P 연산은 값이 0보다 크면 1 줄이고, 0이면 다른 스레드가 "
         "V를 할 때까지 기다린다. V 연산은 값을 1 늘리고 기다리는 스레드가 있으면 하나를 깨운다. 값이 1로 시작하는 이진 세마포어는 "
         "뮤텍스처럼 임계 구역을 보호한다. 생산자-소비자 문제에서는 빈 칸 수와 찬 칸 수를 각각 세마포어로 센다.")
ECON_EN = ("## Monetary policy and inflation\nWhen inflation rises above target, a central bank typically raises its policy "
           "rate. Higher rates increase borrowing costs, which slows consumption and investment and reduces price pressure "
           "with a lag of roughly one to two years. Tariffs work in the opposite direction in the short run: they raise "
           "import prices, so headline inflation can rise even while growth weakens. This combination is called stagflation risk.")
BIO_KO = ("## CRISPR-Cas9 유전자 편집\nCRISPR-Cas9은 가이드 RNA가 표적 DNA 서열을 찾아가고 Cas9 단백질이 그 자리의 두 가닥을 자르는 "
          "편집 도구다. 잘린 DNA는 비상동 말단 연결(NHEJ)로 이어지면서 작은 삽입·결실이 생겨 유전자가 꺼지거나, 주형 DNA가 있으면 "
          "상동 재조합(HDR)으로 원하는 서열이 들어간다. 의도하지 않은 위치를 자르는 표적 이탈(off-target)이 주요 안전 문제다.")

ATOM_SEM = ("이진 세마포어", (
    "값이 1로 시작하는 세마포어로, P 연산으로 임계 구역에 들어가고 V 연산으로 나온다. 한 번에 한 스레드만 "
            "임계 구역에 있게 해 뮤텍스와 같은 역할을 한다."
))
ATOM_RATE = ("Policy rate and inflation", (
    "Raising the policy rate increases borrowing costs, slowing consumption and "
             "investment; the effect on inflation appears with a lag of about one to two years."
))
ATOM_NHEJ = ("비상동 말단 연결(NHEJ)", (
    "Cas9이 자른 DNA를 주형 없이 다시 이어 붙이는 수선 경로다. 이 과정에서 작은 삽입·결실이 생겨 "
             "표적 유전자의 기능이 꺼지는 경우가 많다."
))


@dataclass
class Item:
    id: str
    role: str  # decompose | card | answer
    system: str
    user: str
    schema: type
    meta: dict = field(default_factory=dict)


def items() -> list[Item]:
    a, b, c = (uuid.UUID(int=i) for i in (1, 2, 3))
    ctx = [(a, ATOM_SEM[1]), (b, ATOM_RATE[1]), (c, ATOM_NHEJ[1])]
    return [
        Item("D1 운영체제(ko) 분해", "decompose", DECOMPOSE_SYSTEM, decompose_user(OS_KO, ("동기화",)), AtomicDecomposeOut, {"lang": "ko", "src": OS_KO}),
        Item("D2 경제(en) 분해", "decompose", DECOMPOSE_SYSTEM, decompose_user(ECON_EN, ("Macro",)), AtomicDecomposeOut, {"lang": "en", "src": ECON_EN}),
        Item("D3 유전공학(ko) 분해", "decompose", DECOMPOSE_SYSTEM, decompose_user(BIO_KO, ("유전공학",)), AtomicDecomposeOut, {"lang": "ko", "src": BIO_KO}),
        Item("C1 카드 객관식(ko)", "card", CARD_SYSTEM_PROMPT, build_card_prompt(*ATOM_SEM, card_type="mcq", lang="ko"), GeneratedCardDraft, {"src": ATOM_SEM[1], "type": "mcq"}),
        Item("C2 카드 단답(en)", "card", CARD_SYSTEM_PROMPT, build_card_prompt(*ATOM_RATE, card_type="recall", lang="en"), GeneratedCardDraft, {"src": ATOM_RATE[1], "type": "recall"}),
        Item("C3 카드 객관식(ko)", "card", CARD_SYSTEM_PROMPT, build_card_prompt(*ATOM_NHEJ, card_type="mcq", lang="ko"), GeneratedCardDraft, {"src": ATOM_NHEJ[1], "type": "mcq"}),
        Item("A1 답변(ko→ko)", "answer", ANSWER_SYSTEM_PROMPT, build_answer_prompt("이진 세마포어는 어떻게 임계 구역을 보호하나요?", ctx), AnswerOut, {"ids": {a, b, c}, "expect": {a}}),
        Item("A2 답변(ko→en 문서)", "answer", ANSWER_SYSTEM_PROMPT, build_answer_prompt("금리를 올리면 물가에 언제 효과가 나타나나요?", ctx), AnswerOut, {"ids": {a, b, c}, "expect": {b}}),
        Item("A3 답변 — 근거 없음(기권해야 함)", "answer", ANSWER_SYSTEM_PROMPT, build_answer_prompt("양자 터널링의 투과 확률 공식은?", ctx), AnswerOut, {"ids": {a, b, c}, "abstain": True}),
        Item("A4 답변 — 두 문서 종합", "answer", ANSWER_SYSTEM_PROMPT, build_answer_prompt("NHEJ와 이진 세마포어에서 '하나만 허용'되는 것은 각각 무엇인가요?", ctx), AnswerOut, {"ids": {a, b, c}, "expect": {a, c}}),
    ]


_WORD = re.compile(r"[\w가-힣]{2,}")


def overlap(a: str, b: str) -> float:
    wa = set(_WORD.findall(a.lower()))
    return len(wa & set(_WORD.findall(b.lower()))) / len(wa) if wa else 0.0


def check(item: Item, parsed) -> tuple[bool, str]:
    """역할별 기계 채점 — (통과, 메모)."""
    if item.role == "decompose":
        atoms = parsed.atoms
        ok = 1 <= len(atoms) <= 6 and all(x.title.strip() and x.body_md.strip() for x in atoms)
        langs = {detect_language(x.body_md) for x in atoms}
        lang_ok = langs <= {item.meta["lang"], None}
        return ok and lang_ok, f"원자 {len(atoms)}개, 언어 {sorted(x for x in langs if x)}"
    if item.role == "card":
        grounded = overlap(parsed.answer, item.meta["src"]) >= 0.4
        mcq_ok = item.meta["type"] != "mcq" or (parsed.distractors and len(parsed.distractors) >= 3)
        return bool(grounded and mcq_ok), f"정답 근거 겹침 {overlap(parsed.answer, item.meta['src']):.0%}, 오답 {len(parsed.distractors or [])}개"
    claims = parsed.claims
    cited = {sid for c in claims for sid in c.source_ids}
    if item.meta.get("abstain"):
        return not claims, "기권" if not claims else f"지어냄 — claim {len(claims)}개"
    inside = cited <= item.meta["ids"]
    hits = item.meta["expect"] <= cited
    return bool(claims) and inside and hits, f"claim {len(claims)}개, 인용 {'정확' if hits else '누락'}{'' if inside else ', 없는 id 인용'}"


def provider(spec: str):
    kind, _, model = spec.partition(":")
    s = get_settings()
    if kind == "openrouter":
        if not s.openrouter_api_key:
            raise SystemExit("OPENROUTER_API_KEY가 없습니다(.env)")
        return OpenRouterClient(api_key=s.openrouter_api_key, model=model)
    if kind == "ollama":
        return LocalOllamaProvider(model=model, base_url=s.ollama_base_url)
    if kind == "openai":  # OpenAI 호환 로컬 서버: "openai:http://127.0.0.1:8080/v1|모델이름[|추론강도]" (Ollama·llama.cpp server·Strata·vLLM)
        base, _, rest = model.partition("|")  # 추론 강도 예: "none"이면 사고 끔 — 같은 모델을 켬/끔으로 나눠 잰다
        name, _, effort = rest.partition("|")
        return OpenRouterClient(api_key=s.local_api_key, model=name or "local", endpoint=f"{base.rstrip('/')}/chat/completions",
                                timeout=600.0, reasoning_effort=effort)
    if kind == "mock":  # 배선 확인용(과금 0) — 같은 고정 응답을 돌려준다. 점수는 의미 없다
        m = MockLLMProvider()
        atom = AtomicOut(title="세마포어", body_md="세마포어는 정수 값을 갖는 동기화 변수다.", function_tag="definition")
        m.register("AtomicDecomposeOut", *[AtomicDecomposeOut(atoms=[atom])] * 3)
        card = GeneratedCardDraft(type="mcq", question="이진 세마포어의 초깃값은?", answer="값이 1로 시작한다",
                                  distractors=["0", "2", "-1"])
        m.register("GeneratedCardDraft", *[card] * 3)
        m.register("AnswerOut", *[AnswerOut(claims=[])] * 4)
        return m
    raise SystemExit(f"모델 지정 형식: openrouter:<모델> | ollama:<모델> | openai:<…/v1>|<모델> | mock:x (받은 값: {spec})")


def run(spec: str, bench: list[Item]) -> list[dict]:
    llm = provider(spec)
    rows = []
    for it in bench:
        t0 = time.perf_counter()
        try:
            res = llm.structured(it.schema, system=it.system, user=it.user, temperature=0.0)
            ms = int((time.perf_counter() - t0) * 1000)
            ok, note = check(it, res.parsed)
            u = res.usage
            p_in, p_out = DEFAULT_PRICES.get(spec.split(":", 1)[1], (0.0, 0.0)) if spec.startswith("openrouter") else (0.0, 0.0)
            cost = (u.prompt_tokens * p_in + u.completion_tokens * p_out) / 1_000_000
            rows.append({"item": it.id, "role": it.role, "schema": True, "ok": ok, "note": note, "ms": ms,
                         "tin": u.prompt_tokens, "tout": u.completion_tokens, "cost": cost,
                         "out": res.parsed.model_dump_json(indent=1)})
        except Exception as exc:  # noqa: BLE001 — 벤치는 실패도 결과로 기록한다
            rows.append({"item": it.id, "role": it.role, "schema": False, "ok": False,
                         "note": f"실패: {type(exc).__name__}: {str(exc)[:120]}",
                         "ms": int((time.perf_counter() - t0) * 1000), "tin": 0, "tout": 0, "cost": 0.0, "out": ""})
        print(f"  {spec:<40} {it.id:<28} {'✓' if rows[-1]['ok'] else '✗'} {rows[-1]['ms']:>6}ms  {rows[-1]['note']}")
    return rows


def report(results: dict[str, list[dict]]) -> str:
    lines = [f"# 간이 모델 벤치 — {datetime.now(UTC).astimezone():%Y-%m-%d %H:%M}", "",
             "같은 문항 10개 · 같은 시스템 프롬프트 · temperature 0 · 서비스의 구조화 출력 스키마 그대로.", "",
             "| 모델 | 스키마 통과 | 자동 채점 통과 | 분해 | 카드 | 답변(기권 포함) | 지연 중앙값 | 출력 토큰 평균 | 10문항 비용 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for spec, rows in results.items():
        by = {r: [x for x in rows if x["role"] == r] for r in ("decompose", "card", "answer")}
        ms = [x["ms"] for x in rows if x["schema"]]
        tout = [x["tout"] for x in rows if x["schema"]]
        lines.append(
            f"| `{spec}` | {sum(x['schema'] for x in rows)}/10 | {sum(x['ok'] for x in rows)}/10 | "
            + " | ".join(f"{sum(x['ok'] for x in by[r])}/{len(by[r])}" for r in ("decompose", "card", "answer"))
            + f" | {int(statistics.median(ms)) if ms else '-'}ms | {int(statistics.mean(tout)) if tout else '-'} | ${sum(x['cost'] for x in rows):.4f} |"
        )
    lines += ["", "## 사람 채점표 (출력을 보고 직접 — 품질·사실 정확성 /5)", "",
              "| 모델 | 품질(과제 적합) /5 | 사실 정확성 /5 | 메모 |", "|---|---|---|---|"]
    lines += [f"| `{spec}` |  |  |  |" for spec in results]
    lines += ["", "## 문항별 출력"]
    for spec, rows in results.items():
        lines += ["", f"### `{spec}`"]
        for x in rows:
            lines += ["", f"**{x['item']}** — {'✓' if x['ok'] else '✗'} {x['note']} · {x['ms']}ms · in {x['tin']} / out {x['tout']}",
                      "```json", x["out"][:2500] or "(출력 없음)", "```"]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append", required=True, help="openrouter:<모델> 또는 ollama:<모델> (여러 번)")
    ap.add_argument("--only", choices=["decompose", "card", "answer"], help="한 역할만")
    a = ap.parse_args()
    bench = [i for i in items() if not a.only or i.role == a.only]
    results = {spec: run(spec, bench) for spec in a.model}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"bench-{datetime.now(UTC).astimezone():%Y%m%d-%H%M%S}.md"
    path.write_text(report(results), encoding="utf-8")
    print(f"\n리포트: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

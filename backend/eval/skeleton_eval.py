"""정답 골격 대비 채점 — 순수 함수. 정답지는 backend/eval/review/gold/<문서>.json(git 밖).

지표
- 핵심 재현율: 정답 core 개념 중 예측 노드와 맞는 비율(목표 ≥ 0.8). 전체 재현율은 support 포함.
- 노드 정밀도: 예측 노드 중 정답 개념(core·support)과 맞는 비율(목표 ≥ 0.8).
- 잡음: 예측 노드 중 정답지의 not_concepts(빈도로 잘못 올라올 일반어)와 맞는 수.
- 중복률: 같은 정답 개념에 두 개 이상 붙은 예측 노드의 여분 비율(목표 < 5%).
이름 대조는 정규화(core.skeleton.norm) 일치 → 단어 집합 자카드 ≥ 0.6 → 긴 이름 포함 순. 사람이 보면 맞는데 놓치는
경우(번역어·다른 표현)는 있다 — 그래서 결과 표에 "안 맞은 예측"을 같이 남겨 사람이 확인한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.skeleton import appears, norm, spaced

_WORD = re.compile(r"[a-zà-ÿ0-9가-힣]{2,}")
_STOP = {"the", "of", "and", "in", "a", "an", "for", "to", "on", "with", "by", "its", "de", "la", "el", "los", "las"}


def _tokens(s: str) -> frozenset[str]:
    out = set()
    for w in _WORD.findall(s.lower()):
        if w in _STOP:
            continue
        out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return frozenset(out)


def same(a: str, b: str) -> bool:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = _tokens(a), _tokens(b)
    if ta and tb and len(ta & tb) / len(ta | tb) >= 0.6:
        return True
    (short, s_raw), (long_, l_raw) = sorted(((na, a), (nb, b)), key=lambda x: len(x[0]))
    return len(short) >= 8 and len(short) / len(long_) >= 0.5 and appears([s_raw], spaced(l_raw))


@dataclass(frozen=True)
class GoldConcept:
    id: str
    names: tuple[str, ...]
    core: bool


def gold_concepts(gold: dict) -> list[GoldConcept]:
    out = []
    for t in gold["topics"]:
        for c in t["concepts"]:
            out.append(GoldConcept(c["id"], (c["name"], c.get("name_ko", ""), *c.get("aliases", [])), c.get("importance") == "core"))
    return out


def match(names: list[str], golds: list[GoldConcept]) -> GoldConcept | None:
    for g in golds:
        if any(same(n, gn) for n in names for gn in g.names if gn):
            return g
    return None


def score(pred: list[list[str]], gold: dict, *, n_topics: int | None = None) -> dict:
    """pred = 예측 노드마다 [정식 이름, 별칭…]."""
    golds = gold_concepts(gold)
    noise_words = gold.get("not_concepts", [])
    hit: dict[str, int] = {}
    unmatched, noise = [], []
    for names in pred:
        g = match(names, golds)
        if g:
            hit[g.id] = hit.get(g.id, 0) + 1
        elif any(same(n, w) for n in names for w in noise_words):
            noise.append(names[0])
        else:
            unmatched.append(names[0])
    core = [g for g in golds if g.core]
    n = len(pred) or 1
    return {
        "nodes": len(pred),
        "core_recall": round(sum(1 for g in core if g.id in hit) / (len(core) or 1), 3),
        "all_recall": round(len(hit) / (len(golds) or 1), 3),
        "precision": round(sum(hit.values()) / n, 3),
        "noise": len(noise),
        "dup_rate": round(sum(v - 1 for v in hit.values()) / n, 3),
        "topics": n_topics,
        "missed_core": [g.names[0] for g in core if g.id not in hit],
        "unmatched": unmatched,
        "noise_nodes": noise,
    }


def score_relations(pred: list[tuple[list[str], list[str]]], gold: dict) -> dict:
    """관계 대조: 두 끝이 각각 같은 정답 개념에 맞고, 그 쌍이 정답 관계에 있으면 맞음(방향·유형은 보지 않는다 —
    "가르칠 가치가 있는 연결을 골랐는가"를 본다). 정답에 없는 관계가 틀렸다는 뜻은 아니다(정답 관계는 12~15개 표본)."""
    golds = gold_concepts(gold)
    gold_pairs = {frozenset((r["src"], r["dst"])) for r in gold.get("relations", [])}
    hit, unmatched = set(), []
    for s, t in pred:
        gs, gt = match(s, golds), match(t, golds)
        key = frozenset((gs.id, gt.id)) if gs and gt else None
        if key and key in gold_pairs:
            hit.add(key)
        else:
            unmatched.append(f"{s[0]} — {t[0]}")
    n = len(pred) or 1
    return {"edges": len(pred), "gold_precision": round(len(hit) / n, 3),
            "gold_recall": round(len(hit) / (len(gold_pairs) or 1), 3), "unmatched": unmatched}

"""문서 처리 품질 지표(2단계 품질 개선의 기준선) — 순수 함수. DB에서 꺼낸 골격·간선을 받아 숫자로 바꾼다(LLM 없음).

자료 하나(골격): 개념 수 · 정의 인용 검증 통과율 · 중요도 분포 · 선수 관계(REQUIRES)가 있는 개념 비율 · 단원 크기 · 버린 것의 이유별 수.
노트북(여러 자료): 개념 수 · 연결 없는 개념 · 자료를 넘는 간선 · 이름이 거의 같은 개념 쌍(다른 자료에서 따로 생긴 같은 개념 후보).
devtools/quality_report.py가 출력한다. 고치기 전후를 같은 숫자로 비교하는 것이 목적이다.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations

from app.core.skeleton import content_stems


@dataclass
class DocQuality:
    concepts: int
    definition_ok: int
    definition_failed: list[str]
    importance: dict[str, int]
    requires: int                  # 엄격 REQUIRES 간선 수
    with_prereq: int               # 선수 개념이 하나라도 있는 개념 수
    relations: int
    unit_sizes: list[int]
    dropped: dict[str, int] = field(default_factory=dict)   # 이유 → 수


def doc_quality(topics: list[dict], relations: list[dict], dropped: list) -> DocQuality:
    concepts = [c for t in topics for c in t.get("concepts", [])]
    ok = [c for c in concepts if c.get("definition_ok") or c.get("user_definition")]
    req = [r for r in relations if r.get("predicate") == "REQUIRES" and r.get("tier", "strict") == "strict"]
    reasons: Counter[str] = Counter()
    for d in dropped:
        reason = d[1] if isinstance(d, list | tuple) and len(d) > 1 else str(d)
        reasons[reason.split("(")[0].strip() if reason.startswith(("분량 상한", "연결 수 상한")) else reason] += 1
    return DocQuality(
        concepts=len(concepts),
        definition_ok=len(ok),
        definition_failed=[c["name"] for c in concepts if c not in ok],
        importance=dict(Counter(c.get("importance", "core") for c in concepts)),
        requires=len(req),
        with_prereq=len({r["source"] for r in req}),
        relations=len(relations),
        unit_sizes=[len(t.get("concepts", [])) for t in topics],
        dropped=dict(reasons.most_common()),
    )


@dataclass
class NotebookQuality:
    concepts: int
    isolated: list[str]
    cross_doc_edges: int
    near_duplicates: list[tuple[str, str]]


def near_duplicates(names_by_doc: dict[str, list[str]]) -> list[tuple[str, str]]:
    """다른 자료의 두 개념 이름이 핵심 단어(어간)로 같거나 한쪽이 다른 쪽을 품고 차이가 한 단어 이하면 같은 개념 후보.
    ("Skip-Gram" ↔ "Skip-gram model" — 'model'은 한 단어 차이). 같은 자료 안은 골격이 이미 합쳤다."""
    items = [(doc, n, content_stems(n)) for doc, ns in names_by_doc.items() for n in ns]
    out: list[tuple[str, str]] = []
    for (da, a, sa), (db, b, sb) in combinations(items, 2):
        if da == db or not sa or not sb or a == b:
            continue
        small, big = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
        if small <= big and len(big - small) <= 1:
            out.append((a, b))
    return out


def notebook_quality(entities: dict[str, set[str]], names: dict[str, str], edges: list[tuple[str, str]]) -> NotebookQuality:
    """entities: 개념 id → 나온 자료 id들 · names: 개념 id → 이름 · edges: 엄격 간선(양 끝 개념 id).
    연결 없는 개념 = 노트북 안 다른 개념과 엄격 간선이 하나도 없음. 자료를 넘는 간선 = 두 끝이 겹치는 자료가 없는 간선."""
    linked = {x for e in edges for x in e if e[0] in entities and e[1] in entities}
    cross = sum(1 for s, t in edges if s in entities and t in entities and not (entities[s] & entities[t]))
    by_doc: dict[str, list[str]] = {}
    for eid, docs in entities.items():
        if len(docs) == 1:   # 두 자료에 이미 같이 붙은 개념은 합쳐진 것이다
            by_doc.setdefault(next(iter(docs)), []).append(names[eid])
    return NotebookQuality(
        concepts=len(entities),
        isolated=sorted(names[e] for e in entities if e not in linked),
        cross_doc_edges=cross,
        near_duplicates=near_duplicates(by_doc),
    )

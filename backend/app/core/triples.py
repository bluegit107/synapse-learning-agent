"""관계 판정 프롬프트 — 승격 개념 쌍 배치(4단계). 스키마는 app/schemas.py의 RelationBatchOut.

이전 방식(원자문서 하나 → 개념·관계 전면 추출)을 대체한다. 지금은 코드가 이미 정한 것:
  - 판정할 쌍(같은 원자문서에 함께 나오는 승격 개념, core/relations.cooccurring_pairs)
  - 근거(그 쌍이 함께 나오는 원자문서들, [E번호])
  - 방향 가설(문서에서 먼저 소개된 A가 선행 → "B REQUIRES A")
LLM은 쌍마다 관계 종류와 방향을 **확인하거나 보정**만 한다. 번호로만 답하므로 목록 밖의 개념을 만들 수 없다.
"""
from __future__ import annotations

from app.core.relations import MAX_EVIDENCE_CHARS, Batch

SYSTEM_PROMPT = """당신은 학습 자료에서 이미 뽑힌 핵심 개념 쌍의 관계를 판정하는 도구입니다. 규칙:

1. 쌍마다 A와 B가 주어집니다. A는 문서에서 B보다 먼저 소개된 개념입니다. 기본 가설은 "B REQUIRES A"
   (B를 이해하려면 A를 먼저 알아야 한다)입니다. 근거 문서가 가설을 지지하면 그대로 두고, 아니면 보정하세요.
2. predicate는 다음 중 하나입니다. subject → object 방향의 의미:
   - REQUIRES: subject를 이해하려면 object가 먼저 필요하다(object가 선행 지식)
   - PART_OF: subject는 object의 일부·구성요소다
   - IS_A: subject는 object의 한 종류다(분류, "~의 일종")
   - SEQUENCE: 과정·단계·시간 순서에서 subject 다음에 object가 온다
   - USED_FOR: subject는 object를 위해(용도로) 쓰인다
   - CONTRADICTS: 서로 대조·상충한다(방향 없음)
   - RELATED_TO: 관련은 있지만 위 어느 것도 아니다(방향 없음)
   - NONE: 근거 문서가 둘의 관계를 뒷받침하지 않는다
3. subject는 "A" 또는 "B"입니다. 예: "B REQUIRES A"면 subject="B". "A PART_OF B"면 subject="A".
4. 근거 문서([E번호])에 명시되거나 직접 읽히는 관계만 판정하세요. 일반 상식으로 관계를 만들지 마세요.
   애매하면 RELATED_TO보다 NONE이 낫습니다. confidence(0~1)는 확신도입니다.
5. evidence에는 판정의 근거가 된 [E번호] 하나를 숫자로 쓰세요.
6. 모든 쌍에 답하세요(NONE 포함). pair 번호를 바꾸지 마세요.
"""


def build_user_prompt(batch: Batch, names: dict[str, str], texts: dict[int, tuple[str, str]]) -> str:
    """names: 개념 키 → 표시 이름. texts: 원자문서 index → (제목, 본문)."""
    ev_lines = []
    for i in batch.evidence:
        title, body = texts[i]
        snippet = body if len(body) <= MAX_EVIDENCE_CHARS else body[:MAX_EVIDENCE_CHARS] + " …"
        ev_lines.append(f"[E{i}] {title}\n{snippet}")
    pair_lines = [
        f"{n}. A={names[p.a]} | B={names[p.b]} | 근거: {', '.join(f'E{i}' for i in p.evidence)}"
        for n, p in enumerate(batch.pairs)
    ]
    return (
        "근거 문서:\n" + "\n\n".join(ev_lines)
        + "\n\n판정할 쌍(A가 먼저 소개됨, 기본 가설: B REQUIRES A):\n" + "\n".join(pair_lines)
        + "\n\n쌍마다 predicate·subject·confidence·evidence를 판정하세요."
    )

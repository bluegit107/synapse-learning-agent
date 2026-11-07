"""관계 판정 배치 프롬프트 — 순수 문자열 조립이라 네트워크·LLM 없이 검증한다."""
from app.core.relations import Batch, Pair
from app.core.triples import build_user_prompt


def _prompt():
    batch = Batch((Pair("process", "thread", (3, 7), 2),), (3, 7))
    return build_user_prompt(batch, {"process": "process", "thread": "thread"},
                             {3: ("Processes", "A process has threads."), 7: ("Threads", "x" * 2000)})


def test_prompt_lists_evidence_with_ids_and_truncates_long_bodies():
    p = _prompt()
    assert "[E3] Processes\nA process has threads." in p
    assert "[E7] Threads" in p and "x" * 2000 not in p and "…" in p


def test_prompt_numbers_pairs_and_states_order_hypothesis():
    p = _prompt()
    assert "0. A=process | B=thread | 근거: E3, E7" in p
    assert "B REQUIRES A" in p

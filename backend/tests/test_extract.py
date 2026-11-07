"""통계 1차 후보 추출(YAKE 방식, — KeyBERT 대체) — 임베딩 없이 결정적으로 돈다.

여기서는 "죽지 않는다/개수를 지킨다/빈 텍스트를 안전하게 처리한다/같은 입력 = 같은 출력"만 고정한다.
의미적 품질은 원자문서 간 빈도 게이트(test_structure_first)와 실문서 E2E가 본다.
"""
from app.core.extract import extract_keyword_candidates


def test_returns_at_most_top_n_candidates():
    text = "FSRS는 간격 반복 학습을 위한 스케줄링 알고리즘이다. 안정성과 난이도라는 두 변수로 기억을 모델링한다."
    out = extract_keyword_candidates(text, top_n=3)
    assert 0 < len(out) <= 3
    assert all(isinstance(p, str) for p in out)
    assert out == extract_keyword_candidates(text, top_n=3)   # 결정적


def test_empty_text_returns_empty_list():
    assert extract_keyword_candidates("") == []
    assert extract_keyword_candidates("   ") == []


def test_too_short_text_does_not_raise():
    # 후보를 못 뽑을 만큼 짧은 입력 — 예외 대신 빈 리스트여야 한다
    assert extract_keyword_candidates("a") == []


def test_entity_name_filter_drops_code_fragments_keeps_concepts():
    from app.core.extract import is_plausible_entity_name as ok
    for bad in ["x", ".", "i", "tid[0]", "&val", "n+m1+m2", "  ", "->"]:
        assert not ok(bad), bad
    for good in ["C", "P", "fork", "zombie process", "wait.h", "TCP/IP", "P(s) operation", "프로세스"]:
        assert ok(good), good

"""엔티티 리졸루션 후보 생성 — 순수 벡터 연산이라 네트워크·DB 없이 검증한다."""
import uuid

from app.core.resolve import EntityVector, cosine_similarity, find_merge_candidates

ID_A, ID_B, ID_C, ID_D = (uuid.uuid4() for _ in range(4))


def ev(entity_id, entity_type, vector) -> EntityVector:
    return EntityVector(entity_id=entity_id, entity_type=entity_type, vector=vector)


def test_cosine_similarity_identical_vectors_is_one():
    assert abs(cosine_similarity([1.0, 0.0], [1.0, 0.0]) - 1.0) < 1e-9


def test_cosine_similarity_orthogonal_is_zero():
    assert abs(cosine_similarity([1.0, 0.0], [0.0, 1.0])) < 1e-9


def test_cosine_similarity_zero_vector_is_safe():
    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_finds_candidate_above_threshold():
    new = [ev(ID_A, "concept", [1.0, 0.0])]
    pool = [ev(ID_A, "concept", [1.0, 0.0]), ev(ID_B, "concept", [0.99, 0.01])]
    out = find_merge_candidates(new, pool, threshold=0.9)
    assert len(out) == 1
    assert {out[0].entity_a, out[0].entity_b} == {ID_A, ID_B}
    assert out[0].similarity > 0.9


def test_below_threshold_is_excluded():
    new = [ev(ID_A, "concept", [1.0, 0.0])]
    pool = [ev(ID_A, "concept", [1.0, 0.0]), ev(ID_B, "concept", [0.0, 1.0])]
    assert find_merge_candidates(new, pool, threshold=0.85) == []


def test_different_entity_type_never_matches_even_if_identical_vector():
    new = [ev(ID_A, "concept", [1.0, 0.0])]
    pool = [ev(ID_A, "concept", [1.0, 0.0]), ev(ID_B, "person", [1.0, 0.0])]
    assert find_merge_candidates(new, pool, threshold=0.5) == []


def test_self_is_never_a_candidate():
    new = [ev(ID_A, "concept", [1.0, 0.0])]
    pool = [ev(ID_A, "concept", [1.0, 0.0])]
    assert find_merge_candidates(new, pool, threshold=0.5) == []


def test_new_vs_new_pair_counted_once():
    new = [ev(ID_A, "concept", [1.0, 0.0]), ev(ID_B, "concept", [1.0, 0.0])]
    out = find_merge_candidates(new, new, threshold=0.5)
    assert len(out) == 1


def test_unrelated_pool_entries_do_not_pollute_result():
    new = [ev(ID_A, "concept", [1.0, 0.0])]
    pool = [ev(ID_A, "concept", [1.0, 0.0]), ev(ID_C, "concept", [0.0, 1.0]), ev(ID_D, "concept", [-1.0, 0.0])]
    out = find_merge_candidates(new, pool, threshold=0.85)
    assert out == []

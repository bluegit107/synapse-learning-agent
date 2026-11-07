"""개념 검수 규칙(core/concept_review) — 순수 함수, DB 없음."""
import pytest

from app.core import concept_review as cr


def _topics():
    return cr.ensure_ids([
        {"title": "T0", "concepts": [
            {"name": "process", "aliases": [], "definition": "A running program.", "definition_ok": True, "evidence_atomic_ids": ["a"]},
            {"name": "x axis", "aliases": [], "definition": "", "definition_ok": False, "evidence_atomic_ids": ["b"]}]},
        {"title": "T1", "concepts": [
            {"name": "fork", "aliases": [], "definition": "Creates a child.", "definition_ok": False, "evidence_atomic_ids": ["c"]}]},
    ])


def _cid(topics, name):
    return next(c["cid"] for t in topics for c in t["concepts"] if c["name"] == name)


def test_ensure_ids_is_stable_and_does_not_mutate_input():
    raw = [{"title": "T", "concepts": [{"name": "a"}]}]
    once = cr.ensure_ids(raw)
    assert "cid" not in raw[0]["concepts"][0]
    assert cr.ensure_ids(once)[0]["concepts"][0]["cid"] == once[0]["concepts"][0]["cid"]


def test_untouched_skeleton_is_fully_adopted():
    s = cr.stats(_topics())
    assert (s.total_auto, s.kept, s.adoption) == (3, 3, 1.0)


def test_rename_updates_relations_and_keeps_old_name_as_alias():
    t = _topics()
    rel = [{"source": "fork", "predicate": "REQUIRES", "target": "process"}]
    t2, rel2, before, after = cr.edit(t, rel, _cid(t, "process"), "rename", name="process (OS)")
    assert (before, after) == ({"name": "process"}, {"name": "process (OS)"})
    assert rel2[0]["target"] == "process (OS)" and rel[0]["target"] == "process"   # 입력은 그대로
    c = t2[0]["concepts"][0]
    assert "process" in c["aliases"] and cr.changes(c, 0) == ["renamed"]


def test_rename_back_counts_as_kept():
    t = _topics()
    cid = _cid(t, "fork")
    t, r, *_ = cr.edit(t, [], cid, "rename", name="fork()")
    t, r, *_ = cr.edit(t, r, cid, "rename", name="fork")
    assert cr.stats(t).kept == 3


def test_rename_conflict_and_invalid():
    t = _topics()
    with pytest.raises(cr.ReviewError) as e:
        cr.edit(t, [], _cid(t, "fork"), "rename", name="Process")   # 정규화 키가 같다
    assert e.value.code == "conflict"
    with pytest.raises(cr.ReviewError) as e:
        cr.edit(t, [], _cid(t, "fork"), "rename", name="  ")
    assert e.value.code == "invalid"
    with pytest.raises(cr.ReviewError) as e:
        cr.edit(t, [], "nope", "confirm")
    assert e.value.code == "not_found"


def test_define_sets_user_definition_and_empty_reverts():
    t = _topics()
    cid = _cid(t, "fork")
    t2, _, before, after = cr.edit(t, [], cid, "define", definition="fork()는 부모를 복제해 자식 프로세스를 만든다.")
    assert before == {"definition": None}            # 모델 정의는 인용 검증 실패라 보이지 않았다
    assert after["definition"].startswith("fork()")
    assert cr.changes(t2[1]["concepts"][0], 1) == ["edited"]
    t3, _, _, after = cr.edit(t2, [], cid, "define", definition="")
    assert after == {"definition": None} and cr.changes(t3[1]["concepts"][0], 1) == []


def test_remove_restore_move_confirm_and_stats():
    t = _topics()
    t, _, _, _ = cr.edit(t, [], _cid(t, "x axis"), "remove")
    with pytest.raises(cr.ReviewError):
        cr.edit(t, [], _cid(t, "x axis"), "remove")
    t, _, before, after = cr.edit(t, [], _cid(t, "fork"), "move", topic=0)
    assert (before, after) == ({"topic": 1}, {"topic": 0}) and [c["name"] for c in t[0]["concepts"]][-1] == "fork"
    t, _, _, _ = cr.edit(t, [], _cid(t, "process"), "confirm")
    s = cr.stats(t)
    assert (s.total_auto, s.kept, s.removed, s.moved, s.confirmed, s.reviewed) == (3, 1, 1, 1, 1, 3)
    assert s.adoption == pytest.approx(1 / 3)
    t, _, _, _ = cr.edit(t, [], _cid(t, "x axis"), "restore")
    assert cr.stats(t).removed == 0


def test_add_requires_evidence_and_is_not_auto():
    t = _topics()
    with pytest.raises(cr.ReviewError) as e:
        cr.add(t, name="zombie", definition=None, topic=0, evidence_atomic_ids=[])
    assert e.value.code == "invalid"
    t2, cid, after = cr.add(t, name="zombie process", definition="종료됐지만 회수되지 않은 프로세스", topic=1,
                            evidence_atomic_ids=["c"])
    assert after["name"] == "zombie process" and cid
    s = cr.stats(t2)
    assert (s.total_auto, s.added, s.adoption) == (3, 1, 1.0)

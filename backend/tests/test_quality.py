"""문서 처리 품질 지표(app/core/quality) — 순수 함수, DB·LLM 없음."""
from app.core.quality import doc_quality, near_duplicates, notebook_quality


def test_doc_quality_counts_definitions_prereqs_units_and_drop_reasons():
    topics = [{"concepts": [{"name": "A", "definition_ok": True}, {"name": "B", "definition_ok": False}]},
              {"concepts": [{"name": "C", "user_definition": "직접 씀", "importance": "support"}]}]
    rels = [{"source": "C", "predicate": "REQUIRES", "target": "A"}, {"source": "C", "predicate": "REQUIRES", "target": "B"},
            {"source": "B", "predicate": "PART_OF", "target": "A"}]
    dropped = [["X", "분량 상한 15개(보조·근거 약한 것부터)"], ["Y", "문서에 이름이 없음"], ["Z", "분량 상한 15개(보조·근거 약한 것부터)"]]
    q = doc_quality(topics, rels, dropped)
    assert (q.concepts, q.definition_ok, q.definition_failed) == (3, 2, ["B"])
    assert q.importance == {"core": 2, "support": 1}
    assert (q.requires, q.with_prereq, q.relations, q.unit_sizes) == (2, 1, 3, [2, 1])
    assert q.dropped == {"분량 상한 15개": 2, "문서에 이름이 없음": 1}


def test_near_duplicates_only_across_documents():
    pairs = near_duplicates({"d1": ["Skip-Gram", "Word2Vec"], "d2": ["Skip-gram model", "Negative sampling"],
                             "d3": ["Word2Vec loss function with negative sampling"]})
    assert ("Skip-Gram", "Skip-gram model") in pairs
    assert all("loss function" not in a + b for a, b in pairs)   # 두 단어 이상 다르면 다른 개념


def test_notebook_quality_isolated_and_cross_document_edges():
    entities = {"a": {"d1"}, "b": {"d2"}, "c": {"d1", "d2"}, "e": {"d2"}}
    names = {"a": "A", "b": "B", "c": "C", "e": "E"}
    q = notebook_quality(entities, names, [("a", "b"), ("c", "a"), ("x", "e")])
    assert q.isolated == ["E"]            # 노트북 밖 개념(x)과의 간선은 세지 않는다
    assert q.cross_doc_edges == 1         # a–b만 자료를 넘는다(c는 두 자료에 다 있다)

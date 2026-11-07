"""원문 구간 원자문서: 본문은 언제나 원문의 연속 구간이다 — 재작성 없음."""
from app.core.spans import MAX_CHARS, TARGET_CHARS, function_tag, split_spans, terms

CHUNK = """### 프로세스
**프로세스**(Process)란 실행 중인 프로그램이다.

프로세스는 주소 공간을 가진다.

> 참고: 그림 3.1

### 스레드
**스레드**는 프로세스 안의 실행 흐름이다. 스레드끼리는 주소 공간을 공유한다.
"""


def test_every_atom_is_a_verbatim_slice_of_the_chunk():
    for atom, start, end in split_spans(CHUNK, ("운영체제",)):
        assert CHUNK[start:end] == atom.body_md


def test_headings_set_titles_and_short_paragraphs_join_under_one_heading():
    atoms = [a for a, _, _ in split_spans(CHUNK)]
    assert [a.title for a in atoms] == ["프로세스", "스레드"]
    assert "주소 공간을 가진다" in atoms[0].body_md and "###" not in atoms[0].body_md
    assert "참고" not in " ".join(a.body_md for a in atoms)          # 인용문만 있는 문단은 버린다


def test_terms_and_function_tags_are_rule_based():
    assert terms("**프로세스**(Process)란 실행 중인 프로그램이다. 운영체제(Operating System)") == ["프로세스", "Operating System"]
    assert function_tag("프로세스란 실행 중인 프로그램이다.") == "definition"
    assert function_tag("A semaphore is a counter.") == "definition"
    assert function_tag("두 방식의 차이를 본다") == "contrast"
    assert function_tag("그냥 문장") == "fact"


def test_long_paragraph_is_split_at_sentences_and_short_ones_are_kept_apart_by_headings():
    long = " ".join(f"문장 {i}은 페이지 교체 알고리즘의 한 가지 성질을 설명하는 꽤 긴 문장이다." for i in range(60))
    chunk = f"## 긴 절\n{long}\n"
    spans = split_spans(chunk)
    assert len(spans) > 1
    assert all(len(a.body_md) <= MAX_CHARS + 80 for a, _, _ in spans)
    assert all(chunk[s:e] == a.body_md for a, s, e in spans)
    assert "".join(a.body_md for a, _, _ in spans).replace(" ", "") == long.replace(" ", "")   # 잃는 글자 없음
    assert all(len(a.body_md) >= TARGET_CHARS for a, _, _ in spans[:-1])


def test_title_falls_back_to_heading_path_without_headings():
    (atom, _, _), = split_spans("그냥 본문 한 문단이다.", ("3장 메모리",))
    assert atom.title == "3장 메모리"

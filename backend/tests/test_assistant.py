"""학습 도우미 에이전트(agents/assistant) 통합 테스트 — 수집(도구 루프) → 작성 → 검증.

실제 Postgres가 있어야 돈다(검색 3채널·tool_calls 기록을 실제로 실행). 연결 실패 시 skip.
LLM은 MockLLMProvider(register_steps로 도구 호출 걸음을 재생), 임베딩은 결정적 가짜.
"""
import json
import uuid

import pytest

from app.agents import assistant
from app.core.llm import MockLLMProvider, ToolCall
from app.models import AtomicDocument, LLMCall, SourceDocument, ToolCallLog, User
from app.schemas import AssistantComposeClaim, AssistantComposeOut

BODY = "교착 상태는 상호 배제, 점유 대기, 비선점, 순환 대기의 네 조건이 모두 성립할 때 발생한다"


class FakeEmbedder:
    DIM = 1024

    def embed(self, texts):
        out = []
        for t in texts:
            v = [0.0] * self.DIM
            for tok in t.lower().split():
                v[hash(tok) % self.DIM] += 1.0
            n = sum(x * x for x in v) ** 0.5
            out.append([x / n for x in v] if n else v)
        return out

@pytest.fixture
def seeded(db):
    emb = FakeEmbedder()
    user = User(email=f"assistant-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    src = SourceDocument(user_id=user.id, filename="os-lecture.md", file_type="md",
                         content_hash=uuid.uuid4().hex, storage_path="/dev/null", status="ready")
    db.add(src)
    db.flush()
    atom = AtomicDocument(user_id=user.id, source_id=src.id, title="교착 상태 조건", body_md=BODY,
                          order_in_source=0, dense=emb.embed([BODY])[0])
    db.add(atom)
    db.commit()
    return user, atom, emb


def _search(q="교착 상태 조건", cid="c1"):
    return ToolCall(cid, "search_documents", json.dumps({"query": q}, ensure_ascii=False))


def _compose(*claims):
    return AssistantComposeOut(claims=[AssistantComposeClaim(text=t, refs=r) for t, r in claims])


def test_loop_searches_composes_and_verifies(db, seeded):
    user, atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search()], "충분하다")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"]), ("이건 지어낸 문장이다", ["S7"])))  # S7: 책에 없음 → 버림
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    assert out.grounded and out.answer == BODY
    assert out.claims[0].source_ids == [atom.id] and out.rejected_count == 1
    assert out.sources[0].id == atom.id
    assert out.steps == 1 and out.stop_reason == "done"
    assert [(t.tool, t.ok, t.ref) for t in out.trace] == [("search_documents", True, "S1")]
    # 두 번째 걸음의 대화에 도구 관찰이 들어갔다(system·user + assistant tool_calls + tool)
    assert llm.calls[1]["tool_step"] == 4
    logs = db.query(ToolCallLog).filter_by(user_id=user.id).all()
    assert len(logs) == 1 and logs[0].arguments == {"query": "교착 상태 조건"}
    rows = db.query(LLMCall).filter_by(user_id=user.id, agent="assistant").all()
    assert {"assistant_step", "assistant_compose"} <= {r.purpose for r in rows}
    assert {r.run_id for r in rows} == {out.run_id}   # 비용 계량(0.6): 걸음·작성·임베딩이 모두 이 실행에 묶인다


def test_bad_call_becomes_observation_and_model_recovers(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps(
        [ToolCall("c1", "search_documents", '{"query": ""}'), ToolCall("c2", "drop_tables", "{}")],
        [_search(cid="c3")],
        "끝",
    )
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    assert [(t.tool, t.ok) for t in out.trace] == [
        ("search_documents", False), ("drop_tables", False), ("search_documents", True)]
    assert "스키마 위반" in out.trace[0].summary and "알 수 없는 도구" in out.trace[1].summary
    assert out.grounded and out.steps == 2


def test_learning_record_claims_need_existing_tool_ref(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "get_review_status", "{}")], "끝")
    llm.register("AssistantComposeOut", _compose(
        ("오늘 복습할 카드는 0장입니다.", ["T1"]),
        ("근거 없는 문장", []),
        ("오늘 복습할 카드는 42장입니다.", ["T1"]),     # 관찰에 없는 수 → 버림
    ))
    out = assistant.run("오늘 뭐 복습해?", user.id, db=db, llm=llm, embedder=emb)
    assert out.grounded and out.claims[0].tool_refs == ["T1"] and out.claims[0].source_ids == []
    assert len(out.claims) == 1 and out.rejected_count == 2 and out.trace[0].ref == "T1"


def test_max_steps_and_per_step_cap(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    four = [_search(cid=f"c{i}") for i in range(4)]
    llm.register_steps(*([four] * 10))
    llm.register("AssistantComposeOut", AssistantComposeOut(outside="general", general=["일반 설명이다."]))
    out = assistant.run("q", user.id, db=db, llm=llm, embedder=emb)
    assert out.stop_reason == "max_steps" and out.steps == assistant.MAX_STEPS
    assert len(out.trace) == assistant.MAX_STEPS * assistant.MAX_CALLS_PER_STEP
    assert not out.grounded and out.outside == "general"     # 근거가 없으면 기권 대신 일반 설명 블록


def test_unknown_document_and_concept_are_tool_errors(db, seeded):
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "get_learning_map", '{"document": "없는문서"}'),
                        ToolCall("c2", "get_concept", '{"name": "없는개념"}')], "끝")
    out = assistant.run("q", user.id, db=db, llm=llm, embedder=emb)
    assert not out.grounded and "os-lecture.md" in out.trace[0].summary
    assert "찾지 못했다" in out.trace[1].summary
    assert len(llm.calls) == 3      # 근거가 없어도 작성 단계는 부른다 — 기권 대신 자료 밖 보충을 고르게


def test_provider_without_tool_calling_falls_back_to_one_search(db, seeded):
    user, _atom, emb = seeded
    inner = MockLLMProvider()
    inner.register("AssistantComposeOut", _compose((BODY, ["S1"])))

    class NoTools:
        model = "mock/no-tools"

        def structured(self, schema, **kw):
            return inner.structured(schema, **kw)

    out = assistant.run("교착 상태 조건", user.id, db=db, llm=NoTools(), embedder=emb)
    assert out.stop_reason == "fallback" and out.grounded


def test_tools_never_see_other_users_data(db, seeded):
    _user, _atom, emb = seeded
    other = User(email=f"assistant-other-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(other)
    db.commit()
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    out = assistant.run("교착 상태 조건은?", other.id, db=db, llm=llm, embedder=emb)
    assert out.trace[0].ok and out.trace[0].ref == "" and not out.grounded


# --- 쓰기 = 제안만(HITL·0040) -----------------------------------------------------------------------

def _propose(cid, **args):
    return ToolCall(cid, "propose_task", json.dumps(args, ensure_ascii=False))


def test_propose_task_goes_to_queue_and_only_approval_creates_task(db, seeded):
    from datetime import timedelta

    from app.agents import planning
    from app.models import PlanSuggestion, Task

    user, _atom, emb = seeded
    due = (planning.local_today(planning.DEFAULT_TZ)[0] + timedelta(days=3)).isoformat()
    llm = MockLLMProvider()
    llm.register_steps([_propose("c1", title="교착 상태 조건 복습", due_date=due, document="os-lecture")], "끝")
    llm.register("AssistantComposeOut", _compose(("할 일 '교착 상태 조건 복습'을 제안했습니다.", ["T1"])))
    out = assistant.run("교착 상태 복습 할 일 만들어줘", user.id, db=db, llm=llm, embedder=emb)

    assert db.query(Task).filter_by(user_id=user.id).count() == 0          # 에이전트는 직접 만들지 못한다
    assert len(out.proposals) == 1 and out.proposals[0].status == "pending"
    op = out.proposals[0].ops[0]
    assert op.title == "교착 상태 조건 복습" and op.due_date.isoformat() == due and op.source.name == "os-lecture.md"
    assert out.grounded and out.claims[0].tool_refs == ["T1"]
    assert db.get(PlanSuggestion, out.proposals[0].id).run_id is not None

    applied = planning.apply_suggestion(db, user.id, out.proposals[0].id)   # 사용자 승인
    db.commit()
    task = db.get(Task, applied.task_ids[0])
    assert task.origin == "agent" and task.suggestion_id == out.proposals[0].id and task.title == "교착 상태 조건 복습"
    with pytest.raises(planning.NotPending):
        planning.dismiss_suggestion(db, user.id, out.proposals[0].id)        # 한 번 결정한 제안은 다시 못 바꾼다


def test_propose_task_validates_dates_links_and_cap(db, seeded):
    from datetime import timedelta

    from app.agents import planning

    user, _atom, emb = seeded
    today = planning.local_today(planning.DEFAULT_TZ)[0]
    ok = (today + timedelta(days=1)).isoformat()
    llm = MockLLMProvider()
    llm.register_steps(
        [_propose("c1", title="a", due_date="언젠가"),
         _propose("c2", title="b", due_date=(today - timedelta(days=1)).isoformat()),
         _propose("c3", title="c", document="없는문서")],
        [_propose(f"d{i}", title=f"t{i}", due_date=ok) for i in range(3)],
        [_propose("e1", title="넷째", due_date=ok)],
        "끝",
    )
    llm.register("AssistantComposeOut", _compose())
    out = assistant.run("계획 짜줘", user.id, db=db, llm=llm, embedder=emb)
    s = [t.summary for t in out.trace]
    assert "해석하지 못했다" in s[0] and "오늘" in s[1] and "os-lecture.md" in s[2]
    assert [t.ok for t in out.trace[3:6]] == [True, True, True]
    assert not out.trace[6].ok and "3개까지" in out.trace[6].summary
    assert len(out.proposals) == 3


def test_dismiss_leaves_no_task(db, seeded):
    from datetime import timedelta

    from app.agents import planning
    from app.models import Task

    user, _atom, emb = seeded
    due = (planning.local_today(planning.DEFAULT_TZ)[0] + timedelta(days=2)).isoformat()
    llm = MockLLMProvider()
    llm.register_steps([_propose("c1", title="x", due_date=due)], "끝")
    llm.register("AssistantComposeOut", _compose())
    out = assistant.run("할 일 만들어줘", user.id, db=db, llm=llm, embedder=emb)
    assert not out.grounded and len(out.proposals) == 1                   # 답이 기권이어도 제안은 돌려준다
    assert planning.dismiss_suggestion(db, user.id, out.proposals[0].id).status == "dismissed"
    db.commit()
    assert db.query(Task).filter_by(user_id=user.id).count() == 0
    assert planning.list_suggestions(db, user.id) == []


def test_due_date_comes_from_users_words_not_models_arithmetic(db, seeded):
    """벤치에서 9b가 '다음 주 금요일'을 엉뚱한 날짜로 계산 → 질문에 날짜 표현이 있으면 코드가 푼 값이 우선."""
    from app.agents import planning
    from app.core.dates import resolve

    user, _atom, emb = seeded
    today = planning.local_today(planning.DEFAULT_TZ)[0]
    llm = MockLLMProvider()
    llm.register_steps([_propose("c1", title="복습", due_date="2099-01-01")], "끝")
    llm.register("AssistantComposeOut", _compose())
    out = assistant.run("다음 주 금요일까지 복습 할 일 만들어줘", user.id, db=db, llm=llm, embedder=emb)
    assert out.proposals[0].ops[0].due_date == resolve("다음 주 금요일", today)


def test_failing_tool_rolls_back_only_itself(db, seeded, monkeypatch):
    """도구 하나 = SAVEPOINT 하나. 같은 걸음에서 앞선 제안·기록은 남는다(예전: 세션 전체 rollback으로 사라짐)."""
    from datetime import timedelta

    from app.agents import planning
    from app.models import PlanSuggestion

    user, _atom, emb = seeded

    def boom(ctx, args):
        raise RuntimeError("tool bug")

    monkeypatch.setitem(assistant.RUNNERS, "get_concept", boom)
    due = (planning.local_today(planning.DEFAULT_TZ)[0] + timedelta(days=2)).isoformat()
    llm = MockLLMProvider()
    llm.register_steps([_propose("c1", title="남아야 함", due_date=due), ToolCall("c2", "get_concept", '{"name": "x"}')], "끝")
    llm.register("AssistantComposeOut", _compose())
    out = assistant.run("할 일 만들고 개념도 봐줘", user.id, db=db, llm=llm, embedder=emb)
    assert [t.ok for t in out.trace] == [True, False] and "도구 실행 오류" in out.trace[1].summary
    assert len(out.proposals) == 1 and db.get(PlanSuggestion, out.proposals[0].id) is not None
    assert db.query(ToolCallLog).filter_by(user_id=user.id).count() == 2
    assert db.query(LLMCall).filter_by(user_id=user.id, purpose="assistant_step").count() >= 1


def test_harness_nudges_once_when_task_request_ends_without_proposal(db, seeded):
    """종료 조건 검사: '할 일 만들어줘'인데 제안 없이 끝내려 하면 한 번 되묻는다. 아닌 질문은 그대로 끝난다."""
    from datetime import timedelta

    from app.agents import planning

    user, _atom, emb = seeded
    due = (planning.local_today(planning.DEFAULT_TZ)[0] + timedelta(days=2)).isoformat()
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "get_schedule", "{}")], "일정이 없네요", [_propose("c2", title="복습", due_date=due)], "끝")
    llm.register("AssistantComposeOut", _compose())
    out = assistant.run("복습 할 일 만들어줘", user.id, db=db, llm=llm, embedder=emb)
    assert [t.tool for t in out.trace] == ["get_schedule", "propose_task"] and len(out.proposals) == 1
    forced = [c for c in llm.calls if c.get("tool_choice") == "required"]
    assert len(forced) == 1 and forced[0]["tools"] == ["propose_task"]   # 되묻는 걸음은 제안 도구만, 호출 요구

    llm2 = MockLLMProvider()
    llm2.register_steps([ToolCall("c1", "get_schedule", "{}")], "끝", [_propose("c2", title="x", due_date=due)])
    llm2.register("AssistantComposeOut", _compose())
    out2 = assistant.run("앞으로 일정 알려줘", user.id, db=db, llm=llm2, embedder=emb)
    assert [t.tool for t in out2.trace] == ["get_schedule"] and not out2.proposals


def test_harness_fallback_proposes_when_agent_never_calls_the_tool(db, seeded):
    """되묻고 도구를 좁혀도 도구를 안 부르면 하네스가 구조화 출력으로 필드를 뽑아 같은 propose_task 경로로 제안한다."""
    from app.agents import planning
    from app.core.dates import resolve

    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "get_schedule", "{}")], "할 일은 없습니다", "할 일은 없습니다")
    llm.register("TaskDraftOut", assistant.TaskDraftOut(title="교착 상태 복습", due="다음 주 금요일", document="os-lecture.md"))
    llm.register("AssistantComposeOut", _compose())
    out = assistant.run("다음 주 금요일까지 교착 상태 복습하는 할 일 만들어줘", user.id, db=db, llm=llm, embedder=emb)
    assert out.trace[-1].tool == "propose_task" and out.trace[-1].ok and "하네스 대체" in out.trace[-1].summary
    op = out.proposals[0].ops[0]
    assert op.title == "교착 상태 복습" and op.source.name == "os-lecture.md"
    assert op.due_date == resolve("다음 주 금요일", planning.local_today(planning.DEFAULT_TZ)[0])


def test_claims_carry_confidence_and_sources_relocate_to_cited_line(db, seeded, monkeypatch, tmp_path):
    """ · — 문장마다 확신도(표시용), 근거의 원문 위치는 인용 문장이 가리키는 줄로 다시 찾는다(재처리 없음)."""
    from app.agents import source_anchor
    user, atom, emb = seeded
    pdf = tmp_path / "os.pdf"
    pdf.write_bytes(b"%PDF")
    src = db.get(SourceDocument, atom.source_id)
    src.file_type, src.storage_path = "pdf", str(pdf)
    atom.page_start, atom.page_end, atom.anchor_text = 3, 3, "Deadlock"   # 저장값: 슬라이드 제목
    db.commit()
    pages = ((3, "## Deadlock\n- Overview of the chapter"),
             (4, "## Conditions\n- 교착 상태는 상호 배제, 점유 대기, 비선점, 순환 대기의 네 조건이 모두 성립할 때 발생한다"))
    monkeypatch.setattr(source_anchor, "page_texts", lambda _p: pages)
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    assert out.grounded and out.claims[0].confidence == "high" and out.claims[0].support >= 0.99
    s = out.sources[0]
    assert s.page == 5 and s.anchor_text.startswith("교착 상태는 상호 배제") and s.page_end == 5


def test_relocation_failure_keeps_stored_anchor(db, seeded):
    user, atom, emb = seeded
    src = db.get(SourceDocument, atom.source_id)
    src.file_type, src.storage_path = "pdf", "/nonexistent/file.pdf"
    atom.page_start, atom.page_end, atom.anchor_text = 3, 4, "Deadlock"
    db.commit()
    llm = MockLLMProvider()
    llm.register_steps([_search()], "끝")
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out = assistant.run("교착 상태 조건은?", user.id, db=db, llm=llm, embedder=emb)
    s = out.sources[0]
    assert (s.page, s.anchor_text, s.page_end) == (4, "Deadlock", 5)


def test_model_without_tool_support_falls_back_to_search_workflow(db, seeded):
    """첫 걸음부터 도구 호출이 실패하면(도구 미지원 소형 모델 등) 기권 대신 고정 워크플로(검색 1회)로 내려간다."""
    from app.core.llm import StructuredOutputError

    user, atom, emb = seeded

    class NoToolSupport(MockLLMProvider):
        def tool_step(self, messages, tools, **kw):
            raise StructuredOutputError("llm 400: model does not support tools")

    llm = NoToolSupport()
    llm.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out = assistant.run("교착 상태 조건", user.id, db=db, llm=llm, embedder=emb)
    assert out.stop_reason == "fallback" and out.grounded and out.claims[0].source_ids == [atom.id]


def test_mixed_source_and_record_claim_checks_numbers_too(db, seeded):
    """자료(S)와 학습 기록(T)을 함께 인용한 문장도 숫자가 관찰·원문에 있어야 한다."""
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([_search(), ToolCall("c2", "get_review_status", "{}")], "끝")
    llm.register("AssistantComposeOut", _compose((BODY + " 오늘 복습은 0장입니다.", ["S1", "T1"]),
                                                 (BODY + " 오늘 복습은 77장입니다.", ["S1", "T1"])))
    out = assistant.run("교착 상태 조건과 오늘 복습량", user.id, db=db, llm=llm, embedder=emb)
    assert [c.text.endswith("0장입니다.") for c in out.claims] == [True] and out.rejected_count == 1


def test_record_only_step_skips_the_stop_step(db, seeded):
    """기록 도구만 부른 걸음은 '그만 부르기' 걸음 없이 작성으로 — 자료 검색이 섞이면 모델에게 다시 묻는다."""
    user, _atom, emb = seeded
    llm = MockLLMProvider()
    llm.register_steps([ToolCall("c1", "get_review_status", "{}")], [_search(cid="c2")])
    llm.register("AssistantComposeOut", _compose(("오늘 복습할 카드는 0장입니다.", ["T1"])))
    out = assistant.run("오늘 뭐 복습해?", user.id, db=db, llm=llm, embedder=emb)
    assert [t.tool for t in out.trace] == ["get_review_status"] and out.stop_reason == "done" and out.steps == 1
    assert out.llm_calls == 2   # 걸음 1 + 작성 1

    llm2 = MockLLMProvider()
    llm2.register_steps([_search(), ToolCall("c2", "get_review_status", "{}")], "끝")
    llm2.register("AssistantComposeOut", _compose((BODY, ["S1"])))
    out2 = assistant.run("교착 상태 조건과 오늘 복습량", user.id, db=db, llm=llm2, embedder=emb)
    assert out2.llm_calls == 3   # 검색이 섞인 걸음 뒤에는 모델이 끝을 정한다


def test_get_schedule_links_timetable_and_courses(db):
    """12-03 — 일정 도구가 시간표(오늘 수업·과목별 다음 수업)와 마일스톤·할 일의 과목 이름을 함께 돌려준다. course로 좁힌다."""
    import uuid as _uuid
    from datetime import timedelta
    from types import SimpleNamespace

    from app.agents import planning, timetable
    from app.models import Collection, User
    from app.schemas import ClassTimeIn, CourseIn, MilestoneIn, TaskIn

    user = User(email=f"sch-{_uuid.uuid4().hex[:8]}@example.com")
    db.add(user)
    db.flush()
    os_, ai = Collection(user_id=user.id, name="운영체제", position=0), Collection(user_id=user.id, name="AI 에이전트", position=1)
    db.add_all([os_, ai])
    db.commit()
    today = planning.local_today(planning.DEFAULT_TZ)[0]
    timetable.save_course(db, user.id, CourseIn(collection_id=os_.id, professor="김교수",
                                                times=[ClassTimeIn(weekday=today.weekday(), start="23:00", end="23:59", location="R201")]))
    timetable.save_course(db, user.id, CourseIn(collection_id=ai.id, times=[ClassTimeIn(weekday=(today.weekday() + 2) % 7, start="15:00", end="17:45")]))
    planning.create_milestone(db, user.id, MilestoneIn(title="중간고사", kind="exam", date=today + timedelta(days=5), collection_id=os_.id))
    planning.create_task(db, user.id, TaskIn(title="과제 1", due_date=today + timedelta(days=2), collection_id=ai.id))

    ctx = SimpleNamespace(db=db, user_id=user.id)
    out = assistant._get_schedule(ctx, assistant.ScheduleArgs()).payload
    assert [c["course"] for c in out["today_classes"]] == ["운영체제"] and out["today_classes"][0]["location"] == "R201"
    nxt = {c["course"]: c["next_class"] for c in out["courses"]}
    assert nxt["운영체제"]["date"] >= today.isoformat() and nxt["AI 에이전트"]["weekday"] in assistant.WEEKDAYS   # 23:59 넘어 돌면 다음 주
    assert out["milestones"][0]["course"] == "운영체제" and out["tasks"][0]["course"] == "AI 에이전트"

    only = assistant._get_schedule(ctx, assistant.ScheduleArgs(course="운영")).payload
    assert [c["course"] for c in only["courses"]] == ["운영체제"] and not only["tasks"] and len(only["milestones"]) == 1

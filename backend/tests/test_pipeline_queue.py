"""문서 처리 작업 큐 — 같은 문서가 동시에 두 번 처리되지 않아야 한다.

실측 회귀: 시간 기준 '멈춤' 판정이 큐에서 기다리던 정상 문서를 재처리해 원자문서·카드가 중복됐다.
"""
import threading
import uuid

from app.agents import pipeline


def test_same_document_is_not_queued_twice_while_active():
    started, release = threading.Event(), threading.Event()
    runs = []

    def slow(source_id):
        runs.append(source_id)
        started.set()
        release.wait(5)

    sid = uuid.uuid4()
    assert pipeline._submit(slow, sid) is True
    started.wait(5)
    assert pipeline.is_active(sid)
    assert pipeline._submit(slow, sid) is False   # 처리 중에는 다시 넣지 않는다
    release.set()
    for _ in range(100):
        if not pipeline.is_active(sid):
            break
        threading.Event().wait(0.02)
    assert not pipeline.is_active(sid)
    assert runs == [sid]
    assert pipeline._submit(lambda _s: None, sid) is True   # 끝난 뒤에는 다시 넣을 수 있다(수동 복구)

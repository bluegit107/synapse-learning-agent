from app.core.eta import DEFAULT_SEC, Speed, estimate

SPEED = Speed(sec=DEFAULT_SEC, concurrency=4)


def test_map_runs_alone_and_cards_are_not_waited_for():
    """카드는 'ready' 뒤에 만든다(DECISIONS 0054) — 남은 시간은 원문 나누기 + 개념 지도뿐."""
    e = estimate(chunks_total=10, chunks_done=0, map_done=False, speed=SPEED)
    # 원문 나누기 10×0.3/4 + 지도 10×6.0(차례로) = 0.75 + 60 = 60.75초
    assert e.fraction == 0 and e.eta_seconds == 61


def test_progress_is_time_weighted_and_done_means_zero():
    mid = estimate(chunks_total=10, chunks_done=10, map_done=False, speed=SPEED)
    assert 0 < mid.fraction < 0.02       # 원문 나누기(0.75초)만 끝남 / 전체 60.75초 — 지도가 가장 길다
    done = estimate(chunks_total=10, chunks_done=10, map_done=True, speed=SPEED)
    assert done.fraction == 1 and done.eta_seconds == 0


def test_no_chunks_no_estimate():
    assert estimate(chunks_total=0, chunks_done=0, map_done=False, speed=SPEED) is None


def test_map_progress_counts_finished_sections():
    """개념 지도 절이 끝날 때마다 진행이 오른다 — 절 반이면 지도 몫의 반."""
    half = estimate(chunks_total=10, chunks_done=10, map_done=False, speed=SPEED, map_fraction=0.5)
    assert half.eta_seconds == 30 and 0.49 < half.fraction < 0.52

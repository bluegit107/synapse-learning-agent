from app.core.eta import DEFAULT_SEC, Speed, estimate

SPEED = Speed(sec=DEFAULT_SEC, batches_per_chunk=0.5, cards_per_chunk=2.0, concurrency=4)


def test_before_promotion_uses_past_ratios_for_later_stages():
    e = estimate(chunks_total=10, chunks_done=0, batches_total=0, batches_done=0, cards_total=0, cards_done=0, speed=SPEED)
    # 10×7.4 + 5×7.0 + 20×3.6 = 181초, 동시 4개 → 45초
    assert e.fraction == 0 and e.eta_seconds == 45


def test_progress_is_time_weighted_and_done_means_zero():
    half = estimate(chunks_total=10, chunks_done=10, batches_total=5, batches_done=0, cards_total=20, cards_done=0, speed=SPEED)
    assert 0.35 < half.fraction < 0.45    # 분해(74초)만 끝남 / 전체 181초
    done = estimate(chunks_total=10, chunks_done=10, batches_total=5, batches_done=5, cards_total=20, cards_done=20, speed=SPEED)
    assert done.fraction == 1 and done.eta_seconds == 0


def test_no_chunks_no_estimate():
    assert estimate(chunks_total=0, chunks_done=0, batches_total=0, batches_done=0, cards_total=0, cards_done=0, speed=SPEED) is None

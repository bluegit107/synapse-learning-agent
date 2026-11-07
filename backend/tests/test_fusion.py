from app.core.fusion import reciprocal_rank_fusion


def test_item_in_both_channels_outranks_single_channel_leader():
    """RRF의 핵심 성질: 여러 채널에서 고르게 상위인 문서가 한 채널 1위보다 강하다."""
    dense = ["a", "b", "c"]
    sparse = ["b", "d", "e"]
    fused = dict(reciprocal_rank_fusion([dense, sparse]))
    assert fused["b"] > fused["a"]


def test_weights_applied():
    fused = dict(reciprocal_rank_fusion([["a"], ["b"]], weights=[1.0, 0.1]))
    assert fused["a"] > fused["b"]


def test_top_n_truncates():
    assert len(reciprocal_rank_fusion([["a", "b", "c"]], top_n=2)) == 2

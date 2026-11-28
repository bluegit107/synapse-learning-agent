"""평가 러너(eval/run.py)의 순수 부분 — 실행 기록의 탈락 문장 중 근거 문장의 것만 센다."""
from eval.run import claim_rejects


def test_claim_rejects_keep_document_claims_and_drop_general_and_web():
    rejected = [
        {"text": "a", "refs": ["S1"], "reason": "unsupported"},        # 근거 문장 — 인용 검증 탈락
        {"text": "b", "refs": ["S9"], "reason": "unknown_ref"},        # 책에 없는 번호
        {"text": "c", "refs": [], "reason": "no_ref"},                 # 번호 없는 근거 문장
        {"text": "d", "refs": ["T1"], "reason": "numbers_mismatch"},
        {"text": "e", "refs": [], "reason": "숫자를 쓴 일반 설명"},      # 자료 밖 일반 설명
        {"text": "f", "refs": ["W2"], "reason": "unsupported"},        # 웹 보충
    ]
    assert [r["text"] for r in claim_rejects(rejected)] == ["a", "b", "c", "d"]

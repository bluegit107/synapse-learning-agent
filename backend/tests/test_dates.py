"""상대 날짜 해석(core/dates) — 도구 호출 벤치에서 모델이 틀린 날짜 계산을 코드로 옮긴 것."""
from datetime import date

from app.core.dates import find_in_text, resolve

MON = date(2026, 10, 12)   # 월요일
SAT = date(2026, 10, 17)


def test_next_week_weekday_is_monday_based():
    assert resolve("다음 주 금요일", MON) == date(2026, 10, 23)      # 벤치 정답(9b 10/30·35B 10/16·표를 줘도 10/17)
    assert resolve("다음주 금요일까지", MON) == date(2026, 10, 23)
    assert resolve("다음 주 금요일", SAT) == date(2026, 10, 23)      # 주말에 말해도 같은 주
    assert resolve("이번 주 금요일", MON) == date(2026, 10, 16)
    assert resolve("다다음 주 월요일", MON) == date(2026, 10, 26)


def test_bare_weekday_is_nearest_upcoming():
    assert resolve("금요일", MON) == date(2026, 10, 16)
    assert resolve("월요일", MON) == MON
    assert resolve("수요일", SAT) == date(2026, 10, 21)


def test_relative_days_and_weeks():
    assert resolve("내일", MON) == date(2026, 10, 13)
    assert resolve("모레", MON) == date(2026, 10, 14)
    assert resolve("3일 후", MON) == date(2026, 10, 15)
    assert resolve("사흘 뒤", MON) == date(2026, 10, 15)
    assert resolve("2주 후", MON) == date(2026, 10, 26)
    assert resolve("이번 주말", MON) == date(2026, 10, 18)


def test_iso_and_unparseable():
    assert resolve("2026-11-02", MON) == date(2026, 11, 2)
    assert resolve("2026-13-40", MON) is None
    assert resolve("언젠가", MON) is None
    assert resolve("10월 말", MON) is None


def test_find_in_user_text():
    assert find_in_text("다음 주 금요일까지 양자역학 문서 복습하는 할 일 만들어줘", MON) == ("다음 주 금요일", date(2026, 10, 23))
    assert find_in_text("3일 후까지 정리", MON) == ("3일 후", date(2026, 10, 15))
    assert find_in_text("할 일 만들어줘", MON) is None

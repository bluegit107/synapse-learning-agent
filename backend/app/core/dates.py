"""상대 날짜 해석(결정적) — "다음 주 금요일", "3일 후", "내일" → 날짜.

도구 호출 벤치(2026-10-12): 같은 질문 "다음 주 금요일까지"에 9b는 10/30, 35B는 10/16, 날짜표를 줘도 9b는 10/17을 골랐다
(정답 10/23). 날짜 계산은 정답이 있는 계산이라 모델에 시키지 않는다 — 모델은 사용자가 말한 표현을 **그대로 옮기고**, 코드가 푼다.
주는 월~일. 요일만 말하면("금요일") 오늘 이후 가장 가까운 그 요일(오늘이 그 요일이면 오늘).
"""
from __future__ import annotations

import re
from datetime import date, timedelta

_WEEKDAY = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}
_DAYWORD = {"오늘": 0, "금일": 0, "내일": 1, "명일": 1, "모레": 2, "내일모레": 2, "글피": 3}
_WEEKWORD = {"이번": 0, "금주": 0, "이번주": 0, "다음": 1, "차주": 1, "다음주": 1, "다다음": 2, "다다음주": 2}
_DAYS_KO = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "이레": 7}
_WEEKS_KO = {"한": 1, "일": 1, "두": 2, "이": 2, "세": 3, "삼": 3, "네": 4, "사": 4}


def resolve(text: str, today: date) -> date | None:
    """해석 못 하면 None. ISO(YYYY-MM-DD)도 받는다."""
    s = re.sub(r"\s+", "", text.strip()).rstrip("까지에").replace("요일", "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return date.fromisoformat(s)
        except ValueError:
            return None
    if s in _DAYWORD:
        return today + timedelta(days=_DAYWORD[s])
    m = re.fullmatch(r"(\d+|하루|이틀|사흘|나흘|닷새|엿새|이레)일?(?:후|뒤)", s)
    if m:
        n = m.group(1)
        return today + timedelta(days=int(n) if n.isdigit() else _DAYS_KO[n])
    m = re.fullmatch(r"(\d+|한|일|두|이|세|삼|네|사)주(?:일)?(?:후|뒤)", s)
    if m:
        n = m.group(1)
        return today + timedelta(weeks=int(n) if n.isdigit() else _WEEKS_KO[n])
    m = re.fullmatch(r"(이번|금주|다음|차주|다다음)?주?([월화수목금토일])", s)
    if m:
        target = _WEEKDAY[m.group(2)]
        if m.group(1) is None:                     # "금요일" — 오늘 이후 가장 가까운 그 요일
            return today + timedelta(days=(target - today.weekday()) % 7)
        monday = today - timedelta(days=today.weekday())
        return monday + timedelta(days=7 * _WEEKWORD[m.group(1)] + target)
    if s in ("이번주말", "주말"):
        return today - timedelta(days=today.weekday()) + timedelta(days=6)
    if s == "다음주말":
        return today - timedelta(days=today.weekday()) + timedelta(days=13)
    return None


_IN_TEXT = re.compile(
    r"(?:다다음|다음|이번|금주|차주)\s*주\s*[월화수목금토일]요일"
    r"|(?:다음|이번)\s*주말"
    r"|\d+\s*(?:일|주)\s*(?:후|뒤)|(?:하루|이틀|사흘|나흘|닷새|엿새|이레)\s*(?:후|뒤)"
    r"|\d{4}-\d{2}-\d{2}"
    r"|내일모레|내일|모레|글피"
)


def find_in_text(text: str, today: date) -> tuple[str, date] | None:
    """사용자 문장에서 날짜 표현을 찾아 푼다(첫 번째 것). 없으면 None — 도구가 모델 값 대신 이걸 쓴다
    (벤치: 9b는 '표현을 그대로 넣으라'는 지시를 무시하고 2026-10-25를 계산해 넣었다)."""
    for m in _IN_TEXT.finditer(text):
        d = resolve(m.group(0), today)
        if d is not None:
            return m.group(0), d
    return None

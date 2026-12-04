"""수업 정보 뽑기 규칙(alembic 0026) — 순수 함수. 녹음 전사에서 과제·시험·공지·교수님 팁·일정 변경만 뽑는다(개념 설명은 뺀다).

긴 전사는 글자 수로 창을 나눠 차례로 부르고, 창마다 지금까지 있는 항목([C번호])을 함께 줘서 같은 과제의 추가 정보는 same_as로
그 항목을 고치게 한다(개념 지도 맵-리듀스와 같은 방식). 근거 말(quote)은 그 조각 앞뒤 말에 있어야 한다(lecture.quote_in).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.core.guard import DATA_RULE
from app.schemas import CourseItemsOut

WINDOW_CHARS = 12_000
MAX_EXISTING = 30
KINDS = ("assignment", "exam", "notice", "tip", "schedule")
KIND_LABEL = {"assignment": "과제", "exam": "시험", "notice": "공지", "tip": "교수님 팁", "schedule": "일정 변경"}

SYSTEM_PROMPT = (
    "너는 수업 조교다. 아래는 강의 녹음 전사 조각([번호] 말)이다. 개념 설명은 빼고, 학생이 챙겨야 할 수업 운영 정보만 뽑는다.\n"
    "- kind: assignment(과제 — 내용·제출·마감·도구 제한·제공 자료), exam(시험 — 날짜·범위·형식), notice(공지 — 휴강·보강·장소·자료 배포),\n"
    "  tip(교수님이 '시험에 나온다·중요하다·자주 틀린다·꼭 해 봐라'라고 강조한 것 — 무엇이 중요한지만, 개념 설명은 쓰지 않는다),\n"
    "  schedule(진도·일정 변경 — 다음 시간에 할 것 등).\n"
    "- title: 짧게(예: '영화 추천 신경망 과제'). detail: 1~2문장, 들은 내용만. due: 마감·날짜 표현을 들은 그대로(없으면 비움, 계산하지 않음).\n"
    "- quote: 근거가 된 말을 전사 그대로 짧게(번역·요약하지 않음). seg: 그 말이 있는 조각 번호.\n"
    "- 아래 '이미 있는 항목'과 같은 것(같은 과제의 추가 정보·변경)이면 same_as에 그 C번호를 쓰고 detail에는 합친 최신 내용을 쓴다.\n"
    "- 해당하는 말이 없으면 items를 비운다. 들은 적 없는 내용을 지어내지 않는다. 한국어로 쓴다(quote는 원문 언어 그대로)."
)


@dataclass(frozen=True)
class Seg:
    seq: int
    text: str


@dataclass(frozen=True)
class Known:
    ref: str          # C1, C2 …
    kind: str
    title: str
    detail: str


def windows(segs: Sequence[Seg], limit: int = WINDOW_CHARS) -> list[list[Seg]]:
    out: list[list[Seg]] = []
    cur: list[Seg] = []
    size = 0
    for s in segs:
        if cur and size + len(s.text) > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(s)
        size += len(s.text) + 8
    if cur:
        out.append(cur)
    return out


def build_prompt(notebook: str, said_on: str, window: Sequence[Seg], known: Sequence[Known]) -> str:
    have = "\n".join(f"[{k.ref}] ({KIND_LABEL.get(k.kind, k.kind)}) {k.title} — {k.detail}" for k in known[-MAX_EXISTING:]) or "(없음)"
    body = "\n".join(f"[{s.seq}] {s.text}" for s in window)
    return f"노트북: {notebook} · 수업 날: {said_on}\n\n## 이미 있는 항목\n{have}\n\n## 전사\n{body}\n\n수업 정보를 JSON으로 쓰세요."


def near_text(window: Sequence[Seg], seq: int) -> str:
    """근거 검사 범위 — 그 조각과 앞뒤 한 조각(전사 조각 경계에서 말이 잘린다)."""
    idx = {s.seq: i for i, s in enumerate(window)}
    i = idx.get(seq)
    if i is None:
        return ""
    return " ".join(s.text for s in window[max(0, i - 1): i + 2])


def item_problem(it, window: Sequence[Seg], known: Sequence[Known], quote_ok) -> str | None:
    seqs = {s.seq for s in window}
    if it.seg not in seqs:
        return "seg는 전사에 있는 조각 번호여야 한다."
    if not it.title.strip() or not it.quote.strip():
        return "title·quote를 비우지 마라."
    if not quote_ok(it.quote, near_text(window, it.seg)):
        return f"quote는 [{it.seg}] 조각의 말을 거의 그대로 써라."
    return None


def problem(out: CourseItemsOut, window: Sequence[Seg], known: Sequence[Known], quote_ok) -> str | None:
    """구조화 출력 검사 — 항목이 **모두** 틀렸을 때만 다시 쓰게 한다. 일부만 틀리면 받고 그 항목만 버린다(keep):
    창 하나를 통째로 버리면 맞게 뽑은 과제까지 잃었다(실측: 4창 중 2창이 항목 하나 때문에 사라짐). quote_ok = lecture.quote_in."""
    if not out.items:
        return None
    issues = [item_problem(it, window, known, quote_ok) for it in out.items]
    if all(issues):
        return f"1번 항목: {issues[0]}"
    return None


def keep(out: CourseItemsOut, window: Sequence[Seg], known: Sequence[Known], quote_ok) -> list:
    """검사를 통과한 항목만. 없는 C번호를 가리킨 same_as는 지운다(새 항목 — 제목 대조가 같은 것을 다시 잡는다)."""
    refs = {k.ref for k in known}
    kept = []
    for it in out.items:
        if item_problem(it, window, known, quote_ok):
            continue
        if it.same_as and it.same_as.strip("[] ") not in refs:
            it = it.model_copy(update={"same_as": ""})
        kept.append(it)
    return kept


def _grams(s: str) -> set[str]:
    t = "".join(ch for ch in s.lower() if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def similar(a: str, b: str, threshold: float = 0.6) -> bool:
    """제목이 거의 같은가 — 모델이 same_as를 빠뜨려도 같은 과제를 두 번 만들지 않게."""
    ga, gb = _grams(a), _grams(b)
    return bool(ga and gb) and len(ga & gb) / min(len(ga), len(gb)) >= threshold


QUOTE_CHARS = 200
DETAIL_CHARS = 600


def clip_quote(q: str) -> str:
    """근거 말은 짧게 — 영어 강의 전사는 문장 경계가 없어 모델이 한 단락을 통째로 옮겼다(실측). 낱말 경계에서 자른다."""
    t = " ".join(q.split())
    if len(t) <= QUOTE_CHARS:
        return t
    cut = t[:QUOTE_CHARS]
    return (cut[: cut.rfind(" ")] if " " in cut else cut) + "…"


def merge_detail(old: str, new: str) -> str:
    """같은 항목이 다시 언급될 때 — 새 내용이 옛 내용을 거의 담으면 새 것, 아니면 이어 붙인다.
    모델에게 '합친 최신 내용'을 부탁했지만 마지막 말만 써서 앞선 세부(슬라이드·데이터셋·스켈레톤)를 잃었다(실측)."""
    old, new = old.strip(), new.strip()
    if not old or not new:
        return new or old
    go, gn = _grams(old), _grams(new)
    if go and len(go & gn) / len(go) >= 0.6:
        return new[:DETAIL_CHARS]
    return f"{old} {new}"[:DETAIL_CHARS]

# 믿을 수 없는 글 속 지시는 데이터(core/guard, 12-04)
SYSTEM_PROMPT = SYSTEM_PROMPT + DATA_RULE

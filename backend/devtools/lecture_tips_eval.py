"""수업 실시간 메모 품질 평가 — 전사 글을 앱의 '자동 메모' 규칙으로 재생하고, 규칙이 메모를 띄우는 때마다
실제 bulk 모델로 메모를 만든다. ⚠ 과금(소액: 메모 1개 ≈ 1~2천 토큰).

재는 것: 단서에 걸린 조각 수(옛 규칙·새 규칙), 실제로 메모가 뜨는 시각(같은 쪽 2분·시간당 상한 적용), 근거 말 검사 통과,
지연·토큰. 메모 내용의 좋고 나쁨은 사람이 본다 — 메모와 근거 말은 .json(커밋 제외: 강의 글)으로만 남기고 .md에는 수치만.
단서 규칙은 frontend/src/lib/lecture-assist.ts의 CUES를 그대로 옮긴 것(바꾸면 둘 다).

    cd backend && uv run python devtools/lecture_tips_eval.py ../storage/domain/transcripts/<파일>.txt [--dry]
    → backend/eval/results/lecture-tips-<시각>.md (+ .json)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents._shared import default_llm_provider
from app.agents.lecture import (
    CUES,
    NOTE_CONTEXT_SEGMENTS,
    NOTE_SYSTEM_PROMPT,
    note_problem,
    note_prompt,
    parse_transcript,
)
from app.core.llm import StructuredOutputError
from app.schemas import LectureNoteOut

ROOT = Path(__file__).resolve().parents[1]

# 규칙 — 'exam'이 'example'에 걸렸다(평가에서 발견)
OLD_CUES = re.compile(r"시험|중요|꼭\s*(?:기억|알아|나와)|핵심|주의|헷갈|자주\s*틀|외워|기억하세요|exam|important|key point", re.IGNORECASE)
PER_PAGE_MS = 120_000
PER_HOUR = 12


def triggers(segs, cues) -> list[int]:
    """앱 규칙대로 메모가 뜨는 조각 번호. 쪽을 모르는 전사라 한 쪽으로 친다(= 2분에 한 번). 펜 미룸은 재지 않는다."""
    out, last, times = [], -10**12, []
    for i, (t0, t1, text, _p) in enumerate(segs):
        if not cues.search(text):
            continue
        if t1 - last < PER_PAGE_MS or sum(t1 - t < 3_600_000 for t in times) >= PER_HOUR:
            continue
        out.append(i)
        last = t1
        times.append(t1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("transcript")
    ap.add_argument("--title", default="강의 자료")
    ap.add_argument("--dry", action="store_true", help="모델을 부르지 않고 규칙만")
    a = ap.parse_args()
    segs = parse_transcript(Path(a.transcript).read_text())
    old_hits = sum(bool(OLD_CUES.search(s[2])) for s in segs)
    new_hits = sum(bool(CUES.search(s[2])) for s in segs)
    old_fire, fire = triggers(segs, OLD_CUES), triggers(segs, CUES)
    llm = None if a.dry else default_llm_provider("bulk")
    rows, raw = [], []
    for i in fire:
        # 앱처럼 단서 다음 조각까지 듣고 부른다(설명은 단서 뒤에 온다 — 실측)
        j = min(i + 1, len(segs) - 1)
        ctx = segs[max(0, j - NOTE_CONTEXT_SEGMENTS + 1): j + 1]
        heard = " ".join(s[2] for s in ctx)
        cue = CUES.search(segs[i][2])[0]
        row = {"seg": i, "t": segs[j][1] // 1000, "cue": cue}
        if llm:
            user = note_prompt(a.title, "?", heard, segs[i][2])
            t0 = time.monotonic()
            try:
                res = llm.structured(LectureNoteOut, system=NOTE_SYSTEM_PROMPT, user=user,
                                     check=lambda o, h=heard: note_problem(o, h))
                row |= {"ok": True, "attempts": res.attempts, "ms": int((time.monotonic() - t0) * 1000),
                        "tokens": res.usage.prompt_tokens + res.usage.completion_tokens,
                        "note_len": len(res.parsed.note)}
                raw.append({**row, "note": res.parsed.note, "quote": res.parsed.quote, "heard_tail": heard[-600:]})
            except StructuredOutputError as exc:
                row |= {"ok": False, "ms": int((time.monotonic() - t0) * 1000), "error": str(exc)[:200]}
                raw.append(row)
        rows.append(row)
        print(f"{row['t'] // 60:>3}:{row['t'] % 60:02d} [{cue}] " + (raw[-1].get("note", row.get("error", "")) if llm else ""), flush=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    out_dir = ROOT / "eval/results"
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = segs[-1][1] // 60000 if segs else 0
    md = [f"# 수업 실시간 메모 평가 {stamp}", "",
          f"- 전사 {len(segs)}조각 · {dur}분 · 모델 {getattr(llm, 'model', '(dry)')}",
          f"- 단서 걸린 조각: 옛 규칙 {old_hits} → 새 규칙 {new_hits} · 메모 뜨는 때: 옛 {len(old_fire)} → 새 {len(fire)}",
          f"- 근거 검사 통과 {sum(r.get('ok', False) for r in rows)}/{len(rows)}" if llm else "- (dry)", "",
          "| 시각 | 단서 | 통과 | 시도 | 지연(ms) | 토큰 | 메모 글자 |", "|---|---|---|---|---|---|---|"]
    md += [f"| {r['t'] // 60}:{r['t'] % 60:02d} | {r['cue']} | {r.get('ok', '-')} | {r.get('attempts', '-')} | {r.get('ms', '-')} | "
           f"{r.get('tokens', '-')} | {r.get('note_len', '-')} |" for r in rows]
    (out_dir / f"lecture-tips-{stamp}.md").write_text("\n".join(md) + "\n")
    (out_dir / f"lecture-tips-{stamp}.json").write_text(json.dumps({"rows": rows, "raw": raw}, ensure_ascii=False, indent=1))
    print("\n".join(md[:5]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

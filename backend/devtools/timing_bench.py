"""생성 시간 비교(Synapse 쪽, 11-28) — 브라우저와 같은 HTTP 흐름으로 한 자료의 '눌러서 나오기까지' 시간을 잰다. NotebookLM 쪽은
개발자가 같은 PDF로 스톱워치. 과금 호출을 한다(승인 뒤). MOCK 백엔드에는 실행을 거부한다.

잰다: 업로드 → 처리 확인 대기 → 첫 화면(ready: 커리큘럼·개념 지도) → 카드까지(enrich done) · 퀴즈 10문항 · 학습 가이드·브리핑·
인포그래픽·오디오 개요·영상 개요 · 모의고사 10문항. 각 비용은 llm_calls 합(정가). 결과는 숫자만 eval/results/timing-*.md.

사용: 실제 모델 백엔드를 따로 띄운 뒤(운영 8000/3001과 다른 포트·DB)
    .venv/bin/python devtools/timing_bench.py --api http://127.0.0.1:8106 --pdf "/path/lecture.pdf"
"""
from __future__ import annotations

import argparse
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

PASSWORD = "timing-bench-password-1"
STUDIO = ["guide", "briefing", "infographic", "audio", "video"]
LABEL = {"guide": "학습 가이드", "briefing": "브리핑", "infographic": "인포그래픽", "audio": "오디오 개요", "video": "영상 개요"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--timeout-min", type=int, default=40)
    a = ap.parse_args()
    pdf = Path(a.pdf)
    c = httpx.Client(base_url=a.api, timeout=300)
    deps = c.get("/health/deps").json()
    if deps.get("mode") == "mock":
        print("❌ MOCK 백엔드입니다 — 실제 시간이 아닙니다.", file=sys.stderr)
        return 1
    email = f"timing-{uuid.uuid4().hex[:8]}@example.com"
    tok = c.post("/auth/register", json={"email": email, "password": PASSWORD}).raise_for_status().json()["access_token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    ver = c.get("/auth/consents").json()[0]["required_version"]
    c.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": ver}).raise_for_status()
    col = c.post("/collections", json={"name": "시간 비교"}).raise_for_status().json()

    rows: list[tuple[str, float, str]] = []
    t0 = time.monotonic()
    sid = c.post("/documents", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")}).raise_for_status().json()["source_id"]
    c.put(f"/documents/{sid}/collection", json={"collection_id": col["id"]}).raise_for_status()
    t_ready = t_cards = None
    deadline = time.monotonic() + a.timeout_min * 60
    while time.monotonic() < deadline:
        d = next(x for x in c.get("/documents").json() if x["id"] == sid)
        if d["status"] == "awaiting_confirmation":
            c.post(f"/documents/{sid}/confirm", json={}).raise_for_status()   # 사람이 '처리'를 바로 누른 것으로
        if d["status"] == "failed":
            print("❌ 처리 실패:", d.get("error"), file=sys.stderr)
            return 1
        if d["status"] == "ready" and t_ready is None:
            t_ready = time.monotonic() - t0
            print(f"첫 화면(ready) {t_ready:.0f}s", flush=True)
        if t_ready is not None and (d.get("progress") or {}).get("enrich") in ("done", "stopped"):
            t_cards = time.monotonic() - t0
            print(f"카드까지 {t_cards:.0f}s", flush=True)
            break
        time.sleep(2)
    if t_ready is None:
        print("❌ 시간 안에 끝나지 않음", file=sys.stderr)
        return 1
    pages = d.get("page_count")
    rows.append(("자료 처리 → 첫 화면(커리큘럼·개념 지도 = 마인드맵)", t_ready, ""))
    if t_cards:
        rows.append(("자료 처리 → 카드(플래시카드)까지", t_cards, ""))

    def timed(label: str, fn) -> None:
        s = time.monotonic()
        try:
            fn().raise_for_status()
            rows.append((label, time.monotonic() - s, ""))
        except httpx.HTTPError as exc:
            rows.append((label, time.monotonic() - s, f"실패 {exc}"[:60]))
        print(rows[-1], flush=True)

    timed("퀴즈 10문항", lambda: c.post("/quizzes", json={"collection_id": col["id"], "n": 10, "focus": "all"}))
    for k in STUDIO:
        timed(LABEL[k], lambda k=k: c.post("/studio", json={"collection_id": col["id"], "kind": k}))
    timed("모의고사 10문항", lambda: c.post("/mock-exams", data={"collection_id": col["id"], "n": "10"}))

    usage = c.get("/usage", params={"days": 1}).json()
    spent = usage.get("cost_usd", 0.0)
    when = datetime.now()
    lines = [f"# 생성 시간 — Synapse 쪽({when:%Y-%m-%d %H:%M})", "",
             f"자료: {pdf.name} · {pages}쪽 · 실제 모델(OpenRouter) · HTTP로 눌러서 나오기까지(브라우저와 같은 흐름). 처리 확인은 바로 누른 것으로.", "",
             "| 무엇 | 시간 | 비고 |", "|---|---|---|"]
    lines += [f"| {lbl} | {sec:.0f}초 ({sec / 60:.1f}분) | {note} |" for lbl, sec, note in rows]
    lines += ["", f"이 계정의 오늘 비용(정가): ${spent}", "NotebookLM 쪽은 docs/talks/timing-protocol.md의 표에 운영자가 잰 값."]
    out = Path(__file__).parents[1] / "eval" / "results" / f"timing-{when:%Y%m%d-%H%M}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

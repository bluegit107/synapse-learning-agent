"""생성 시간 비교(Synapse 쪽, 11-28) — 브라우저와 같은 HTTP 흐름으로 한 자료의 '눌러서 나오기까지' 시간을 잰다. NotebookLM 쪽은
개발자가 같은 PDF로 스톱워치. 과금 호출을 한다(승인 뒤). MOCK 백엔드에는 실행을 거부한다.

잰다: 업로드 → 처리 확인 대기 → 첫 화면(ready: 커리큘럼·개념 지도) → 카드까지(enrich done) · 퀴즈 10문항 · 학습 가이드·브리핑·
인포그래픽·오디오 개요·영상 개요 · 모의고사 10문항. 각 비용은 llm_calls 합(정가). 결과는 숫자만 eval/results/timing-*.md.

사용: 실제 모델 백엔드를 따로 띄운 뒤(운영 8000/3001과 다른 포트·DB)
    .venv/bin/python devtools/timing_bench.py --api http://127.0.0.1:8000 --pdf a.pdf b.pdf …   (11-30: 여러 PDF를 한 노트북에)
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
STUDIO = ["guide", "briefing", "infographic", "slides", "audio", "video"]
LABEL = {"guide": "학습 가이드", "briefing": "브리핑", "infographic": "인포그래픽", "slides": "슬라이드", "audio": "오디오 개요",
         "video": "영상 개요"}


def _studio_note(d: dict) -> str:
    """품질 비교용 — 분량·대조에서 빠진 수·길이·장 수·내려받기 형식."""
    lines = sum(len(s["lines"]) for s in d.get("sections") or [])
    parts = [f"{lines}줄", f"대조 탈락 {d.get('dropped', 0)}"]
    if d.get("slide_count"):
        parts.append(f"{d['slide_count']}장")
    if d.get("audio_seconds"):
        parts.append(f"음성 {d['audio_seconds'] / 60:.1f}분")
    if d.get("assets"):
        parts.append("·".join(a.split(".")[1].upper() for a in d["assets"]))
    return ", ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--pdf", required=True, nargs="+", help="PDF 하나 이상 — 한 노트북에 모두 올린다(NotebookLM과 같은 조건)")
    ap.add_argument("--timeout-min", type=int, default=60)
    a = ap.parse_args()
    pdfs = [Path(p) for p in a.pdf]
    c = httpx.Client(base_url=a.api, timeout=900)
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

    rows: list[tuple[str, float, str, float]] = []
    spent = lambda: float(c.get("/usage", params={"days": 1}).json().get("cost_usd", 0.0))
    t0 = time.monotonic()
    sids = []
    for pdf in pdfs:   # 올리기는 NotebookLM처럼 한 번에(차례로 보내고 처리는 서버가 동시에)
        sid = c.post("/documents", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")}).raise_for_status().json()["source_id"]
        c.put(f"/documents/{sid}/collection", json={"collection_id": col["id"]}).raise_for_status()
        sids.append(sid)
    ready: dict[str, float] = {}
    cards: dict[str, float] = {}
    deadline = time.monotonic() + a.timeout_min * 60
    docs: dict[str, dict] = {}
    while time.monotonic() < deadline and len(cards) < len(sids):
        for d in c.get("/documents").json():
            if d["id"] not in sids:
                continue
            docs[d["id"]] = d
            if d["status"] == "awaiting_confirmation":
                c.post(f"/documents/{d['id']}/confirm", json={}).raise_for_status()   # 사람이 '처리'를 바로 누른 것으로
            if d["status"] == "failed":
                print("❌ 처리 실패:", d["filename"], d.get("error"), file=sys.stderr)
                return 1
            if d["status"] == "ready" and d["id"] not in ready:
                ready[d["id"]] = time.monotonic() - t0
                print(f"첫 화면(ready) {d['filename']} {ready[d['id']]:.0f}s", flush=True)
            if d["id"] in ready and d["id"] not in cards and (d.get("progress") or {}).get("enrich") in ("done", "stopped"):
                cards[d["id"]] = time.monotonic() - t0
                print(f"카드까지 {d['filename']} {cards[d['id']]:.0f}s", flush=True)
        time.sleep(2)
    if len(ready) < len(sids):
        print("❌ 시간 안에 끝나지 않음", file=sys.stderr)
        return 1
    pages = sum(d.get("page_count") or 0 for d in docs.values())
    base = spent()
    rows.append(("자료 처리 → 첫 화면(모든 자료 · 커리큘럼·개념 지도 = 마인드맵)", max(ready.values()),
                 f"처음 끝난 자료 {min(ready.values()):.0f}초", base))
    if len(cards) == len(sids):
        rows.append(("자료 처리 → 카드(플래시카드)까지", max(cards.values()), "", 0.0))

    def timed(label: str, fn, note=lambda _j: "") -> None:
        nonlocal base
        s = time.monotonic()
        try:
            r = fn()
            r.raise_for_status()
            sec = time.monotonic() - s
            now = spent()
            rows.append((label, sec, note(r.json()), now - base))
            base = now
        except httpx.HTTPError as exc:
            rows.append((label, time.monotonic() - s, f"실패 {exc}"[:60], 0.0))
        print(rows[-1], flush=True)

    def quiz_note(j: dict) -> str:
        items = j.get("items") or []
        return f"{len(items)}문항, 보기별 해설 {sum(1 for i in items if i.get('rationales'))}/{len(items)}"

    timed("퀴즈 10문항", lambda: c.post("/quizzes", json={"collection_id": col["id"], "n": 10, "focus": "all"}), quiz_note)
    for k in STUDIO:
        timed(LABEL[k], lambda k=k: c.post("/studio", json={"collection_id": col["id"], "kind": k}), _studio_note)
    timed("모의고사 10문항", lambda: c.post("/mock-exams", data={"collection_id": col["id"], "n": "10"}),
          lambda j: f"{len(j.get('items') or [])}문항")

    total = spent()
    when = datetime.now()
    names = " · ".join(p.name for p in pdfs)
    lines = [f"# 생성 시간 — Synapse 쪽({when:%Y-%m-%d %H:%M})", "",
             (f"자료: {names} — {len(pdfs)}개 · {pages}쪽 · 실제 모델(OpenRouter) · HTTP로 눌러서 나오기까지(브라우저와 같은 흐름). "
              "처리 확인은 바로 누른 것으로."), "",
             "| 무엇 | 시간 | 비용(정가) | 비고 |", "|---|---|---|---|"]
    lines += [f"| {lbl} | {sec:.1f}초 ({sec / 60:.1f}분) | ${cost:.3f} | {note} |" for lbl, sec, note, cost in rows]
    lines += ["", f"이 계정 오늘 비용 합(정가): ${total:.3f}", "NotebookLM 쪽은 같은 PDF로 따로 잰 값.",
              f"계정: {email}(결과물 화면 확인·캡처용 — 비밀번호는 스크립트 상수)"]
    out = Path(__file__).parents[1] / "eval" / "results" / f"timing-{when:%Y%m%d-%H%M}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

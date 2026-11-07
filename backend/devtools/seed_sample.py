"""예시 문서 시드 — 데모 계정을 만들고 devtools/sample_docs/*.md를 업로드한다(MOCK_MODE 테스트용).

사용: cd backend && uv run python devtools/seed_sample.py
      (Docker) docker compose -f docker-compose.deploy.yml exec backend python devtools/seed_sample.py [--api http://localhost:8000]
이미 업로드된 문서는 서버가 content_hash로 중복 제거하므로 여러 번 돌려도 안전하다.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

DEMO_EMAIL = "demo@synapse.dev"
DEMO_PASSWORD = "demo-pass-1234"
SAMPLES = Path(__file__).resolve().parent / "sample_docs"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.api, timeout=60)

    deps = c.get("/health/deps").json()
    if deps.get("mode") != "mock":
        print(f"⚠️  백엔드가 MOCK_MODE가 아닙니다({deps}). 과금 호출을 막기 위해 중단합니다.", file=sys.stderr)
        return 1

    r = c.post("/auth/register", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD, "display_name": "데모"})
    if r.status_code not in (201, 409, 400):
        r.raise_for_status()
    r = c.post("/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    # 제3자 전송 동의 — 없으면 업로드가 403 consent_required
    ver = c.get("/auth/consents").json()[0]["required_version"]
    c.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": ver}).raise_for_status()

    ids = []
    for f in sorted(SAMPLES.glob("*.md")):
        up = c.post("/documents", files={"file": (f.name, f.read_bytes(), "text/markdown")}).json()
        ids.append(up["source_id"])
        print(f"업로드: {f.name} → {up['status']}{' (중복)' if up['deduplicated'] else ''}")

    for _ in range(120):
        docs = {d["id"]: d["status"] for d in c.get("/documents").json()}
        for i in ids:  # 과금 전 확인 단계 — 시드는 mock이라 비용이 없어 바로 확인한다
            if docs.get(i) == "awaiting_confirmation":
                c.post(f"/documents/{i}/confirm", json={}).raise_for_status()
        pending = [i for i in ids if docs.get(i) not in ("ready", "failed")]
        if not pending:
            break
        time.sleep(1)
    docs = {d["id"]: d for d in c.get("/documents").json()}
    for i in ids:
        print(f"  {docs[i].get('filename', i)}: {docs[i]['status']}")
    _review_one_document(c, ids[2] if len(ids) > 2 else ids[0])
    g = c.get("/graph").json()
    print(f"그래프: 노드 {len(g['nodes'])} · 간선 {len(g['edges'])} · 노드군 {len(g['clusters'])}")
    print(f"로그인: {DEMO_EMAIL} / {DEMO_PASSWORD}")
    return 0


def _review_one_document(c: httpx.Client, source_id: str) -> None:
    """한 문서(알고리즘)의 카드를 '알맞음(3)'으로 한 번씩 복습해 노드 색이 섞이게 한다.

    FSRS 상태는 실제 /cards/{id}/review API로만 바꾼다(DB를 직접 고치지 않는다).
    '취약(weak)'은 시간이 지나 R이 떨어져야 나오므로 시드 직후에는 재현되지 않는다.
    """
    titles = {a["title"] for a in c.get(f"/documents/{source_id}/atomics").json()}
    reviewed = 0
    for card in c.get("/cards/due", params={"limit": 500}).json():
        if any(f"'{t}'" in card["question"] for t in titles):
            c.post(f"/cards/{card['id']}/review", json={"rating": 3}).raise_for_status()
            reviewed += 1
    print(f"복습 시뮬레이션: 카드 {reviewed}장 '알맞음' 처리")


if __name__ == "__main__":
    sys.exit(main())

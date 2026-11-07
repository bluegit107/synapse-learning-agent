"""실제 OpenRouter 경로 E2E 점검 — 브라우저 클라이언트와 같은 HTTP 흐름으로 서비스 전체를 확인한다.

    가입 → PDF 업로드(multipart) → 구조 확인·비용 추정 → 확인(confirm) → 처리 완료 대기(단계별 진행,
    최초 결과 시점) → 문서·원자문서 → 그래프(노드·관계·대분류) →
    노드 상세 → 병합 제안 → 카드(객관식/카드형) → 질문하기(인용 검증) → 노드군 세션 → 복습 채점

과금 호출을 한다. MOCK_MODE 백엔드에는 실행을 거부한다(mock 결과로 "정상"이라 착각하지 않게).
비용은 OpenRouter `/api/v1/credits`로 실측을 시도하고(키 권한에 따라 실패할 수 있음), 토큰×단가 추정치도 함께 낸다.
토큰·실패 건수 집계는 llm_calls 테이블을 직접 읽는다(API에 노출하지 않는 운영 지표라서).

사용(과금 — 승인 후):
    ./scripts/dev-up.sh e2e cloud [--reset]          # 전용 DB synapse_e2e로 백엔드·프론트 기동
    cd backend && uv run python devtools/e2e_real.py [--api URL] [--only 1-ecf-procs.pdf] [--email ...]
"""
from __future__ import annotations

import argparse
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import get_settings

CORPUS = Path(__file__).resolve().parents[1] / "eval" / "corpus" / "cs-systems-lectures"
PASSWORD = "e2e-pass-12345"
# 비용 추정용 단가(USD / 1M 토큰, OpenRouter 표시가 기준 — 바뀔 수 있다). 임베딩·재랭크는 토큰을 기록하지 않아 제외.
PRICES = {"google/gemini-2.5-flash": (0.30, 2.50), "anthropic/claude-sonnet-4.5": (3.0, 15.0), "bge-m3": (0.01, 0.0)}
QUESTIONS = [
    "fork를 호출하면 자식 프로세스는 부모와 무엇을 공유하나?",
    "What is the difference between a zombie process and an orphan process?",
    "세마포어로 생산자-소비자 문제를 어떻게 해결하나?",
    "implicit free list와 explicit free list의 차이는?",
]


def credits_used(key: str) -> float | None:
    try:
        r = httpx.get("https://openrouter.ai/api/v1/credits", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        r.raise_for_status()
        return float(r.json()["data"]["total_usage"])
    except Exception:  # noqa: BLE001 — 비용 조회 실패가 점검을 막지 않게
        return None


def section(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 60 - len(title)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--only", action="append", help="특정 파일만(여러 번 지정 가능)")
    ap.add_argument("--email", help="기존 계정으로 이어서(없으면 새로 가입)")
    ap.add_argument("--timeout-min", type=int, default=240)
    args = ap.parse_args()

    settings = get_settings()
    c = httpx.Client(base_url=args.api, timeout=120)
    deps = c.get("/health/deps").json()
    if deps.get("mode") == "mock":
        print("❌ 백엔드가 MOCK_MODE입니다. 실제 경로 점검이 아니므로 중단합니다.", file=sys.stderr)
        return 1
    print("health/deps:", deps)
    spent0 = credits_used(settings.openrouter_api_key)
    t0 = time.time()

    email = args.email or f"e2e-{uuid.uuid4().hex[:6]}@synapse.dev"
    if not args.email:
        c.post("/auth/register", json={"email": email, "password": PASSWORD, "display_name": "E2E"}).raise_for_status()

    def login() -> None:
        tok = httpx.post(f"{args.api}/auth/login", json={"email": email, "password": PASSWORD}, timeout=30)
        tok.raise_for_status()
        c.headers["Authorization"] = f"Bearer {tok.json()['access_token']}"
        # 제3자 전송 동의 — 없으면 업로드가 403 consent_required
        ver = c.get("/auth/consents").json()[0]["required_version"]
        c.post("/auth/consents", json={"kind": "llm_third_party", "granted": True, "version": ver}).raise_for_status()

    # 처리가 액세스 토큰 수명(15분)보다 길다 — 브라우저 클라이언트가 refresh하듯 401이면 다시 로그인한다
    def relogin_on_401(response: httpx.Response) -> None:
        if response.status_code == 401 and not response.request.url.path.startswith("/auth/"):
            login()

    login()
    c.event_hooks["response"] = [relogin_on_401]
    get = c.get

    def get_retry(url, **kw):
        r = get(url, **kw)
        return get(url, **kw) if r.status_code == 401 else r

    c.get = get_retry  # type: ignore[method-assign]
    me = c.get("/auth/me").json()
    print(f"계정: {email} ({me['id']})")

    files = sorted(CORPUS.glob("*.pdf"), key=lambda p: int(p.name.split("-")[0]))
    if args.only:
        files = [f for f in files if f.name in set(args.only)]

    section("업로드")
    ids: dict[str, str] = {}
    for f in files:
        r = c.post("/documents", files={"file": (f.name, f.read_bytes(), "application/pdf")})
        r.raise_for_status()
        ids[r.json()["source_id"]] = f.name
        print(f"  {f.name}: {r.json()}")

    section("처리 대기 (구조 확인 → 확인 → 핵심 개념 추출 중 → 관계·카드 생성 중 → ready)")
    deadline = time.time() + args.timeout_min * 60
    last = None
    confirmed: set[str] = set()
    estimates: dict[str, dict] = {}
    milestones: dict[str, float] = {}
    while time.time() < deadline:
        docs = {d["id"]: d for d in c.get("/documents").json()}
        now = time.time() - t0
        for sid, name in ids.items():
            d = docs.get(sid, {})
            if d.get("status") == "awaiting_confirmation" and sid not in confirmed:
                estimates[sid] = d.get("estimate") or {}
                milestones.setdefault("structure_all", now) if len(estimates) == len(ids) else None
                milestones.setdefault("structure_first", now)
                if d.get("warning"):
                    print(f"  ⚠ {name}: warning={d['warning']}")
                c.post(f"/documents/{sid}/confirm", json={}).raise_for_status()
                confirmed.add(sid)
        if any(docs.get(i, {}).get("atomic_count", 0) > 0 for i in ids):
            milestones.setdefault("first_atoms", now)
        if ("first_nodes" not in milestones and milestones.get("first_atoms")
                and c.get("/graph", params={"budget": 5}).json().get("total_nodes", 0) > 0):
            milestones["first_nodes"] = now
        stages = Counter(
            docs[i]["status"] if docs[i]["status"] != "indexing" else f"indexing:{docs[i]['progress'].get('stage')}"
            for i in ids if i in docs
        )
        line = f"  [{int(now):5d}s] " + ", ".join(f"{k}={v}" for k, v in sorted(stages.items()))
        if line.split("] ")[1] != last:
            print(line, flush=True)
            last = line.split("] ")[1]
        # ready = 카드·그래프까지 끝남(indexing은 아직 진행 중)
        if all(docs.get(i, {}).get("status") in ("ready", "failed", "cancelled") for i in ids):
            break
        time.sleep(5)
    docs = {d["id"]: d for d in c.get("/documents").json()}
    ingest_sec = time.time() - t0
    est_total = sum(e.get("usd", 0.0) for e in estimates.values())
    print(f"  최초 구조 확인 {milestones.get('structure_first', 0):.0f}s · 최초 원자문서 {milestones.get('first_atoms', 0):.0f}s · "
          f"최초 그래프 노드 {milestones.get('first_nodes', 0):.0f}s · 전체 {ingest_sec:.0f}s")
    print(f"  과금 전 비용 추정 합계: ${est_total:.3f} (문서 {len(estimates)}개, 임계치 "
          f"{sorted({e.get('threshold') for e in estimates.values()})})")

    section("문서별 결과")
    for sid, name in ids.items():
        d = docs[sid]
        atomics = c.get(f"/documents/{sid}/atomics").json() if d["status"] == "ready" else []
        err = f" error={d.get('error')}" if d.get("error") else ""
        print(f"  {name:24} {d['status']:7} atomics={d['atomic_count']:3} lang={d.get('lang')}{err}")
        for a in atomics[:3]:
            print(f"      · {a['title'][:70]}  [{', '.join(a.get('tags', [])[:4])}]")

    section("그래프")
    g = c.get("/graph").json()
    states = Counter(n["state"] for n in g["nodes"])
    preds = Counter(e["predicate"] for e in g["edges"])
    print(f"  노드 {len(g['nodes'])} · 간선 {len(g['edges'])} · 노드군 {len([x for x in g['clusters'] if x['size'] > 1])}")
    print(f"  관계 분포: {dict(preds)}")
    print(f"  학습 상태: {dict(states)}")
    print(f"  대분류({len(g['categories'])}): {g['categories'][:12]}")
    print(f"  중요도 상위: {[n['label'] for n in g['nodes'][:15]]}")
    iso = [n["label"] for n in g["nodes"] if n["degree"] == 0]
    print(f"  고립 {len(iso)}: {iso[:15]}")
    cross = sum(1 for e in g["edges"] if e["cross_cluster"])
    print(f"  교차 노드군 간선: {cross}  · 선행 깊이 최대: {max((n['prereq_depth'] or 0) for n in g['nodes']) if g['nodes'] else 0}")
    by_src = Counter(len(n["source_ids"]) for n in g["nodes"])
    print(f"  여러 문서에 걸친 개념(문서간 연결): {sum(v for k, v in by_src.items() if k >= 2)}개")
    hub = next((n for n in g["nodes"] if n["degree"] > 2), None)
    if hub:
        d = c.get(f"/graph/nodes/{hub['id']}").json()
        print(f"  노드 상세 예시 '{d['name']}' ({d['cluster_label']}): 선행={[x['name'] for x in d['prerequisites']][:5]} "
              f"후행={[x['name'] for x in d['dependents']][:5]} 상위={[x['name'] for x in d['parents']][:3]} "
              f"하위={[x['name'] for x in d['children']][:5]} 원자문서={len(d['atomics'])}")

    section("병합 제안 (I3: 자동 확정 없음)")
    merges = c.get("/suggestions/merges").json()
    print(f"  대기 {len(merges)}건: {[(m['entity_a']['name'], m['entity_b']['name'], round(m['similarity'], 3)) for m in merges[:8]]}")

    section("카드")
    due = c.get("/cards/due", params={"limit": 500}).json()
    kinds = Counter(x["card_type"] for x in due)
    print(f"  복습 대기 {len(due)}장: {dict(kinds)}")
    for x in [y for y in due if y["card_type"] == "mcq"][:2] + [y for y in due if y["card_type"] != "mcq"][:2]:
        print(f"  [{x['card_type']}] Q: {x['question'][:110]}")
        print(f"         A: {x['answer'][:110]}")
        if x.get("distractors"):
            print(f"         오답: {[d[:50] for d in x['distractors']]}")
        print(f"         간격(초): {x['intervals']}  맥락: {x['context']}")

    section("질문하기 (인용 검증 I1)")
    for q in QUESTIONS:
        t = time.time()
        r = c.post("/qa", json={"question": q})
        if r.status_code != 200:
            print(f"  Q: {q}\n     → HTTP {r.status_code} {r.text[:200]}")
            continue
        a = r.json()
        print(f"  Q: {q}  ({time.time() - t:.1f}s)")
        print(f"     grounded={a['grounded']} 인용={len(a['citations'])} 탈락={a['rejected_count']}")
        print(f"     A: {a['answer'][:300]}")

    section("노드군 세션 → 복습")
    cohorts = c.get("/graph/cohorts").json()
    if cohorts:
        s = c.post(f"/cards/sessions/from-cohort/{cohorts[0]['community']}").json()
        batch = c.post("/cards/batch", json={"ids": s["card_ids"]}).json()
        print(f"  '{cohorts[0]['label'][:40]}' 세션 카드 {len(s['card_ids'])}장(중복 {len(s['card_ids']) - len(set(s['card_ids']))}) → batch {len(batch)}장")
        if batch:
            rv = c.post(f"/cards/{batch[0]['id']}/review", json={"rating": 3, "latency_ms": 4000})
            print(f"  복습 채점(좋음): {rv.status_code} {rv.json()}")

    section("LLM 호출 집계 (llm_calls)")
    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        rows = conn.execute(text(
            "SELECT purpose, model, count(*) n, sum(CASE WHEN ok THEN 0 ELSE 1 END) fail, "
            "coalesce(sum(prompt_tokens),0) pt, coalesce(sum(completion_tokens),0) ct, "
            "round(avg(latency_ms)) lat FROM llm_calls WHERE user_id = :u GROUP BY 1,2 ORDER BY 3 DESC"
        ), {"u": me["id"]}).all()
        est = 0.0
        for r in rows:
            print(f"  {r.purpose:14} {r.model:32} n={r.n:5} fail={r.fail:3} in={r.pt:8} out={r.ct:7} avg={r.lat}ms")
            pin, pout = PRICES.get(r.model, (0.0, 0.0))
            est += r.pt / 1e6 * pin + r.ct / 1e6 * pout
        print(f"  LLM 비용 추정(토큰×단가, 임베딩·재랭크 제외): ${est:.3f}")
        errs = conn.execute(text(
            "SELECT purpose, left(error, 160) e, count(*) n FROM llm_calls WHERE user_id = :u AND NOT ok "
            "GROUP BY 1,2 ORDER BY 3 DESC LIMIT 8"
        ), {"u": me["id"]}).all()
        for r in errs:
            print(f"  ✗ {r.purpose}: {r.n}× {r.e}")
        counts = conn.execute(text(
            "SELECT (SELECT count(*) FROM atomic_documents WHERE user_id=:u) atoms, "
            "(SELECT count(*) FROM entities WHERE user_id=:u) entities, "
            "(SELECT count(*) FROM concept_candidates WHERE user_id=:u) candidates, "
            "(SELECT count(*) FROM concept_candidates WHERE user_id=:u AND entity_id IS NOT NULL) promoted, "
            "(SELECT count(*) FROM merge_suggestions WHERE user_id=:u AND status='pending') merges, "
            "(SELECT count(*) FROM relations WHERE user_id=:u) relations, "
            "(SELECT count(*) FROM cards WHERE user_id=:u) cards, "
            "(SELECT count(*) FROM cards WHERE user_id=:u AND display_translation IS NOT NULL) translated, "
            "(SELECT count(*) FROM document_sections WHERE user_id=:u) sections"
        ), {"u": me["id"]}).one()
        print(f"  집계: {dict(counts._mapping)}")
        reasons = conn.execute(text(
            "SELECT promoted_reason, count(*) FROM concept_candidates WHERE user_id=:u AND entity_id IS NOT NULL GROUP BY 1"
        ), {"u": me["id"]}).all()
        print(f"  승격 사유: {dict(reasons)}")
        preds = conn.execute(text(
            "SELECT predicate, count(*) FROM relations WHERE user_id=:u GROUP BY 1 ORDER BY 2 DESC"
        ), {"u": me["id"]}).all()
        print(f"  관계 종류: {dict(preds)}")
        checks = conn.execute(text(
            "SELECT coalesce(direction_check,'-'), count(*) FROM relations WHERE user_id=:u AND predicate='PART_OF' GROUP BY 1"
        ), {"u": me["id"]}).all()
        print(f"  PART_OF 방향 검증: {dict(checks)}")
        once = conn.execute(text(
            "SELECT count(*) FILTER (WHERE n = 1), count(*) FILTER (WHERE n >= 5), count(*) FROM "
            "(SELECT e.id, count(m.atomic_id) n FROM entities e LEFT JOIN mentions m ON m.entity_id=e.id "
            "WHERE e.user_id=:u GROUP BY e.id) t"
        ), {"u": me["id"]}).one()
        print(f"  개념 중 원자문서 1개에만: {once[0]} · 5개 이상: {once[1]} / 전체 {once[2]}")
        junk = conn.execute(text(
            "SELECT name FROM entities WHERE user_id = :u AND (name ILIKE '%sogang%' OR name ILIKE '%hallaron%' "
            "OR length(name) <= 1) LIMIT 10"
        ), {"u": me["id"]}).all()
        print(f"  머리글/쓰레기 엔티티: {[r.name for r in junk]}")

    spent1 = credits_used(settings.openrouter_api_key)
    section("요약")
    print(f"  인제스천 소요: {ingest_sec / 60:.1f}분 · 전체 {(time.time() - t0) / 60:.1f}분")
    if spent0 is not None and spent1 is not None:
        print(f"  OpenRouter 실사용액: ${spent1 - spent0:.4f} (credits API 전후 차이)")
    print(f"  계정: {email} / {PASSWORD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

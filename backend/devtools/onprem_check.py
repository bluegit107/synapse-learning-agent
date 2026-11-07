"""온프레미스 연결 점검 — 데스크탑의 로컬 서버가 Synapse가 쓰는 방식대로 응답하는지 한 번에 본다. 과금 없음.

    # 백엔드와 같은 .env/환경변수를 읽는다(LLM_BASE_URL_BULK, LLM_MODEL_BULK, EMBEDDING_PROVIDER=local, EMBEDDING_BASE_URL …)
    cd backend && uv run python devtools/onprem_check.py

점검: ① 대량 역할 LLM — 구조화 출력(JSON 스키마) 1회, 지연 ② 근거 답변 역할(설정했으면) ③ 임베딩 — 1024차원인지(DB 고정)
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel

from app.agents._shared import default_embedding_provider, default_llm_provider
from app.config import get_settings


class Probe(BaseModel):
    term: str
    definition: str


def check_llm(quality: str) -> None:
    llm = default_llm_provider(quality)  # type: ignore[arg-type]
    where = getattr(llm, "endpoint", type(llm).__name__)
    t0 = time.perf_counter()
    try:
        r = llm.structured(Probe, system="학습 자료의 개념을 정의하는 도구입니다.", user="세마포어를 한 문장으로 정의하세요(한국어).")
        print(f"✅ LLM[{quality}] {getattr(llm, 'model', '')} @ {where} — {int((time.perf_counter() - t0) * 1000)}ms, "
              f"시도 {r.attempts}회 · json 대체 모드={'예' if getattr(llm, '_json_fallback', False) else '아니오'}\n   → {r.parsed.definition[:80]}")
    except Exception as exc:  # noqa: BLE001
        print(f"❌ LLM[{quality}] @ {where}: {type(exc).__name__}: {str(exc)[:200]}")


def main() -> int:
    s = get_settings()
    if s.mock_mode:
        print("MOCK_MODE=1 — 로컬 서버를 점검하려면 MOCK_MODE=0으로 실행하세요")
        return 1
    check_llm("bulk")
    if s.llm_base_url_judge or s.llm_provider == "openrouter":
        check_llm("judge")
    emb = default_embedding_provider()
    try:
        t0 = time.perf_counter()
        v = emb.embed(["세마포어는 동기화 변수다.", "A semaphore is a synchronization variable."])
        print(f"✅ 임베딩 {s.embedding_model} — 차원 {len(v[0])} · {int((time.perf_counter() - t0) * 1000)}ms")
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 임베딩: {type(exc).__name__}: {str(exc)[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

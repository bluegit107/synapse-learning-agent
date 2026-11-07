"""수업 녹음 전사 비교 — 앱에서 녹음한 조각(STT_KEEP_AUDIO=true로 남긴 것)을 여러 STT 모델로 다시 전사해 잰다. ⚠ 과금(소액).

재는 것: 조각마다 지연(요청 → 글), 시간당 비용(OpenRouter 단가 × 오디오 길이), 글자 수, 빈 결과 수.
한국어 정확도는 사람이 본다 — 같은 조각의 모델별 전사를 나란히 .json(커밋 제외: 강의 음성의 글)으로 남긴다.
리포트(.md)에는 수치만.

    cd backend && uv run python devtools/stt_eval.py <녹음 id> \\
        --model openai/whisper-large-v3-turbo --model openai/whisper-large-v3 --model qwen/qwen3-asr-1.7b
    → backend/eval/results/stt-<시각>.md (+ .json)
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.core.stt import OpenRouterSTT

ROOT = Path(__file__).resolve().parents[1]


def prices(key: str) -> dict[str, float]:
    """모델 → 오디오 1초 단가(USD). OpenRouter 모델 목록의 prompt 단가(전사 모델은 초 단위)."""
    r = httpx.get("https://openrouter.ai/api/v1/models", params={"output_modalities": "transcription"},
                  headers={"Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()
    return {m["id"]: float(m.get("pricing", {}).get("prompt") or 0) for m in r.json().get("data", [])}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording")
    ap.add_argument("--model", action="append", default=[])
    ap.add_argument("--limit", type=int, default=0, help="앞에서 n조각만(0 = 전부)")
    ap.add_argument("--language", default=None, help="고정할 언어(예: ko). 비우면 자동 — 앱 기본과 같다")
    a = ap.parse_args()
    s = get_settings()
    d = Path(s.storage_dir) / "recordings" / a.recording
    if not d.is_absolute():
        d = (ROOT / d).resolve()
    metas = sorted(d.glob("*.json"))
    if a.limit:
        metas = metas[: a.limit]
    if not metas:
        print(f"조각이 없습니다: {d} (STT_KEEP_AUDIO=true로 녹음했는지 확인)")
        return 1
    models = a.model or [s.stt_model]
    unit = prices(s.openrouter_api_key)
    rows, raw = [], []
    audio_s = sum((json.loads(m.read_text())["t_end_ms"] - json.loads(m.read_text())["t_start_ms"]) / 1000 for m in metas)
    for model in models:
        stt = OpenRouterSTT(api_key=s.openrouter_api_key, model=model)
        lat, chars, empty, errors, prev = [], 0, 0, 0, ""
        texts = []
        for m in metas:
            meta = json.loads(m.read_text())
            audio = next(p for p in d.glob(f"{m.stem}.*") if p.suffix != ".json").read_bytes()
            t0 = time.monotonic()
            try:
                text = stt.transcribe(audio, meta["mime"], language=a.language, prompt=prev[-300:])
            except Exception as exc:  # noqa: BLE001
                text, errors = f"(오류 {type(exc).__name__})", errors + 1
            lat.append(time.monotonic() - t0)
            empty += not text
            chars += len(text)
            prev = (prev + " " + text)[-600:]
            texts.append({"t_start_ms": meta["t_start_ms"], "text": text})
            print(f"{model:>32} {meta['t_start_ms'] / 1000:7.1f}s {lat[-1]:5.2f}s {text[:40]!r}", flush=True)
        lat_sorted = sorted(lat)
        rows.append({"model": model, "chunks": len(metas), "p50_s": round(statistics.median(lat), 2),
                     "p95_s": round(lat_sorted[min(len(lat) - 1, int(len(lat) * 0.95))], 2), "chars": chars, "empty": empty,
                     "errors": errors, "usd_per_hour": round(unit.get(model, 0) * 3600, 4),
                     "usd_this_run": round(unit.get(model, 0) * audio_s, 5)})
        raw.append({"model": model, "segments": texts})
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    out = ROOT / "eval/results"
    out.mkdir(parents=True, exist_ok=True)
    md = [f"# STT 비교 {stamp}", "", f"- 녹음 {a.recording} · 조각 {len(metas)}개 · 오디오 {audio_s / 60:.1f}분", "",
          "| 모델 | 지연 p50(s) | p95(s) | 글자 | 빈 조각 | 오류 | $/시간 | 이번 비용 |", "|---|---|---|---|---|---|---|---|"]
    md += [f"| {r['model']} | {r['p50_s']} | {r['p95_s']} | {r['chars']} | {r['empty']} | {r['errors']} | {r['usd_per_hour']} | {r['usd_this_run']} |"
           for r in rows]
    (out / f"stt-{stamp}.md").write_text("\n".join(md) + "\n")
    (out / f"stt-{stamp}.json").write_text(json.dumps({"rows": rows, "transcripts": raw}, ensure_ascii=False, indent=1))
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""claim_analysis 결과 집계 + 사람 판정용 검토 파일 생성(2026-09-26, 재설계 1단계).

    python -m eval.claim_report eval/results/claims-old.jsonl eval/results/claims-new.jsonl --review eval/review

검토 파일은 **판정을 가린다**(verdict·유사도 없음) — 사람이 근거만 보고 판단하게. 정답 키는 별도 파일.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path


def load(paths: list[Path]) -> list[dict]:
    rows = []
    for p in paths:
        rows += [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return rows


def q(vals: list[float], p: float) -> float:
    s = sorted(vals)
    return s[min(len(s) - 1, int(p * len(s)))] if s else float("nan")


def summarize(rows: list[dict]) -> dict:
    th = rows[0]["threshold"]
    ok = [r for r in rows if r["verdict"] == "ok"]
    weak = [r for r in rows if r["verdict"] == "weak_support"]
    other = [r for r in rows if r["verdict"] not in ("ok", "weak_support")]
    cross = [r for r in rows if r["claim_lang"] and r["claim_lang"] not in r["cited_langs"]]
    same = [r for r in rows if r not in cross]

    def cp(xs):
        return round(sum(r["verdict"] == "ok" for r in xs) / len(xs), 4) if xs else None

    omitted = [r for r in weak if not r["all_max_is_cited"] and r["all_max"] >= th]
    concat_pass = [r for r in weak if r["concat_sim"] is not None and r["concat_sim"] >= th]
    sup_ok = [r["support"] for r in ok if r["support"] is not None]
    sup_weak = [r["support"] for r in weak if r["support"] is not None]
    return {
        "claims": len(rows), "ok": len(ok), "weak_support": len(weak), "other_rejects": len(other),
        "citation_precision": cp(rows),
        "cross_lang_share": round(len(cross) / len(rows), 4),
        "cp_cross_lang": cp(cross), "cp_same_lang": cp(same),
        "weak_that_are_cross_lang": round(sum(r in cross for r in weak) / len(weak), 4) if weak else None,
        "weak_with_better_uncited_doc_over_threshold": len(omitted),
        "weak_passing_if_compared_to_concat_of_cited": len(concat_pass),
        "mean_gap_allmax_minus_cited_in_weak": round(statistics.mean(r["all_max"] - (r["cited_max_fresh"] or 0) for r in weak), 4) if weak else None,
        "support_ok_p10_p50_p90": [round(q(sup_ok, p), 3) for p in (0.1, 0.5, 0.9)],
        "support_weak_p10_p50_p90": [round(q(sup_weak, p), 3) for p in (0.1, 0.5, 0.9)],
        "support_all_mean": round(statistics.mean(sup_ok + sup_weak), 4) if sup_ok + sup_weak else None,
        "near_threshold_[0.55,0.62)": sum(0.55 <= s < th for s in sup_weak),
        "far_below_<0.55": sum(s < 0.55 for s in sup_weak),
        "cited_per_claim_mean": round(statistics.mean(len(r["cited"]) for r in rows), 3),
        "weak_by_case": dict(sorted(defaultdict(int, {c: sum(r["case"] == c for r in weak) for c in {r["case"] for r in weak}}).items())),
    }


def histogram(rows: list[dict], lo=0.40, hi=0.90, step=0.02) -> list[tuple[str, int, int]]:
    out = []
    x = lo
    while x < hi - 1e-9:
        b = [r for r in rows if r["support"] is not None and x <= r["support"] < x + step]
        out.append((f"{x:.2f}", sum(r["verdict"] == "ok" for r in b), sum(r["verdict"] != "ok" for r in b)))
        x += step
    return out


def write_review(rows: list[dict], outdir: Path, seed: int = 20260926) -> None:
    """탈락 30개 + 통과 20개(임계치 근처 12 + 여유 있게 통과 8). 순서를 섞고 판정 정보를 가린다."""
    rng = random.Random(seed)
    th = rows[0]["threshold"]
    weak = [r for r in rows if r["verdict"] == "weak_support"]
    near_ok = [r for r in rows if r["verdict"] == "ok" and r["support"] is not None and r["support"] < th + 0.06]
    far_ok = [r for r in rows if r["verdict"] == "ok" and r["support"] is not None and r["support"] >= th + 0.06]
    pick = rng.sample(weak, min(30, len(weak))) + rng.sample(near_ok, min(12, len(near_ok))) + rng.sample(far_ok, min(8, len(far_ok)))
    rng.shuffle(pick)
    outdir.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 인용 근거 판정 — 검토 파일 v1 (2026-09-26)",
        "",
        "각 문장이 **아래 인용 문서만으로** 뒷받침되는지 판정해 주세요. 시스템 판정·유사도는 일부러 가렸습니다(정답 키는 별도 파일).",
        "판정란에 하나를 적습니다: `S` 뒷받침됨 · `P` 일부만(핵심은 맞지만 원문에 없는 내용이 섞임) · `N` 뒷받침 안 됨 · `?` 판단 불가.",
        "번역 여부는 따지지 않습니다 — 한국어 문장이 영어 근거의 내용을 정확히 옮겼으면 S입니다.",
        "",
    ]
    key = []
    for n, r in enumerate(pick, 1):
        lines += [f"## {n:02d}", "", f"**질문**: {r['q']}", "", f"**문장**: {r['claim']}", ""]
        for t, b in zip(r["cited_titles"], r["cited_bodies"], strict=True):
            body = b if len(b) <= 1200 else b[:1200] + " …"
            lines += [f"> **[인용] {t}**", ">", *[f"> {ln}" for ln in body.splitlines() if ln.strip()], ""]
        lines += ["판정: `  `   메모: ", "", "---", ""]
        key.append({"item": n, "label": r["label"], "case": r["case"], "verdict": r["verdict"], "support": r["support"],
                    "claim_lang": r["claim_lang"], "cited_langs": r["cited_langs"], "all_max": r["all_max"],
                    "concat_sim": r["concat_sim"], "claim": r["claim"]})
    (outdir / "citation_review_v1.md").write_text("\n".join(lines), encoding="utf-8")
    (outdir / "citation_review_v1.key.jsonl").write_text(
        "\n".join(json.dumps(k, ensure_ascii=False) for k in key) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--review", type=Path)
    args = ap.parse_args()
    rows = load(args.files)
    by = defaultdict(list)
    for r in rows:
        by[r["label"]].append(r)
    for label, rs in by.items():
        print(f"=== {label}")
        print(json.dumps(summarize(rs), ensure_ascii=False, indent=1))
    print("=== support histogram (bucket: ok / rejected)")
    hs = {label: histogram(rs) for label, rs in by.items()}
    for i, (b, _, _) in enumerate(next(iter(hs.values()))):
        print(f"  {b}  " + "   ".join(f"{label}: {h[i][1]:3d}/{h[i][2]:<3d}" for label, h in hs.items()))
    if args.review:
        write_review(rows, args.review)
        print(f"→ {args.review}/citation_review_v1.md (+ .key.jsonl)")


if __name__ == "__main__":
    main()

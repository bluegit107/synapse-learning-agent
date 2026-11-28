"use client";

import { useEffect, useState } from "react";
import { type T, useT } from "@/i18n";
import { statusText } from "@/lib/document-status";
import type { SourceDocumentOut } from "@/lib/types";

// 처리 상태 막대. 진행률·남은 시간은 백엔드가 과거 처리 속도로 추정한 값을 그대로 보여준다.
// 추정치라 "약 N분"으로 뭉뚱그린다 — 초 단위로 줄어드는 숫자는 틀릴 때마다 신뢰를 깎는다.
export function etaText(sec: number | null | undefined, t: T): string | null {
  if (sec == null) return null;
  if (sec < 45) return t("곧 끝남");
  const min = Math.round(sec / 60);
  return min < 60 ? t("약 {n}분 남음", { n: Math.max(1, min) }) : t("약 {n}시간 남음", { n: Math.round(min / 6) / 10 });
}

// 구조 확인(pending)이 이만큼 넘게 걸리면 멈췄을 수 있다고 안내한다(⚠)
const STUCK_PENDING_MS = 10 * 60 * 1000;

// 현재 시각(분 단위로 갱신) — 렌더 중에 Date.now()를 부르지 않는다(React 순수성 규칙)
function useNow(intervalMs = 60_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

export function DocProgress({ doc, compact = false }: { doc: SourceDocumentOut; compact?: boolean }) {
  const t = useT();
  const now = useNow();
  if (doc.status === "pending") {
    const stuck = now - new Date(doc.created_at).getTime() > STUCK_PENDING_MS;
    return (
      <div className="doc-progress">
        <div className="doc-progress-bar indeterminate" aria-hidden><span /></div>
        <p className="hint">
          {t("목차(원문 구조)를 확인하는 중 — 비용이 들지 않는 단계입니다")}
          {stuck && " · " + t("오래 걸리고 있습니다. 같은 파일을 다시 올리면 처음부터 다시 처리합니다")}
        </p>
      </div>
    );
  }
  if (doc.status !== "indexing") return null;
  const p = doc.progress;
  const pct = Math.round(Math.max(0.02, Math.min(1, p.fraction ?? 0)) * 100);
  const eta = etaText(p.eta_seconds, t);
  return (
    <div className="doc-progress">
      <div
        className="doc-progress-bar"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label={t("처리 진행률")}
      >
        <span style={{ width: `${pct}%` }} />
      </div>
      <p className="hint">
        {statusText(doc, t)}
        {eta && ` · ${eta}`}
        {!compact && " · " + t("다른 화면으로 가도 계속 처리됩니다")}
      </p>
      {/* 개념 지도가 절마다 찾은 개념 — 차례로 보인다. 리듀스에서 합쳐질 수 있어 지도에는 아직 그리지 않는다 */}
      {!compact && (p.recent_concepts?.length ?? 0) > 0 && (
        <p className="doc-progress-concepts">{p.recent_concepts!.map((n) => <span key={n} className="tag">{n}</span>)}</p>
      )}
    </div>
  );
}

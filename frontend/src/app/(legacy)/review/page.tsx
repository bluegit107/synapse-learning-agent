"use client";

// 복습(/review) — 노트북 밖에서 여는 복습: 허브(components/review/hub.tsx) + 카드 세션(components/review/card-session.tsx).
// 노트북 안의 복습은 노트북 탭으로 열린다(2026-11-17). 노트북 밖 화면이 세션을 넘겨 오면(stashSession) 바로 카드부터.

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Icon } from "@/components/icon";
import { RequireAuth } from "@/components/require-auth";
import { CardSession, type CardSessionSpec } from "@/components/review/card-session";
import { ReviewHub } from "@/components/review/hub";
import { clearSession, peekSession } from "@/lib/review-session";

function ReviewPageInner() {
  // 넘겨받은 세션이 있으면 카드부터, 없으면 허브. 허브로 돌아올 때마다 key를 바꿔 통계를 다시 받는다.
  // 세션은 집중 화면(위 막대 없이 전체)으로 열리고, 끝나면 온 곳으로 돌아간다
  const router = useRouter();
  const [mode, setMode] = useState<"hub" | "session" | null>(null);
  const [spec, setSpec] = useState<CardSessionSpec>(null);
  const [round, setRound] = useState(0);
  const [returnTo, setReturnTo] = useState<string | null>(null);
  useEffect(() => {
    const p = peekSession();
    clearSession();
    setReturnTo(p?.returnTo ?? null);
    setSpec(p ? { card_ids: p.card_ids, label: p.label, source: p.source } : null);
    setMode(p ? "session" : "hub");
  }, []);
  const start = useCallback((ids: string[], label: string) => {
    setSpec({ card_ids: ids, label, source: "scoped" });
    setRound((r) => r + 1);
    setMode("session");
    window.scrollTo(0, 0);
  }, []);
  const exit = useCallback(() => {
    if (returnTo) {
      router.push(returnTo);
      return;
    }
    setRound((r) => r + 1);
    setMode("hub");
  }, [returnTo, router]);
  if (mode === null) return null;
  return mode === "session" ? (
    <div className="review-focus" role="dialog" aria-modal="true">
      <button type="button" className="review-focus-exit" onClick={exit} aria-label="×">
        <Icon name="x" size={18} />
      </button>
      <div className="review-focus-body"><CardSession key={round} spec={spec} onExit={exit} /></div>
    </div>
  ) : <ReviewHub key={round} onStart={start} />;
}

export default function ReviewPage() {
  return (
    <RequireAuth>
      <ReviewPageInner />
    </RequireAuth>
  );
}

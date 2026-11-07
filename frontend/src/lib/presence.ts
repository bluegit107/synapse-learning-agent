"use client";

// 나갈 때도 부드럽게(2026-10-02 사용자 피드백: "토글 메뉴가 애니메이션 없이 뿅 들어가고 나온다").
// 조건부 렌더링은 닫히는 순간 DOM에서 사라져 나가는 애니메이션을 그릴 틈이 없다 — 닫힌 뒤 ms 동안 남겨 두고 closing을 알려 준다.
//   const { mounted, closing } = usePresence(open, 220);
//   {mounted && <div className={closing ? "x is-closing" : "x"} />}
// 동작 줄이기 설정이면 바로 사라진다(CSS도 애니메이션을 끈다).
import { useEffect, useState } from "react";

export function usePresence(open: boolean, ms = 220): { mounted: boolean; closing: boolean } {
  const [shown, setShown] = useState(open);
  if (open && !shown) setShown(true); // 렌더 중 상태 맞추기(React 권장 패턴) — 열 때는 바로
  useEffect(() => {
    if (open || !shown) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const t = setTimeout(() => setShown(false), reduce ? 0 : ms);
    return () => clearTimeout(t);
  }, [open, shown, ms]);
  return { mounted: shown, closing: shown && !open };
}

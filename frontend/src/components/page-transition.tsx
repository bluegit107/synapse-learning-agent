"use client";

import { usePathname } from "next/navigation";
import { ViewTransition, type ReactNode } from "react";

// 페이지 전환 — 경로가 바뀌면 이전 화면은 빠르게 물러나고 새 화면이 살짝 떠오르며 들어온다.
// Next의 라우트 이동은 React 트랜지션이라 <ViewTransition>이 자동으로 활성화된다(node_modules/next/dist/-app/
// 02-guides/view-transitions.md). 레이아웃은 이동해도 유지되므로 key=경로로 바꿔 enter/exit가 일어나게 한다.
// 지원하지 않는 브라우저에서는 그냥 즉시 바뀐다. 상단 바(.nav)는 view-transition-name으로 고정해 움직이지 않는다.
export function PageTransition({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  return (
    <ViewTransition key={pathname} enter="syn-page" exit="syn-page" default="none">
      {children}
    </ViewTransition>
  );
}

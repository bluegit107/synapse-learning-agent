import type { ReactNode } from "react";
import { AppBar } from "@/components/app/app-bar";
import { PageTransition } from "@/components/page-transition";

// 화면 틀 — 위 막대(components/app/app-bar.tsx — 새 껍데기와 같은 막대) + 880px 본문. (2026-10-25)에서 미니멀로 바꿨다.
// 새로 쓴 v2 화면은 F1에서 폐기했다 — 이 화면들을 진화시킨다.
// 괄호 폴더(route group)라 주소는 그대로다(/ · /review · /tasks …).
export default function LegacyLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <AppBar />
      <main className="page">
        <PageTransition>{children}</PageTransition>
      </main>
    </>
  );
}

import type { ReactNode } from "react";
import { RequireAuth } from "@/components/require-auth";

// 새 껍데기(2026-10-31) — 로그인 → 로비 → 노트북(n/[id]). 옛 화면(app/(legacy))은 /library·/review·/tasks… 에 그대로.
// 위 막대는 화면마다 components/app/app-bar.tsx를 직접 둔다(노트북은 경로·녹음 단추가 다르다).
export default function AppShellLayout({ children }: { children: ReactNode }) {
  return (
    <RequireAuth>
      <div className="app-shell">{children}</div>
    </RequireAuth>
  );
}

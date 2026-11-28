import type { ReactNode } from "react";

// 로그인·가입·이용 코드 입력 — 위 막대 없이 가운데 판만. 로그인 전이거나 아직 코드가 없는 계정이 보는 화면이라
// 앱의 다른 것(복습 배지·녹음 창이 부르는 API)을 싣지 않는다.
export default function AuthLayout({ children }: { children: ReactNode }) {
  return <main className="auth-shell">{children}</main>;
}

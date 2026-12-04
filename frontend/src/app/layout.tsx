import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { AuthProvider } from "@/lib/auth-context";
import { I18nProvider } from "@/i18n";
import { ProcessingProvider } from "@/lib/processing";
import { RecorderProvider } from "@/lib/recorder";
import { RecorderPip } from "@/components/app/recorder-pip";
import { THEME_BOOT } from "@/lib/theme";
import "katex/dist/katex.min.css";   // 퀴즈·카드·스튜디오 글 속 수식(components/math-text)
import "./globals.css";

export const metadata: Metadata = {
  title: "Synapse",
  description: "세컨드브레인 — 업로드한 지식을 태그·그래프·FSRS 복습으로 잇는다", // i18n-ignore
  // 홈 화면 설치(app/manifest.ts) — iOS·iPadOS는 매니페스트 대신 이것을 본다
  appleWebApp: { capable: true, title: "Synapse", statusBarStyle: "default" },
};

export const viewport: Viewport = {
  themeColor: "#FAF9F6",
};

// 모든 화면이 공유하는 것(인증·화면 언어·처리 알림)만 둔다. 화면 틀(위 막대 + 본문)은 app/(legacy)/layout.tsx
export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko" suppressHydrationWarning>
      <head>
        {/* 다크를 첫 그림 전에 켠다(깜빡임 방지) — lib/theme.ts */}
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} />
      </head>
      <body>
        <AuthProvider>
          <I18nProvider>
          <ProcessingProvider>
            {/* 수업 녹음은 화면을 옮겨도 계속된다 — 떠 있는 녹음 창도 여기서 */}
            <RecorderProvider>
              {children}
              <RecorderPip />
            </RecorderProvider>
          </ProcessingProvider>
          </I18nProvider>
        </AuthProvider>
      </body>
    </html>
  );
}

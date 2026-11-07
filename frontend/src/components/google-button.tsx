"use client";

import { api } from "@/lib/api";
import { useT } from "@/i18n";

// 구글 로그인 버튼 — 구글 브랜드 지침: 공식 "G" 마크 + "Google로 계속하기"(색·모양 변형 금지는 마크에만 적용).
// 링크(<a>)다: 로그인은 백엔드 → 구글 → 백엔드 콜백 → 프론트로 이어지는 페이지 이동이라 fetch로 할 수 없다.
export function GoogleButton({ next = "/" }: { next?: string }) {
  const t = useT();
  return (
    <a className="btn-secondary btn-google" href={api.googleStartUrl(next)}>
      <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
        <path fill="var(--syn-idp-google-red)" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.6 5.4 2.7 13.3l7.9 6.1C12.5 13.6 17.8 9.5 24 9.5z" />
        <path fill="var(--syn-idp-google-blue)" d="M46.1 24.6c0-1.6-.1-3.1-.4-4.6H24v9h12.4c-.5 2.9-2.2 5.3-4.6 6.9l7.4 5.8c4.3-4 6.9-9.9 6.9-17.1z" />
        <path fill="var(--syn-idp-google-yellow)" d="M10.6 28.6c-.5-1.4-.8-3-.8-4.6s.3-3.2.8-4.6l-7.9-6.1C1 16.6 0 20.2 0 24s1 7.4 2.7 10.7l7.9-6.1z" />
        <path fill="var(--syn-idp-google-green)" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.4-5.8c-2.1 1.4-4.8 2.3-8.5 2.3-6.2 0-11.5-4.1-13.4-9.8l-7.9 6.1C6.6 42.6 14.6 48 24 48z" />
      </svg>
      {t("Google로 계속하기")}
    </a>
  );
}

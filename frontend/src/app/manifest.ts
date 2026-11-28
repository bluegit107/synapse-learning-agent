import type { MetadataRoute } from "next";

// 홈 화면에 설치(PWA, B) — 태블릿에서 주소창 없이 앱처럼. 설치 조건은 이 매니페스트 + HTTPS(tailscale serve)뿐이라
// 서비스 워커는 두지 않는다(오프라인 복습 캐시는 다음 단계). 바탕은 오프화이트, 시작은 로비.
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Synapse",
    short_name: "Synapse",
    description: "강의자료·수업 녹음으로 공부하는 노트북", // i18n-ignore
    start_url: "/",
    scope: "/",
    display: "standalone",
    orientation: "any",
    background_color: "#FAF9F6",
    theme_color: "#FAF9F6",
    icons: [
      { src: "/brand/official/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/brand/official/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/brand/official/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}

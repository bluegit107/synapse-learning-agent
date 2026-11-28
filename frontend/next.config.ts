import type { NextConfig } from "next";

// 공개 시연(임시 터널): 주소 하나로 화면과 API를 같이 연다 — /api/* 를 백엔드로 넘기고
// NEXT_PUBLIC_API_BASE=/api 로 빌드·실행한다. 같은 출처라 로그인 쿠키(SameSite=Lax)·CORS 문제가 없다.
const proxy = process.env.API_PROXY_TARGET;

const nextConfig: NextConfig = {
  // Docker 배포용 최소 서버(.next/standalone/server.js)를 만든다 — node_modules 없이 뜬다.
  output: "standalone",
  // 개발 서버를 임시 터널 주소로 열 때 _next 자원 요청을 막지 않게(Next 개발 서버의 교차 출처 차단)
  allowedDevOrigins: ["*.trycloudflare.com"],
  // 개발 서버 왼쪽 아래 "N" 표시를 끈다 — 녹화·공개 데모 화면에 개발 도구가 보이지 않게(오류 오버레이는 그대로 뜬다)
  devIndicators: false,
  // 기본 보안 헤더(14·배포 강의 점검, 11-25) — 다른 사이트가 이 화면을 몰래 띄우기(클릭재킹)·MIME 추측·주소 유출을 막는다.
  // 같은 출처 iframe(PDF 미리보기 등)은 허용(SAMEORIGIN). CSP는 PDF 뷰어·워커가 깨질 수 있어 아직 넣지 않는다
  headers: async () => [{
    source: "/:path*",
    headers: [
      { key: "X-Frame-Options", value: "SAMEORIGIN" },
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "same-origin" },
    ],
  }],
  ...(proxy ? {
    rewrites: async () => [{ source: "/api/:path*", destination: `${proxy}/:path*` }],
    experimental: {
      // 프록시 기본값은 본문 10MB·응답 대기 30초 — 10MB 넘는 강의 PDF가 500(socket hang up)으로 끊겼다(11-16 데스크탑 점검).
      // 백엔드 업로드 상한(main.py MAX_REQUEST_BYTES 21MB)과 맞추고, 오래 걸리는 동기 LLM 요청·조용한 SSE 구간도 5분까지 기다린다
      proxyClientMaxBodySize: "21mb",
      proxyTimeout: 300_000,
    },
  } : {}),
};

export default nextConfig;

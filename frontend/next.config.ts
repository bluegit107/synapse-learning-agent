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
  ...(proxy ? { rewrites: async () => [{ source: "/api/:path*", destination: `${proxy}/:path*` }] } : {}),
};

export default nextConfig;

// 로그인·동의 뒤 돌아갈 곳(?next=) — 같은 출처의 경로만 받는다.
// "/" 로 시작하고 "//"가 아닌지 보는 것만으로는 "/\evil.com"이 통과한다(브라우저 URL 파서가 \를 /로 바꿔 외부 출처가 된다).
// URL로 실제로 풀어서 출처가 같을 때만 경로·쿼리·해시를 돌려준다(코드 리뷰 2026-10-12).
export function safeNext(raw: string | null, origin: string): string | null {
  if (!raw || !raw.startsWith("/")) return null;
  try {
    const u = new URL(raw, origin);
    return u.origin === origin ? u.pathname + u.search + u.hash : null;
  } catch {
    return null;
  }
}

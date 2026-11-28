// 로그인 화면에서 고른 요금제를 잠깐 들고 있기(sessionStorage) — lib/auth-context가 로그인 뒤 계정에 남긴다.
// 표시 정보(lib/plans.ts)와 따로 둔다: 저 파일은 i18n을 쓰고 i18n은 auth-context를 쓰므로, auth-context가 저 파일을 부르면 순환한다.
export type PlanId = "beta" | "plus" | "pro";

const KEY = "syn.plan";

export function rememberPlan(id: PlanId): void {
  try {
    sessionStorage.setItem(KEY, id);
  } catch {
    // 저장소를 못 쓰는 브라우저 — 고른 값만 잃는다
  }
}

export function takeRememberedPlan(): PlanId | null {
  try {
    const v = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    return v === "beta" || v === "plus" || v === "pro" ? v : null;
  } catch {
    return null;
  }
}

export function peekRememberedPlan(): PlanId | null {
  try {
    const v = sessionStorage.getItem(KEY);
    return v === "beta" || v === "plus" || v === "pro" ? v : null;
  } catch {
    return null;
  }
}

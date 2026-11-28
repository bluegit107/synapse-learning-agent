"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, setAccessRequiredHandler, setAccessToken, setSessionExpiredHandler } from "./api";
import { takeRememberedPlan } from "./plan-choice";
import type { ConsentOut, UserOut } from "./types";

// 이용 코드가 필요한데 아직 없는 계정인가 — RequireAuth가 코드 입력 화면으로 보낸다
export function needsAccess(user: UserOut | null): boolean {
  return !!user?.access && user.access.required && !user.access.active;
}

// 로그인 화면에서 고른 요금제가 있으면 계정에 남긴다(결제 전 관심 표시). 실패해도 로그인은 그대로
async function loadUser(): Promise<UserOut> {
  const plan = takeRememberedPlan();
  if (plan) {
    try {
      return await api.updateSettings({ requested_plan: plan });
    } catch {
      // 아래에서 그냥 읽는다
    }
  }
  return api.me();
}

interface AuthState {
  user: UserOut | null;
  loading: boolean; // 초기 실키 리프레시 진행 중
  consent: ConsentOut | null; // 외부 AI 전송 동의 — 로그인 뒤 불러온다
  refreshConsent: () => Promise<void>;
  refreshUser: () => Promise<void>; // 이용 코드 등록 뒤·권한이 끊겼을 때 계정 상태를 다시 읽는다
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, displayName?: string, accessCode?: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [consent, setConsent] = useState<ConsentOut | null>(null);
  const didInit = useRef(false);
  const userRef = useRef<UserOut | null>(null);
  useEffect(() => {
    userRef.current = user;
  }, [user]);

  useEffect(() => {
    // refresh까지 실패하면(쿠키 만료·폐기) 로그인 상태를 비운다 → RequireAuth가 /login으로 보낸다.
    setSessionExpiredHandler(() => {
      setUser(null);
      setConsent(null);
    });
    // 이미 잠긴 것을 아는 계정이면 다시 읽지 않는다 — 쓰던 중에 권한이 끊긴 경우에만 한 번 읽어 /access로 보낸다
    setAccessRequiredHandler(() => {
      if (!needsAccess(userRef.current)) void refreshUser();
    });
    return () => {
      setSessionExpiredHandler(null);
      setAccessRequiredHandler(null);
    };
  }, []);

  useEffect(() => {
    // React Strict Mode(개발 모드)가 effect를 마운트→클린업→마운트로 두 번 실행한다.
    // 가드 없이 두면 /auth/refresh가 동시에 두 번 나가고, 회전(rotation)의 재사용 탐지가
    // 두 번째 호출을 탈취로 오인해 family 전체를 폐기해버린다(실제로 겪은 버그) — ref로 한 번만 돌게 막는다.
    if (didInit.current) return;
    didInit.current = true;

    // 새로고침 직후: access token은 메모리에만 있었으니 사라졌다.
    // httpOnly 쿠키에 refresh가 살아있으면 조용히 재발급받는다.
    (async () => {
      const ok = await api.silentRefresh();
      if (ok) {
        try {
          setUser(await loadUser());
          await refreshConsent();
        } catch {
          setAccessToken(null);
        }
      }
      setLoading(false);
    })();
  }, []);

  async function refreshConsent() {
    try {
      const rows = await api.consents();
      setConsent(rows.find((r) => r.kind === "llm_third_party") ?? null);
    } catch {
      setConsent(null);
    }
  }

  async function refreshUser() {
    try {
      const fresh = await api.me();
      // 바뀐 것이 없으면 같은 객체를 둔다 — user에 걸린 effect가 다시 돌지 않게(403 → 다시 읽기 → 다시 호출 고리를 끊는다)
      setUser((prev) => (prev && JSON.stringify(prev) === JSON.stringify(fresh) ? prev : fresh));
    } catch {
      // 401이면 세션 만료 처리가 따로 돈다
    }
  }

  async function login(email: string, password: string) {
    const tokens = await api.login(email, password);
    setAccessToken(tokens.access_token);
    setUser(await loadUser());
    await refreshConsent();
  }

  async function register(email: string, password: string, displayName?: string, accessCode?: string) {
    const tokens = await api.register(email, password, displayName, accessCode);
    setAccessToken(tokens.access_token);
    setUser(await loadUser());
    await refreshConsent();
  }

  async function logout() {
    try {
      await api.logout();
    } finally {
      setAccessToken(null);
      setUser(null);
      setConsent(null);
    }
  }

  return (
    <AuthContext.Provider value={{ user, loading, consent, refreshConsent, refreshUser, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

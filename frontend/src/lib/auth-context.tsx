"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, setAccessToken, setSessionExpiredHandler } from "./api";
import type { ConsentOut, UserOut } from "./types";

interface AuthState {
  user: UserOut | null;
  loading: boolean; // 초기 실키 리프레시 진행 중
  consent: ConsentOut | null; // 외부 AI 전송 동의 — 로그인 뒤 불러온다
  refreshConsent: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, displayName?: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [consent, setConsent] = useState<ConsentOut | null>(null);
  const didInit = useRef(false);

  useEffect(() => {
    // refresh까지 실패하면(쿠키 만료·폐기) 로그인 상태를 비운다 → RequireAuth가 /login으로 보낸다.
    setSessionExpiredHandler(() => {
      setUser(null);
      setConsent(null);
    });
    return () => setSessionExpiredHandler(null);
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
          setUser(await api.me());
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

  async function login(email: string, password: string) {
    const tokens = await api.login(email, password);
    setAccessToken(tokens.access_token);
    setUser(await api.me());
    await refreshConsent();
  }

  async function register(email: string, password: string, displayName?: string) {
    const tokens = await api.register(email, password, displayName);
    setAccessToken(tokens.access_token);
    setUser(await api.me());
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
    <AuthContext.Provider value={{ user, loading, consent, refreshConsent, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

"use client";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { needsAccess, useAuth } from "@/lib/auth-context";
import { useT } from "@/i18n";

// 로그인하지 않았으면 /login, 로그인했지만 이용 코드가 없으면 /access(alembic 0030)로 보낸다.
// 화면만 막는 것이 아니다 — 서버가 같은 계정의 모든 기능 호출을 403으로 거절한다(backend api/deps.require_access).
export function RequireAuth({ children }: { children: ReactNode }) {
  const t = useT();
  const { user, loading } = useAuth();
  const router = useRouter();
  const locked = needsAccess(user);

  useEffect(() => {
    if (loading) return;
    if (!user) router.replace("/login");
    else if (locked) router.replace("/access");
  }, [loading, user, locked, router]);

  if (loading) return <p className="hint">{t("불러오는 중...")}</p>;
  if (!user || locked) return null;
  return <>{children}</>;
}

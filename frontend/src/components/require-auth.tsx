"use client";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { useAuth } from "@/lib/auth-context";
import { useT } from "@/i18n";

export function RequireAuth({ children }: { children: ReactNode }) {
  const t = useT();
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
  }, [loading, user, router]);

  if (loading) return <p className="hint">{t("불러오는 중...")}</p>;
  if (!user) return null;
  return <>{children}</>;
}

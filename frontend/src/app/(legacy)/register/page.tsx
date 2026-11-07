"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useAuth } from "@/lib/auth-context";
import { api, ApiError } from "@/lib/api";
import { tk, useT } from "@/i18n";

export default function RegisterPage() {
  const t = useT();
  const { register } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // 비밀번호 가입은 개발 환경에서만 열린다 — 운영에서는 로그인(구글)으로 보낸다
  useEffect(() => {
    api.providers().then((p) => !p.password && router.replace("/login"), () => router.replace("/login"));
  }, [router]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await register(email, password, displayName || undefined);
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError(tk("가입에 실패했습니다. 이미 등록된 이메일일 수 있습니다."));
      } else {
        setError(tk("가입에 실패했습니다. 비밀번호는 8자 이상이어야 합니다."));
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-card">
      <span className="auth-mark" aria-hidden />
      <h1>{t("회원가입")}</h1>
      <form className="form" onSubmit={onSubmit}>
        <label>
          {t("이메일")}
          <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          {t("이름(선택)")}
          <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </label>
        <label>
          {t("비밀번호 (8자 이상)")}
          <input
            type="password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {error && <p className="error-text">{t(error)}</p>}
        <button className="btn" type="submit" disabled={submitting}>
          {submitting ? t("가입 중...") : t("가입하기")}
        </button>
      </form>
      <p className="hint" style={{ marginTop: 16 }}>
        {t("이미 계정이 있으신가요?")} <Link href="/login">{t("로그인")}</Link>
      </p>
    </div>
  );
}

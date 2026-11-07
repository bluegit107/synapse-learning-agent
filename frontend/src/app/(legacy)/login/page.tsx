"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { GoogleButton } from "@/components/google-button";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { tk, useT } from "@/i18n";
import type { AuthProvidersOut } from "@/lib/types";
import { safeNext } from "@/lib/safe-next";

// 로그인 — 신원 확인은 구글에 맡긴다. 이메일+비밀번호 폼은 개발 환경에서만 보인다(auth/providers).
const GOOGLE_ERRORS: Record<string, string> = {
  google_cancelled: tk("구글 로그인이 취소되었습니다."),
  google_failed: tk("구글 로그인에 실패했습니다. 다시 시도해 주세요."),
  registration_closed: tk("지금은 새 계정을 만들 수 없습니다. 이미 있는 계정으로 로그인해 주세요."),
};

export default function LoginPage() {
  const t = useT();
  const { user, loading, login } = useAuth();
  const router = useRouter();
  const [providers, setProviders] = useState<AuthProvidersOut | null>(null);
  const [next, setNext] = useState("/");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    // useSearchParams는 정적 렌더에 Suspense 경계를 요구한다 — 한 번만 읽으면 되니 location에서 직접 읽는다
    const q = new URLSearchParams(window.location.search);
    const n = q.get("next");
    const safe = safeNext(n, window.location.origin);
    if (safe) setNext(safe);
    const err = q.get("error");
    if (err) setError(GOOGLE_ERRORS[err] ?? GOOGLE_ERRORS.google_failed);
    api.providers().then(setProviders, () => setProviders({ google: false, password: false }));
  }, []);

  // 이미 로그인돼 있으면(구글 콜백 직후 포함) 바로 보낸다
  useEffect(() => {
    if (!loading && user) router.replace(next);
  }, [loading, user, next, router]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(email, password);
      router.replace(next);
    } catch (err) {
      // 계정 열거 방지 — 이유를 구분해 보여주지 않는다. 단 422는 서버가 형식만 보고 거절한 것(계정과 무관)이라
      // "비밀번호가 틀렸다"고 하면 헷갈린다 — 자동 완성이 이메일을 두 번 붙인 경우를 실제로 겪었다(2026-10-14)
      setError(err instanceof ApiError && err.status === 422
        ? tk("이메일 형식을 확인해 주세요.")
        : tk("이메일 또는 비밀번호가 올바르지 않습니다."));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-card">
      <span className="auth-mark" aria-hidden />
      <h1>{t("로그인")}</h1>
      {providers === null ? (
        <p className="hint">{t("불러오는 중...")}</p>
      ) : (
        <>
          {providers.google && <GoogleButton next={next} />}
          {!providers.google && !providers.password && (
            <p className="error-text">{t("사용할 수 있는 로그인 방법이 설정되지 않았습니다. 관리자에게 문의하세요.")}</p>
          )}
          {providers.password && (
            <>
              {providers.google && <div className="auth-divider">{t("개발용 계정")}</div>}
              <form className="form" onSubmit={onSubmit}>
                <label>
                  {t("이메일")}
                  <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
                </label>
                <label>
                  {t("비밀번호")}
                  <input type="password" required value={password} onChange={(e) => setPassword(e.target.value)} />
                </label>
                <button className="btn" type="submit" disabled={submitting}>
                  {submitting ? t("로그인 중...") : t("로그인")}
                </button>
              </form>
              {providers.registration !== false && (
                <p className="hint" style={{ marginTop: 16 }}>
                  {t("계정이 없으신가요?")} <Link href="/register">{t("회원가입")}</Link>
                </p>
              )}
            </>
          )}
          {error && <p className="error-text" role="alert">{t(error)}</p>}
          {providers.google && (
            <p className="hint" style={{ marginTop: 16 }}>
              {t("비밀번호를 따로 만들지 않습니다. 구글이 확인한 이메일로 로그인하고, Synapse는 이메일·이름만 받습니다.")}{" "}
              <Link href="/privacy">{t("개인정보 처리 안내")}</Link>
            </p>
          )}
        </>
      )}
    </div>
  );
}

"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useAuth } from "@/lib/auth-context";
import { api, ApiError } from "@/lib/api";
import { tk, useT } from "@/i18n";

// 가입 실패 사유 → 화면 문구. 이메일 중복은 계정 열거를 피하려 뭉뚱그린다
function signupError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 409) return tk("가입에 실패했습니다. 이미 등록된 이메일일 수 있습니다.");
    if (err.status === 400 && err.message === "invalid_access_code") return tk("이용 코드가 올바르지 않습니다. 코드를 비우고 가입한 뒤 나중에 등록할 수도 있습니다.");
    if (err.status === 429) return tk("지금은 새 계정을 만들 수 없습니다. 잠시 뒤 다시 시도해 주세요.");
    if (err.status === 403) return tk("지금은 새 계정을 만들 수 없습니다. 이미 있는 계정으로 로그인해 주세요.");
  }
  return tk("가입에 실패했습니다. 비밀번호는 8자 이상이어야 합니다.");
}

export default function RegisterPage() {
  const t = useT();
  const { register } = useAuth();
  const router = useRouter();
  const [agree, setAgree] = useState(false);   // 만 14세 이상 + 약관·개인정보 안내 확인(11-28 법·정책 검토)
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [code, setCode] = useState("");
  const [withCode, setWithCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // 비밀번호 가입은 서버가 켠 환경에서만 열린다 — 아니면 로그인(구글)으로 보낸다
  useEffect(() => {
    api.providers().then((p) => {
      if (!p.password || p.registration === false) router.replace("/login");
      setWithCode(p.access_codes === true);
    }, () => router.replace("/login"));
  }, [router]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await register(email, password, displayName || undefined, code.trim() || undefined);
      router.replace("/");   // 코드 없이 가입했으면 RequireAuth가 /access로 돌린다
    } catch (err) {
      setError(signupError(err));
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
          <input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          {t("이름(선택)")}
          <input autoComplete="name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </label>
        <label>
          {t("비밀번호 (8자 이상)")}
          <input
            type="password"
            required
            minLength={8}
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {withCode && (
          <label>
            {t("이용 코드(선택)")}
            <input
              className="access-code-input"
              placeholder="SYN-XXXX-XXXX-XXXX"
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              maxLength={32}
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </label>
        )}
        <label className="hint" style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
          <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} required />
          <span>
            {t("만 14세 이상이며")} <Link href="/terms">{t("이용약관")}</Link>{t("과")} <Link href="/privacy">{t("개인정보 처리 안내")}</Link>{t("를 확인했습니다.")}
          </span>
        </label>
        {error && <p className="error-text" role="alert">{t(error)}</p>}
        <button className="btn" type="submit" disabled={submitting || !agree}>
          {submitting ? t("가입 중...") : t("가입하기")}
        </button>
      </form>
      <p className="hint" style={{ marginTop: 16 }}>
        {t("이미 계정이 있으신가요?")} <Link href="/login">{t("로그인")}</Link>
      </p>
    </div>
  );
}

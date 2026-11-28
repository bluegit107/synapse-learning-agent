"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { PlanCards } from "@/components/auth/plan-cards";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { api, ApiError } from "@/lib/api";
import { needsAccess, useAuth } from "@/lib/auth-context";
import { tk, useT } from "@/i18n";
import type { PlanId } from "@/lib/plan-choice";

// 이용 코드 입력(alembic 0030) — 로그인은 했지만 아직 코드가 없는 계정이 보는 유일한 화면.
// 코드를 등록하면 서버가 이 계정의 기능 호출을 받기 시작한다. 요금제를 고르면 계정에 남는다(결제 없음 — 관심 표시).

// 입력을 SYN-XXXX-XXXX-XXXX 모양으로 — 붙여 넣은 소문자·공백·줄표 없는 코드도 받는다(서버도 같은 정규화를 한다)
function formatCode(raw: string): string {
  let s = raw.toUpperCase().replace(/[^A-Z0-9]/g, "");
  const prefixed = s.startsWith("SYN");
  if (prefixed) s = s.slice(3);
  s = s.slice(0, 12);
  const groups = s.match(/.{1,4}/g) ?? [];
  return (prefixed || s.length > 0 ? ["SYN", ...groups] : groups).join("-");
}

export default function AccessPage() {
  const t = useT();
  const { user, loading, logout, refreshUser } = useAuth();
  const router = useRouter();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);
  const [plan, setPlan] = useState<PlanId>("beta");

  useEffect(() => {
    if (loading) return;
    if (!user) router.replace("/login");
    else if (!needsAccess(user) && !done) router.replace("/");   // 이미 쓸 수 있는 계정은 볼 일이 없다
  }, [loading, user, done, router]);

  useEffect(() => {
    if (user?.requested_plan) setPlan(user.requested_plan);
  }, [user?.requested_plan]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const out = await api.redeemAccess(code);
      if (!out.active) throw new ApiError(400, "invalid_access_code");
      setDone(true);
      await refreshUser();
      window.setTimeout(() => router.replace("/"), 900);   // 열림 표시를 잠깐 보여 준다
    } catch (err) {
      setError(err instanceof ApiError && err.status === 429
        ? tk("코드를 너무 많이 틀렸습니다. 15분 뒤 다시 시도해 주세요.")
        : tk("이용 코드가 올바르지 않습니다. 만료됐거나 이미 다 쓴 코드일 수 있습니다."));
    } finally {
      setSubmitting(false);
    }
  }

  function pickPlan(id: PlanId) {
    setPlan(id);
    api.updateSettings({ requested_plan: id }).catch(() => {});   // 관심 표시일 뿐 — 실패해도 화면은 그대로
  }

  if (loading || !user) return <p className="hint">{t("불러오는 중...")}</p>;

  return (
    <div className="auth-split">
      <div className="auth-card">
        <span className="auth-mark" aria-hidden />
        <h1>
          {t("이용 코드")}{" "}
          <InfoTip label={t("이용 코드")}>
            {t("지금은 비공개 베타입니다. 운영자에게 받은 코드를 한 번 등록하면 이 계정에서 모든 기능이 열립니다. 코드가 없으면 계정은 유지되지만 기능은 쓸 수 없습니다.")}
          </InfoTip>
        </h1>
        {done ? (
          <p className="access-account" role="status">
            <Icon name="check" size={16} /> {t("등록했습니다. 이동합니다…")}
          </p>
        ) : (
          <form className="form" onSubmit={onSubmit}>
            <label>
              {t("코드")}
              <input
                className="access-code-input"
                placeholder="SYN-XXXX-XXXX-XXXX"
                required
                autoFocus
                autoComplete="off"
                autoCapitalize="characters"
                spellCheck={false}
                inputMode="text"
                value={code}
                onChange={(e) => setCode(formatCode(e.target.value))}
              />
            </label>
            {error && <p className="error-text" role="alert">{t(error)}</p>}
            <button className="btn" type="submit" disabled={submitting || code.replace(/[^A-Z0-9]/g, "").length < 12}>
              <Icon name="lock" size={15} /> {submitting ? t("확인 중...") : t("등록")}
            </button>
          </form>
        )}
        <p className="access-account">
          <Icon name="user" size={14} /> {user.email}
          <button type="button" className="btn-ghost" onClick={() => void logout().then(() => router.replace("/login"))}>
            <Icon name="logout" size={14} /> {t("로그아웃")}
          </button>
        </p>
      </div>
      <section className="auth-aside" aria-label={t("요금제")}>
        <h2>
          {t("요금제")}{" "}
          <InfoTip label={t("요금제")}>
            {t("지금은 비공개 베타입니다. 계정은 누구나 만들 수 있지만, 이용 코드를 등록해야 기능이 열립니다. Plus·Pro는 준비 중이며 결제는 아직 받지 않습니다 — 고르면 출시 때 알려 드립니다.")}
          </InfoTip>
        </h2>
        <p className="hint">{t("Plus·Pro를 고르면 출시 알림 대상으로 남습니다.")}</p>
        <PlanCards value={plan} onChange={pickPlan} />
      </section>
    </div>
  );
}

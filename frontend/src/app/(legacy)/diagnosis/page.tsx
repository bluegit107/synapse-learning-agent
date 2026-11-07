"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { RequireAuth } from "@/components/require-auth";
import { tk, useI18n, useT } from "@/i18n";
import { api } from "@/lib/api";
import { stashSession } from "@/lib/review-session";
import type { CohortOut, IsolatedNodeOut } from "@/lib/types";

const KIND_LABEL: Record<string, string> = { weak: tk("취약"), isolated: tk("고립"), healthy: tk("건강") };

function CohortList() {
  const router = useRouter();
  const { locale, t } = useI18n();
  const [cohorts, setCohorts] = useState<CohortOut[] | null>(null);
  const [isolated, setIsolated] = useState<IsolatedNodeOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.cohorts(), api.isolated()])
      .then(([c, iso]) => {
        setCohorts(c);
        setIsolated(iso);
      })
      .catch(() => setError(tk("그래프 지표를 불러오지 못했습니다. 문서를 먼저 업로드해보세요.")));
  }, []);

  async function startCohortSession(community: number, label: string) {
    try {
      const session = await api.sessionFromCohort(community);
      if (session.card_ids.length === 0) {
        setNotice(t("이 노드군에는 아직 카드가 없습니다. 문서를 더 올리면 카드가 자동 생성됩니다."));
        return;
      }
      stashSession({ source: "cohort", label, card_ids: session.card_ids });
      router.push("/review");
    } catch {
      setNotice(t("복습 세션을 만들지 못했습니다. 잠시 후 다시 시도하세요."));
    }
  }

  async function startIsolatedSession() {
    try {
      const session = await api.sessionFromIsolated();
      if (session.card_ids.length === 0) {
        setNotice(t("고립 개념에 대한 카드가 아직 없습니다."));
        return;
      }
      stashSession({ source: "isolated", label: tk("고립 개념"), card_ids: session.card_ids });
      router.push("/review");
    } catch {
      setNotice(t("복습 세션을 만들지 못했습니다. 잠시 후 다시 시도하세요."));
    }
  }

  if (error) return <p className="error-text">{t(error)}</p>;
  if (cohorts === null || isolated === null) return <p className="hint">{t("불러오는 중...")}</p>;

  return (
    <div>
      {notice && <p className="notice" role="status">{notice}</p>}
      <h2>{t("노드군 (취약도 우선)")}</h2>
      {cohorts.length === 0 ? (
        <p className="hint">{t("아직 그래프 지표가 계산되지 않았습니다. 문서를 업로드하면 자동으로 계산됩니다.")}</p>
      ) : (
        cohorts.map((c) => (
          <div
            key={c.community}
            className={c.kind === "isolated" ? "card suggestion" : "card"}
            style={{ cursor: "pointer" }}
            onClick={() => startCohortSession(c.community, c.label)}
          >
            <p className="card-title">
              {c.kind === "isolated" && <span className="badge-isolated">{t("[고립]")} </span>}
              {c.label}
            </p>
            <p className="hint">
              {t("{kind} · 개념 {size}개 · 카드 {cards}개 · 취약카드 {weak}개", {
                kind: KIND_LABEL[c.kind] ? t(KIND_LABEL[c.kind]) : "",
                size: c.size,
                cards: c.card_count,
                weak: c.weak_card_count,
              })}
            </p>
            <div className="fragility-bar">
              <span style={{ width: `${Math.round(c.avg_fragility * 100)}%` }} />
            </div>
            <p className="hint">
              {t("취약도 {pct}% · {date} 기준", {
                pct: (c.avg_fragility * 100).toFixed(0),
                date: new Date(c.computed_at).toLocaleString(locale === "en" ? "en-US" : "ko-KR"),
              })}
            </p>
          </div>
        ))
      )}

      <h2>{t("고립 개념")}</h2>
      <p className="hint">{t("다른 개념과 아직 연결되지 않은 개념입니다 — 잊은 것이 아니라 끊긴 것입니다.")}</p>
      {isolated.length === 0 ? (
        <p className="hint">{t("고립된 개념이 없습니다.")}</p>
      ) : (
        <>
          <div className="btn-row" style={{ margin: "8px 0" }}>
            <button className="btn" type="button" onClick={startIsolatedSession}>
              {t("고립 개념 복습 시작")}
            </button>
          </div>
          <ul>
            {isolated.map((n) => (
              <li key={n.entity_id}>{n.name}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

export default function DiagnosisPage() {
  const t = useT();
  return (
    <RequireAuth>
      <h1>{t("진단")}</h1>
      <CohortList />
    </RequireAuth>
  );
}

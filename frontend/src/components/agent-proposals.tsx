"use client";

import { useState } from "react";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import type { PlanSuggestion } from "@/lib/types";

// 에이전트 제안(0040) — 에이전트는 할 일을 직접 만들지 못하고 여기 올린다. "추가"를 눌러야 할 일이 생긴다(HITL).
// 질문칸 답 아래와 할 일 페이지 위쪽에 같은 카드가 뜬다. 결정한 제안은 다시 바꿀 수 없다(서버가 409).
export function AgentProposals({
  items, onDecided, compact,
}: {
  items: PlanSuggestion[];
  onDecided?: (s: PlanSuggestion) => void;
  compact?: boolean;
}) {
  const t = useT();
  const [state, setState] = useState<Record<string, PlanSuggestion>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!items.length) return null;

  async function decide(id: string, action: "apply" | "dismiss") {
    setBusy(id);
    setError(null);
    try {
      const out = action === "apply" ? await api.applySuggestion(id) : await api.dismissSuggestion(id);
      setState((s) => ({ ...s, [id]: out }));
      onDecided?.(out);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 409 ? t("이미 처리된 제안입니다.") : t("처리하지 못했습니다. 다시 시도해 주세요."));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className={`agent-proposals${compact ? " compact" : ""}`} aria-label={t("에이전트 제안")}>
      <h3>
        <Icon name="sparkle" size={14} /> {t("에이전트 제안")}
        <span className="hint"> · {t("추가를 눌러야 할 일이 생깁니다")}</span>
      </h3>
      <ul>
        {items.map((p) => {
          const cur = state[p.id] ?? p;
          return (
            <li key={p.id} className={`status-${cur.status}`}>
              {cur.ops.map((op, i) => (
                <div key={i} className="agent-proposal-op">
                  <strong>{op.title}</strong>
                  <span className="hint">
                    {op.due_date && ` · ${t("마감 {d}", { d: op.due_date })}`}
                    {op.source && ` · ${op.source.name}`}
                    {op.entity && ` · ${op.entity.name}`}
                    {op.milestone && ` · ${op.milestone.name}`}
                  </span>
                </div>
              ))}
              {cur.status === "pending" ? (
                <div className="agent-proposal-actions">
                  <button type="button" className="btn" disabled={busy === p.id} onClick={() => void decide(p.id, "apply")}>
                    <Icon name="plus" size={14} /> {t("할 일에 추가")}
                  </button>
                  <button type="button" className="btn-ghost" disabled={busy === p.id} onClick={() => void decide(p.id, "dismiss")}>
                    {t("무시")}
                  </button>
                </div>
              ) : (
                <span className="hint">{cur.status === "applied" ? t("할 일에 추가했습니다") : t("무시했습니다")}</span>
              )}
            </li>
          );
        })}
      </ul>
      {error && <p className="error-text" role="alert">{error}</p>}
    </section>
  );
}

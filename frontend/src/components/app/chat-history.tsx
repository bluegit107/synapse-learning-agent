"use client";

// 지난 대화(2026-11-01) — 새 화면에서 질문·답을 다시 볼 수 없었다. 실행 기록(assistant_runs)은 늘 남고 있었으니 그 자리(로비·노트북)의
// 세션 목록을 보여 주고, 고르면 저장된 응답 그대로 다시 연다(LLM을 다시 부르지 않는다). 도구 호출·비용은 설정 › 실행 기록.
import { useEffect, useState } from "react";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { AssistantResponse, AssistantSession } from "@/lib/types";

export interface PastTurn { question: string; response: AssistantResponse }

export async function loadSession(sessionId: string): Promise<PastTurn[]> {
  const page = await api.assistantRuns({ sessionId, limit: 50 });
  const runs = [...page.items].reverse();   // 오래된 것부터
  const details = await Promise.all(runs.map((r) => api.assistantRun(r.id)));
  return details.filter((d) => d.response).map((d) => ({ question: d.question, response: d.response! }));
}

export function ChatHistory({ scope, collectionId, current, onPick, onNew }: {
  scope: "lobby" | "notebook";
  collectionId?: string;
  current: string | null;
  onPick: (sessionId: string) => void;
  onNew: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AssistantSession[] | null>(null);
  useEffect(() => {
    if (!open) return;
    api.assistantSessions(30, { scope, collection: collectionId }).then(setItems, () => setItems([]));
  }, [open, scope, collectionId]);
  return (
    <span data-ui className="relative">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={t("지난 대화")} title={t("지난 대화")}
        className="grid size-8 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink">
        <Icon name="clock" size={15} />
      </button>
      {open && (
        <div className="absolute top-9 right-0 z-30 flex max-h-80 w-72 flex-col overflow-hidden rounded-md border border-line bg-surface shadow-[0_8px_24px_rgb(0_0_0/0.1)]">
          <button type="button" onClick={() => (setOpen(false), onNew())}
            className="flex items-center gap-2 border-b border-line px-3 py-2 text-left text-meta text-ink hover:bg-sunken">
            <Icon name="plus" size={13} /> {t("새 대화")}
          </button>
          <ul className="min-h-0 flex-1 overflow-y-auto p-1">
            {items === null ? <li className="px-2 py-2 text-meta text-ink-faint">…</li>
              : items.length === 0 ? <li className="px-2 py-2 text-meta text-ink-faint">{t("지난 대화 없음")}</li>
                : items.map((s) => (
                  <li key={s.id}>
                    <button type="button" onClick={() => (setOpen(false), onPick(s.id))}
                      className={`flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-meta hover:bg-sunken ${current === s.id ? "bg-sunken" : ""}`}>
                      <span className="min-w-0 flex-1 truncate text-ink">{s.title}</span>
                      <span className="flex-none text-micro text-ink-faint tabular-nums">
                        {s.runs > 1 ? `${s.runs} · ` : ""}{new Date(s.updated_at).toLocaleDateString([], { month: "numeric", day: "numeric" })}
                      </span>
                    </button>
                  </li>
                ))}
          </ul>
        </div>
      )}
    </span>
  );
}

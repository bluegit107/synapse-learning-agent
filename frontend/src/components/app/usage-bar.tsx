"use client";

// 통합 AI 사용량 — Claude·ChatGPT 구독처럼 금액 대신 % 막대와 초기화 시각. 스튜디오 생성·문서 처리·질문이 같은 한도를 쓴다.
// 만들어 둔 것 보기·복습·필기는 한도와 무관하다(ⓘ).
import { useEffect, useState } from "react";
import { InfoTip } from "@/components/info-tip";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { UsageLimitsOut } from "@/lib/types";

export function useUsageLimits(refreshKey: unknown = 0): UsageLimitsOut | null {
  const [lim, setLim] = useState<UsageLimitsOut | null>(null);
  useEffect(() => {
    api.usageLimits().then(setLim, () => setLim(null));
  }, [refreshKey]);
  return lim;
}

function resetLabel(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
}

function Bar({ label, pct, reset }: { label: string; pct: number; reset: string }) {
  const t = useT();
  return (
    <div className="flex items-center gap-2" title={reset ? t("{t} 초기화", { t: reset }) : undefined}>
      <span className="w-10 flex-none text-micro text-ink-faint">{label}</span>
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-sunken">
        <div className={cn("h-full rounded-full transition-[width] duration-(--dur-slow)", pct >= 90 ? "bg-state-weak" : pct >= 70 ? "bg-state-due" : "bg-ink-muted")}
          style={{ width: `${Math.max(pct > 0 ? 2 : 0, Math.min(100, pct))}%` }} />
      </div>
      <span className="w-9 flex-none text-right text-micro text-ink-muted tabular-nums">{Math.round(pct)}%</span>
    </div>
  );
}

export function UsageBar({ limits, className }: { limits: UsageLimitsOut | null; className?: string }) {
  const t = useT();
  if (!limits || !limits.enabled) return null;
  return (
    <div data-ui className={cn("flex items-start gap-2", className)}>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <Bar label={t("5시간")} pct={limits.window_pct} reset={resetLabel(limits.window_resets_at)} />
        <Bar label={t("이번 주")} pct={limits.week_pct} reset={resetLabel(limits.week_resets_at)} />
      </div>
      <InfoTip size={13} label={t("AI 사용량")}>
        {t("생성·문서 처리·질문이 같은 한도를 씁니다. 5시간 한도는 첫 사용부터 5시간 뒤, 주간 한도는 7일 뒤 초기화됩니다. 만들어 둔 퀴즈·복습·필기는 한도와 관계없습니다.")}
      </InfoTip>
    </div>
  );
}

// 한도에 닿아 만들기·처리가 잠겼을 때 — 잠긴 이유와 먼저 풀리는 시각(실측: 퀴즈 '만들기'가 이유 없이 회색이었다)
export function LimitNotice({ limits, className }: { limits: UsageLimitsOut | null; className?: string }) {
  const t = useT();
  if (!limits?.enabled || !limits.blocked) return null;
  const resets = [limits.window_pct >= 100 ? limits.window_resets_at : null, limits.week_pct >= 100 ? limits.week_resets_at : null]
    .filter((x): x is string => !!x).sort().pop() ?? null;
  return (
    <p data-ui className={cn("text-meta text-state-weak", className)}>
      {t("사용량 한도")}{resets ? ` · ${t("{t} 초기화", { t: resetLabel(resets) })}` : ""}
    </p>
  );
}

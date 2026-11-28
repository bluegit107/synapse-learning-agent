"use client";

// 관리 화면(-8, 2026-11-28) — 사용자 피드백용 읽기 전용 현황 한 장: 사용자·이용 코드·비용(오늘·7일·30일·하루 상한)·기능별 비용·
// 14일 비용 막대·비용 많은 사용자(이메일 가림)·실패. 쓰기는 없다(코드 발급·회수는 devtools/access_codes 명령).
import { useEffect, useState, type ReactNode } from "react";
import { AppBar } from "@/components/app/app-bar";
import { useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import type { AdminCostRow, AdminOverviewOut } from "@/lib/types";

const usd = (v: number) => `$${v < 1 ? v.toFixed(3) : v.toFixed(2)}`;

function Tile({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="rounded-[14px] border border-line bg-surface p-4">
      <div className="text-meta text-ink-muted">{label}</div>
      <div className="mt-1 text-title font-semibold tabular-nums">{value}</div>
      {sub && <div className="mt-1 text-micro text-ink-faint tabular-nums">{sub}</div>}
    </div>
  );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-[14px] border border-line bg-surface p-4">
      <h2 className="mb-3 text-ui font-semibold text-ink-muted">{title}</h2>
      {children}
    </section>
  );
}

function Rows({ rows, empty }: { rows: AdminCostRow[]; empty: string }) {
  const t = useT();
  if (!rows.length) return <p className="hint">{empty}</p>;
  return (
    <table className="w-full text-meta">
      <tbody>
        {rows.map((r) => (
          <tr key={r.key} className="border-t border-line first:border-0">
            <td className="py-1.5">{r.key}</td>
            <td className="py-1.5 text-right tabular-nums">{usd(r.usd)}</td>
            <td className="py-1.5 text-right text-ink-faint tabular-nums">{t("{n}회", { n: r.calls })}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Overview({ o }: { o: AdminOverviewOut }) {
  const t = useT();
  const max = Math.max(...o.days.map((d) => d.usd), 0.001);
  const capPct = o.daily_cap > 0 ? Math.min(100, (o.cost_today / o.daily_cap) * 100) : null;
  return (
    <>
      <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(180px,1fr))]">
        <Tile label={t("사용자")} value={o.users.total} sub={t("새 가입 {a} · 접속 {b} (7일)", { a: o.users.new_7d, b: o.users.active_7d })} />
        <Tile label={t("이용 권한")} value={o.users.with_access}
          sub={t("코드 {i}개 발급 · {u} 사용 · {r} 회수", { i: o.codes.issued, u: o.codes.used, r: o.codes.revoked })} />
        <Tile label={t("오늘 비용")} value={usd(o.cost_today)}
          sub={capPct !== null ? t("하루 상한 {cap}의 {p}%", { cap: usd(o.daily_cap), p: Math.round(capPct) }) : t("하루 상한 없음")} />
        <Tile label={t("7일 · 30일")} value={usd(o.cost_7d)} sub={usd(o.cost_30d)} />
        <Tile label={t("실패(24시간)")} value={o.llm_failed_24h + o.runs_failed_24h}
          sub={t("모델 호출 {a} · 질문 {b} · 문서 처리 {c}(7일)", { a: o.llm_failed_24h, b: o.runs_failed_24h, c: o.docs_failed_7d })} />
      </div>

      <Panel title={t("14일 비용")}>
        <div className="flex h-32 items-end gap-1.5">
          {o.days.map((d) => (
            <div key={d.day} className="flex h-full flex-1 flex-col items-center justify-end gap-1" title={`${d.day} · ${usd(d.usd)}`}>
              <div className="w-full rounded-t-sm bg-accent" style={{ height: `${(d.usd / max) * 100}%`, minHeight: d.usd > 0 ? 2 : 0 }} />
              <span className="text-micro text-ink-faint tabular-nums">{d.day.slice(8)}</span>
            </div>
          ))}
        </div>
      </Panel>

      <div className="grid gap-4 md:grid-cols-2">
        <Panel title={t("오늘 기능별 비용")}>
          <Rows rows={o.by_agent_today} empty={t("오늘 호출 없음")} />
        </Panel>
        <Panel title={t("비용이 많은 사용자(7일)")}>
          <Rows rows={o.top_users_7d} empty={t("없음")} />
        </Panel>
      </div>

      <Panel title={t("최근 실패")}>
        {o.recent_failures.length === 0 ? <p className="hint">{t("없음")}</p> : (
          <ul className="flex flex-col gap-2 text-meta">
            {o.recent_failures.map((f, i) => (
              <li key={i} className="flex gap-3">
                <span className="flex-none text-ink-faint tabular-nums">{new Date(f.at).toLocaleString()}</span>
                <span className="flex-none font-semibold">{f.agent}/{f.purpose}</span>
                <span className="min-w-0 truncate text-ink-muted" title={f.error}>{f.error}</span>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <p className="text-micro text-ink-faint">
        {o.environment} · {o.llm_provider} · {Object.entries(o.models).map(([k, v]) => `${k} ${v}`).join(" · ")} · {new Date(o.generated_at).toLocaleString()}
      </p>
    </>
  );
}

export function AdminPage() {
  const t = useT();
  const [o, setO] = useState<AdminOverviewOut | null | "denied" | "error">(null);
  useEffect(() => {
    api.adminOverview().then(setO, (e) => setO(e instanceof ApiError && e.status === 404 ? "denied" : "error"));
  }, []);
  return (
    <>
      <AppBar />
      <main className="mx-auto flex max-w-page flex-col gap-4 px-4 pt-5 pb-24 sm:px-6">
        <h1 className="text-title font-semibold">{t("관리")}</h1>
        {o === null && <p className="hint">{t("불러오는 중...")}</p>}
        {o === "denied" && <p className="hint">{t("이 페이지를 찾을 수 없습니다.")}</p>}
        {o === "error" && <p className="error-text">{t("불러오지 못했어요.")}</p>}
        {o && typeof o === "object" && <Overview o={o} />}
      </main>
    </>
  );
}

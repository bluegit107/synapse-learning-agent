"use client";

// 수업 시간표(로비 개편, alembic 0036) — 요일·시각 → 노트북. 로비 맨 위에 지금(또는 1시간 안에 시작하는) 수업의 노트북을 띄운다.
// 지금인지는 브라우저 시각으로 정한다(서버는 시간표만 저장).
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { Icon } from "@/components/icon";
import { tk, useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { notebookTint } from "@/lib/notebook-state";
import type { ClassSlot, CollectionOut } from "@/lib/types";

export const WEEKDAYS = [tk("월"), tk("화"), tk("수"), tk("목"), tk("금"), tk("토"), tk("일")];
const SOON_MIN = 60;

const minutes = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));

/** 지금 수업 중인 칸, 없으면 오늘 SOON_MIN분 안에 시작하는 칸. */
export function currentClass(slots: ClassSlot[], now: Date): { slot: ClassSlot; live: boolean } | null {
  const wd = (now.getDay() + 6) % 7;   // JS 0 = 일요일 → 0 = 월요일
  const m = now.getHours() * 60 + now.getMinutes();
  const today = slots.filter((s) => s.weekday === wd);
  const live = today.find((s) => minutes(s.start) <= m && m < minutes(s.end));
  if (live) return { slot: live, live: true };
  const soon = today.filter((s) => minutes(s.start) > m && minutes(s.start) - m <= SOON_MIN).sort((a, b) => minutes(a.start) - minutes(b.start))[0];
  return soon ? { slot: soon, live: false } : null;
}

export function NowClass({ slots, cols, onEdit }: { slots: ClassSlot[]; cols: CollectionOut[]; onEdit: () => void }) {
  const t = useT();
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const id = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(id);
  }, []);
  const cur = now ? currentClass(slots, now) : null;
  const col = cur && cols.find((c) => c.id === cur.slot.collection_id);
  if (!cur || !col) return null;
  return (
    <section data-ui className="mt-4 flex items-center gap-4 rounded-[14px] border border-line bg-surface p-4">
      <span className="grid size-10 flex-none place-items-center rounded-md font-serif text-ui font-semibold text-on-accent" style={{ background: notebookTint(col.name) }}>
        {col.name.slice(0, 1)}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 text-meta text-ink-muted">
          {cur.live && <span className="size-1.5 animate-pulse rounded-full bg-accent" />}
          {cur.live ? t("지금 수업") : t("곧 수업")} · {cur.slot.start}–{cur.slot.end}
        </div>
        <div className="truncate text-ui font-semibold">{col.name}</div>
      </div>
      <button type="button" onClick={onEdit} aria-label={t("시간표")} title={t("시간표")}
        className="grid size-8 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"><Icon name="calendar" size={16} /></button>
      <Link href={`/n/${col.id}`} className="rounded-md bg-accent px-3 py-1.5 text-ui text-on-accent no-underline hover:bg-accent-hover">{t("열기")}</Link>
    </section>
  );
}

export function TimetableDialog({ slots, cols, onChanged, onClose }: {
  slots: ClassSlot[]; cols: CollectionOut[]; onChanged: () => void; onClose: () => void;
}) {
  const t = useT();
  const [col, setCol] = useState(cols[0]?.id ?? "");
  const [weekday, setWeekday] = useState(0);
  const [start, setStart] = useState("09:00");
  const [end, setEnd] = useState("10:15");
  const [error, setError] = useState<string | null>(null);
  const name = (id: string) => cols.find((c) => c.id === id)?.name ?? "–";
  const add = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.addClassSlot({ collection_id: col, weekday, start, end });
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 422 ? err.message : t("추가하지 못했어요."));
    }
  };
  const remove = async (id: string) => {
    await api.deleteClassSlot(id).catch(() => undefined);
    onChanged();
  };
  return createPortal(
    <div data-ui className="fixed inset-0 z-50 grid place-items-center bg-ink/20 p-4 backdrop-blur-[2px]" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={t("시간표")} onClick={(e) => e.stopPropagation()}
        className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-[14px] border border-line bg-surface shadow-[0_12px_32px_rgb(0_0_0/0.12)]">
        <div className="flex items-center justify-between border-b border-line px-4 py-3">
          <h2 className="text-ui font-semibold">{t("시간표")}</h2>
          <button type="button" onClick={onClose} aria-label={t("닫기")} className="grid size-7 place-items-center rounded-md hover:bg-sunken"><Icon name="x" size={14} /></button>
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-7 gap-1 overflow-y-auto p-3">
          {WEEKDAYS.map((d, i) => (
            <div key={d} className="flex min-w-0 flex-col gap-1">
              <div className="text-center text-meta font-semibold text-ink-muted">{t(d)}</div>
              {slots.filter((s) => s.weekday === i).map((s) => (
                <div key={s.id} className="group relative rounded-md px-1.5 py-1 text-micro text-on-accent" style={{ background: notebookTint(name(s.collection_id)) }}>
                  <div className="truncate font-semibold">{name(s.collection_id)}</div>
                  <div className="tabular-nums opacity-90">{s.start}–{s.end}</div>
                  <button type="button" onClick={() => void remove(s.id)} aria-label={t("지우기")}
                    className="absolute top-0.5 right-0.5 hidden size-4 place-items-center rounded-sm bg-ink/20 group-hover:grid"><Icon name="x" size={10} /></button>
                </div>
              ))}
            </div>
          ))}
        </div>
        <form onSubmit={add} className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-3 text-meta">
          <select value={col} onChange={(e) => setCol(e.target.value)} aria-label={t("노트북")}
            className="h-8 min-w-0 max-w-48 rounded-md border border-line bg-surface px-2">
            {cols.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <select value={weekday} onChange={(e) => setWeekday(Number(e.target.value))} aria-label={t("요일")} className="h-8 rounded-md border border-line bg-surface px-2">
            {WEEKDAYS.map((d, i) => <option key={d} value={i}>{t(d)}</option>)}
          </select>
          <input type="time" value={start} onChange={(e) => setStart(e.target.value)} aria-label={t("시작")} className="h-8 rounded-md border border-line bg-surface px-2" />
          <span>–</span>
          <input type="time" value={end} onChange={(e) => setEnd(e.target.value)} aria-label={t("끝")} className="h-8 rounded-md border border-line bg-surface px-2" />
          <button type="submit" disabled={!col} className="ml-auto rounded-md bg-accent px-3 py-1.5 text-on-accent disabled:opacity-50">{t("추가")}</button>
          {error && <p className="error-text w-full">{error}</p>}
        </form>
      </div>
    </div>,
    document.body,
  );
}

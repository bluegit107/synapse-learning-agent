"use client";

// 로비 일정(2026-10-31) — 왼쪽 칸(TasksRail)을 칩 한 줄로 접은 것 + 이번 주 보기. 새 껍데기 스타일(data-ui, Tailwind).
// 칩: 모아 보기(전체·오늘·중요·메모 — 개수) · 다가오는 마일스톤(D-day, 고른 칩에 고치기) · 태그. 이번 주: 날을 누르면 그날 마감으로 추가, 할 일을 누르면 상세.
import { useMemo, useState } from "react";
import { Icon, type IconName } from "@/components/icon";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/cn";
import { addDays, dDay, fromISO, weekStart, type ISODate } from "@/lib/dates";
import type { Milestone, Task } from "@/lib/types";
import { isImportant, MILESTONE_KIND_ICON } from "./shared";
import { matchesFilter, type RailFilter } from "./tasks-rail";

const same = (a: RailFilter, b: RailFilter) => JSON.stringify(a) === JSON.stringify(b);

function Chip({ on, onClick, children, title }: { on: boolean; onClick: () => void; children: React.ReactNode; title?: string }) {
  return (
    <button type="button" onClick={onClick} title={title} aria-pressed={on}
      className={cn("flex h-7 flex-none items-center gap-1.5 rounded-full border px-2.5 text-meta transition-colors",
        on ? "border-ink bg-ink text-surface" : "border-line bg-surface text-ink-muted hover:border-line-strong hover:text-ink")}>
      {children}
    </button>
  );
}

export function PlannerFilters({ tasks, milestones, today, filter, onFilter, onEditMilestone, onNewMilestone }: {
  tasks: Task[];
  milestones: Milestone[];
  today: ISODate;
  filter: RailFilter;
  onFilter: (f: RailFilter) => void;
  onEditMilestone: (m: Milestone) => void;
  onNewMilestone: () => void;
}) {
  const { t } = useI18n();
  const count = (f: RailFilter) => tasks.filter((x) => matchesFilter(x, f, today) && (f.kind === "all" ? x.status !== "done" : true)).length;
  const smart: { f: RailFilter; icon: IconName; label: string }[] = [
    { f: { kind: "all" }, icon: "inbox", label: t("전체") },
    { f: { kind: "today" }, icon: "calendar", label: t("오늘") },
    { f: { kind: "important" }, icon: "star", label: t("중요") },
    { f: { kind: "memo" }, icon: "note", label: t("메모@@list") },
  ];
  const upcoming = milestones.filter((m) => m.date >= today);
  const tags = [...new Set(tasks.filter((x) => x.status !== "done").flatMap((x) => x.tags))].sort();
  return (
    <div data-ui className="flex items-center gap-1.5 overflow-x-auto pb-1 [scrollbar-width:thin]">
      {smart.map((s) => {
        const n = count(s.f);
        return (
          <Chip key={s.f.kind} on={same(filter, s.f)} onClick={() => onFilter(s.f)}>
            <Icon name={s.icon} size={13} /> {s.label}
            {n > 0 && <span className="tabular-nums opacity-70">{n}</span>}
          </Chip>
        );
      })}
      <span className="mx-1 h-4 w-px flex-none bg-line" />
      {upcoming.map((m) => {
        const f: RailFilter = { kind: "milestone", id: m.id };
        const on = same(filter, f);
        return (
          <span key={m.id} className="flex flex-none items-center">
            <Chip on={on} onClick={() => onFilter(on ? { kind: "all" } : f)} title={m.date}>
              <Icon name={MILESTONE_KIND_ICON[m.kind]} size={13} />
              <span className="max-w-40 truncate">{m.title}</span>
              <span className={cn("tabular-nums", !on && "text-state-weak")}>{dDay(m.date, today)}</span>
            </Chip>
            {on && (
              <button type="button" onClick={() => onEditMilestone(m)} aria-label={t("마일스톤 고치기")} title={t("마일스톤 고치기")}
                className="ml-0.5 grid size-7 place-items-center rounded-full text-ink-muted hover:bg-sunken hover:text-ink">
                <Icon name="settings" size={13} />
              </button>
            )}
          </span>
        );
      })}
      <button type="button" onClick={onNewMilestone} aria-label={t("마일스톤 추가")} title={t("마일스톤 추가")}
        className="flex h-7 flex-none items-center gap-1 rounded-full border border-dashed border-line px-2.5 text-meta text-ink-muted hover:text-ink">
        <Icon name="plus" size={12} /> {t("마일스톤")}
      </button>
      {tags.length > 0 && <span className="mx-1 h-4 w-px flex-none bg-line" />}
      {tags.map((g) => {
        const f: RailFilter = { kind: "tag", tag: g };
        const on = same(filter, f);
        return <Chip key={g} on={on} onClick={() => onFilter(on ? { kind: "all" } : f)}>#{g}</Chip>;
      })}
    </div>
  );
}

export function WeekView({ tasks, milestones, today, onOpen, onToggleDone, onAddOn, onOpenMilestone }: {
  tasks: Task[];
  milestones: Milestone[];
  today: ISODate;
  onOpen: (id: string) => void;
  onToggleDone: (t: Task) => void;
  onAddOn: (d: ISODate) => void;
  onOpenMilestone: (m: Milestone) => void;
}) {
  const { t } = useI18n();
  const [start, setStart] = useState(() => weekStart(today));
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(start, i)), [start]);
  const names = [t("월"), t("화"), t("수"), t("목"), t("금"), t("토"), t("일")];
  const first = fromISO(days[0]);
  const last = fromISO(days[6]);
  return (
    <div data-ui>
      <div className="mb-2 flex items-center gap-1">
        <button type="button" onClick={() => setStart((s) => addDays(s, -7))} aria-label={t("이전 주")}
          className="grid size-7 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"><Icon name="chevron-left" size={14} /></button>
        <span className="min-w-28 text-center text-meta text-ink tabular-nums">
          {first.getMonth() + 1}.{first.getDate()} – {last.getMonth() + 1}.{last.getDate()}
        </span>
        <button type="button" onClick={() => setStart((s) => addDays(s, 7))} aria-label={t("다음 주")}
          className="grid size-7 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"><Icon name="chevron-right" size={14} /></button>
        {start !== weekStart(today) && (
          <button type="button" onClick={() => setStart(weekStart(today))} className="ml-1 rounded-md px-2 py-1 text-meta text-ink-muted hover:bg-sunken">{t("오늘")}</button>
        )}
      </div>
      <div className="grid grid-cols-7 overflow-hidden rounded-[14px] border border-line bg-surface max-md:grid-cols-1">
        {days.map((d, i) => {
          const ms = milestones.filter((m) => m.date === d);
          const ts = tasks.filter((x) => x.due_date === d).sort((a, b) => Number(a.status === "done") - Number(b.status === "done"));
          const isToday = d === today;
          return (
            <div key={d} className={cn("group flex min-h-32 flex-col border-line p-2 max-md:min-h-0", i > 0 && "border-l max-md:border-t max-md:border-l-0",
              isToday && "bg-accent-soft/40")}>
              <div className="mb-1.5 flex items-center">
                <span className={cn("text-micro", isToday ? "font-semibold text-accent" : "text-ink-faint")}>{names[i]} {fromISO(d).getDate()}</span>
                <button type="button" onClick={() => onAddOn(d)} aria-label={t("이날 추가")} title={t("이날 추가")}
                  className="ml-auto grid size-5 place-items-center rounded-sm text-ink-faint opacity-0 group-hover:opacity-100 hover:bg-sunken hover:text-ink focus:opacity-100">
                  <Icon name="plus" size={12} />
                </button>
              </div>
              <div className="flex flex-col gap-1">
                {ms.map((m) => (
                  <button key={m.id} type="button" onClick={() => onOpenMilestone(m)} title={m.title}
                    className="flex items-center gap-1 truncate rounded-sm bg-state-weak/10 px-1.5 py-0.5 text-left text-micro text-state-weak">
                    <Icon name={MILESTONE_KIND_ICON[m.kind]} size={11} /> <span className="truncate">{m.title}</span>
                  </button>
                ))}
                {ts.map((x) => {
                  const done = x.status === "done";
                  return (
                    <div key={x.id} className="flex items-start gap-1 rounded-sm px-0.5 hover:bg-sunken">
                      <button type="button" onClick={() => onToggleDone(x)} aria-label={done ? t("다시 열기") : t("완료")}
                        className={cn("mt-0.5 grid size-3.5 flex-none place-items-center rounded-full border", done ? "border-state-familiar bg-state-familiar text-on-accent" : "border-line-strong")}>
                        {done && <Icon name="check" size={9} />}
                      </button>
                      <button type="button" onClick={() => onOpen(x.id)} title={x.title}
                        className={cn("min-w-0 flex-1 truncate text-left text-micro", done ? "text-ink-faint line-through" : "text-ink")}>
                        {isImportant(x.priority) && <Icon name="star" filled size={10} className="mr-0.5 inline text-state-due" />}
                        {x.title}
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

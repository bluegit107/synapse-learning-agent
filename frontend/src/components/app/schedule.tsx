"use client";

// 일정 탭(schedule, 2026-11-30 관리자) — 로비 아래에 붙어 있던 일정을 위 막대의 탭으로 옮기고 수업 시간표를 더했다.
// 위에서부터: 시간표(에브리타임식 주간 격자) | 과목별(시험·과제·공부) · 다가오는 개인 일정(스터디·동아리) · 일정·할 일(예전 화면 그대로).
// 과목 = 노트북. 학교 개설 과목은 받지 않는다 — 수업은 학생이 직접 등록한다(노트북이 없으면 수업 이름으로 새로 만든다).
// 시간표가 있으면 로비 '이어서 하기'가 지금(또는 곧) 수업인 노트북을 먼저 띄운다(timetable.currentClass).
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { AppBar } from "@/components/app/app-bar";
import { currentClass, nextClass, WEEKDAYS } from "@/components/app/timetable";
import { Icon } from "@/components/icon";
import { MilestoneDialog } from "@/components/tasks/milestone-dialog";
import { MILESTONE_KIND_ICON, MILESTONE_KIND_LABEL } from "@/components/tasks/shared";
import { TasksPage } from "@/components/tasks/tasks-page";
import { useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { diffDays, toISO } from "@/lib/dates";
import { notebookIcon } from "@/lib/notebook-icon";
import type { ClassSlot, CollectionOut, CourseIn, Milestone, Task } from "@/lib/types";

const HOUR_PX = 52;
const minutes = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));
const hhmm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

type Course = { col: CollectionOut; slots: ClassSlot[] };
type Draft = { collectionId: string | null; preset?: { weekday: number; start: string } };

export function Schedule() {
  const t = useT();
  const [cols, setCols] = useState<CollectionOut[] | null>(null);
  const [slots, setSlots] = useState<ClassSlot[]>([]);
  const [milestones, setMilestones] = useState<Milestone[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [msFor, setMsFor] = useState<string | null | undefined>(undefined);   // undefined = 닫힘, null = 과목 없음
  const [plannerKey, setPlannerKey] = useState(0);
  const today = toISO(new Date());

  const loadSlots = useCallback(() => api.timetable().then(setSlots, () => setSlots([])), []);
  const loadPlan = useCallback(() => {
    api.milestones().then(setMilestones, () => undefined);
    api.tasks().then(setTasks, () => undefined);
  }, []);
  useEffect(() => {
    api.listCollections().then(setCols, () => setCols([]));
    void loadSlots();
    loadPlan();
  }, [loadSlots, loadPlan]);

  const courses = useMemo<Course[]>(() => {
    const byCol = new Map<string, ClassSlot[]>();
    for (const s of slots) byCol.set(s.collection_id, [...(byCol.get(s.collection_id) ?? []), s]);
    return (cols ?? []).filter((c) => byCol.has(c.id)).map((c) => ({ col: c, slots: byCol.get(c.id)! }));
  }, [cols, slots]);

  const closeMs = useCallback(() => setMsFor(undefined), []);   // 고정 — 창이 다시 그려질 때마다 자료·노트북을 다시 받지 않게
  const afterCourseChange = () => {
    void loadSlots();
    api.listCollections().then(setCols, () => undefined);   // 새 노트북이 생겼을 수 있다
  };

  return (
    <>
      <AppBar />
      <main className="mx-auto max-w-page px-4 pt-5 pb-24 sm:px-6">
        <div data-ui className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h1 className="text-title font-semibold text-ink">{t("일정")}</h1>
          <button type="button" onClick={() => setDraft({ collectionId: null })}
            className="flex items-center gap-1.5 rounded-full bg-accent px-3.5 py-1.5 text-ui text-on-accent hover:bg-accent-hover">
            <Icon name="plus" size={15} /> {t("수업 추가")}
          </button>
        </div>

        <div className="grid gap-4 lg:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)]">
          <WeekGrid courses={courses} onOpen={(c) => setDraft({ collectionId: c.col.id })}
            onEmpty={(weekday, start) => setDraft({ collectionId: null, preset: { weekday, start } })} />
          <div className="flex min-w-0 flex-col gap-4">
            <CourseGoals courses={courses} cols={cols ?? []} milestones={milestones} tasks={tasks} today={today}
              onAddMilestone={(colId) => setMsFor(colId)} onChanged={() => { loadPlan(); setPlannerKey((k) => k + 1); }} />
            <UpcomingEvents milestones={milestones} today={today} onAdd={() => setMsFor(null)} />
          </div>
        </div>

        <section className="mt-8">
          <h2 data-ui className="mb-3 text-ui font-semibold text-ink-muted">{t("일정·할 일")}</h2>
          <TasksPage embedded refreshKey={plannerKey} onChanged={loadPlan} />
        </section>
      </main>

      {draft && cols && (
        <CourseDialog draft={draft} cols={cols} courses={courses} onClose={() => setDraft(null)}
          onSaved={() => { setDraft(null); afterCourseChange(); }} />
      )}
      {msFor !== undefined && (
        <MilestoneDialog milestone={null} today={today} presetCourse={msFor}
          onSave={async (body) => {
            await api.createMilestone(body);
            loadPlan();
            setPlannerKey((k) => k + 1);
          }}
          onClose={closeMs} />
      )}
    </>
  );
}

/** 에브리타임식 주간 격자 — 월~금(주말에 수업이 있으면 토·일까지), 수업 칸 색 = 노트북 색, 오늘 칸에 지금 시각 선. */
function WeekGrid({ courses, onOpen, onEmpty }: {
  courses: Course[]; onOpen: (c: Course) => void; onEmpty: (weekday: number, start: string) => void;
}) {
  const t = useT();
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const id = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(id);
  }, []);
  const all = courses.flatMap((c) => c.slots.map((s) => ({ s, c })));
  const days = all.some(({ s }) => s.weekday >= 5) ? 7 : 5;
  const first = Math.min(9 * 60, ...all.map(({ s }) => Math.floor(minutes(s.start) / 60) * 60));
  const last = Math.max(18 * 60, ...all.map(({ s }) => Math.ceil(minutes(s.end) / 60) * 60));
  const hours = Array.from({ length: (last - first) / 60 }, (_, i) => first / 60 + i);
  const live = now ? currentClass(all.map(({ s }) => s), now) : null;
  const todayIdx = now ? (now.getDay() + 6) % 7 : -1;
  const nowMin = now ? now.getHours() * 60 + now.getMinutes() : -1;

  return (
    <section data-ui className="overflow-hidden rounded-[20px] bg-surface" aria-label={t("시간표")}>
      <div className="grid border-b border-line text-meta text-ink-muted" style={{ gridTemplateColumns: `2.75rem repeat(${days}, minmax(0, 1fr))` }}>
        <span />
        {WEEKDAYS.slice(0, days).map((d, i) => (
          <span key={d} className={cn("py-2 text-center font-semibold", i === todayIdx && "text-ink")}>{t(d)}</span>
        ))}
      </div>
      <div className="relative grid" style={{ gridTemplateColumns: `2.75rem repeat(${days}, minmax(0, 1fr))` }}>
        <div>
          {hours.map((h) => (
            <div key={h} className="border-b border-line pr-1.5 text-right text-micro text-ink-faint tabular-nums" style={{ height: HOUR_PX }}>{h}</div>
          ))}
        </div>
        {Array.from({ length: days }, (_, wd) => (
          <div key={wd} className={cn("relative border-l border-line", wd === todayIdx && "bg-sunken/40")}>
            {hours.map((h) => (
              <button key={h} type="button" aria-label={t("{d} {h}시에 수업 추가", { d: t(WEEKDAYS[wd]), h })}
                onClick={() => onEmpty(wd, hhmm(h * 60))}
                className="block w-full border-b border-line hover:bg-sunken/60" style={{ height: HOUR_PX }} />
            ))}
            {all.filter(({ s }) => s.weekday === wd).map(({ s, c }) => {
              const top = ((minutes(s.start) - first) / 60) * HOUR_PX;
              const height = Math.max(((minutes(s.end) - minutes(s.start)) / 60) * HOUR_PX - 2, 18);
              const isLive = live?.live && live.slot.id === s.id;
              return (
                <button key={s.id} type="button" onClick={() => onOpen(c)}
                  title={`${c.col.name} · ${s.start}–${s.end}${s.location ? ` · ${s.location}` : ""}`}
                  className={cn("absolute inset-x-1 overflow-hidden rounded-xl px-2 py-1.5 text-left text-micro leading-tight transition-[transform,background-color] duration-(--dur-fast) ease-soft hover:-translate-y-px",
                    isLive ? "bg-ink text-surface" : "bg-sunken text-ink hover:bg-line")}
                  style={{ top: top + 2, height: height - 2 }}>
                  <span className="flex items-center gap-1 truncate font-semibold">
                    {height > 30 && <Icon name={notebookIcon(c.col)} size={12} />}{c.col.name}
                  </span>
                  {height > 34 && s.location && <span className="block truncate opacity-70">{s.location}</span>}
                  {height > 48 && s.professor && <span className="block truncate opacity-60">{s.professor}</span>}
                </button>
              );
            })}
            {wd === todayIdx && nowMin >= first && nowMin <= last && (
              <span aria-hidden className="pointer-events-none absolute inset-x-0 h-px bg-accent"
                style={{ top: ((nowMin - first) / 60) * HOUR_PX }} />
            )}
          </div>
        ))}
      </div>
      {courses.length === 0 && (
        <p className="border-t border-line px-4 py-3 text-meta text-ink-muted">{t("빈 칸을 누르면 그 시간에 수업을 추가합니다")}</p>
      )}
    </section>
  );
}

/** 수업 등록·고치기 — 노트북(있으면 고르고, 없으면 이름으로 새로) + 요일·시각 여러 칸 + 강의실·교수. */
function CourseDialog({ draft, cols, courses, onClose, onSaved }: {
  draft: Draft; cols: CollectionOut[]; courses: Course[]; onClose: () => void; onSaved: () => void;
}) {
  const t = useT();
  const existing = draft.collectionId ? courses.find((c) => c.col.id === draft.collectionId) : undefined;
  const [colId, setColId] = useState<string>(draft.collectionId ?? "");
  const [name, setName] = useState("");
  const [professor, setProfessor] = useState(existing?.slots[0]?.professor ?? "");
  const [times, setTimes] = useState<CourseIn["times"]>(() =>
    existing?.slots.map((s) => ({ weekday: s.weekday, start: s.start, end: s.end, location: s.location ?? "" }))
    ?? [{ weekday: draft.preset?.weekday ?? 0, start: draft.preset?.start ?? "09:00",
          end: hhmm(minutes(draft.preset?.start ?? "09:00") + 75), location: "" }]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const free = cols.filter((c) => c.id === draft.collectionId || !courses.some((x) => x.col.id === c.id));
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const patch = (i: number, p: Partial<CourseIn["times"][number]>) => setTimes((ts) => ts.map((x, j) => (j === i ? { ...x, ...p } : x)));
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api.saveCourse({ collection_id: colId || null, name: colId ? null : name.trim(), professor: professor.trim() || null,
        times: times.map((x) => ({ ...x, location: x.location?.trim() || null })) });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 422 ? err.message : t("저장하지 못했어요."));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!existing) return;
    await api.deleteCourse(existing.col.id).catch(() => undefined);
    onSaved();
  };
  const field = "h-9 min-w-0 rounded-lg bg-sunken px-2 text-ui";

  return createPortal(
    <div data-ui className="fixed inset-0 z-50 grid place-items-center bg-ink/20 p-4 backdrop-blur-[2px]" onClick={onClose}>
      <form role="dialog" aria-modal="true" aria-label={t("수업")} onClick={(e) => e.stopPropagation()} onSubmit={save}
        className="flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-[20px] bg-surface shadow-[0_12px_32px_rgb(0_0_0/0.12)]">
        <div className="flex items-center justify-between border-b border-line px-4 py-3">
          <h2 className="text-ui font-semibold">{existing ? existing.col.name : t("수업 추가")}</h2>
          <button type="button" onClick={onClose} aria-label={t("닫기")} className="grid size-7 place-items-center rounded-md hover:bg-sunken"><Icon name="x" size={14} /></button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4 text-meta">
          {!existing && (
            <label className="grid gap-1 text-ink-muted">
              {t("노트북")}
              <select value={colId} onChange={(e) => setColId(e.target.value)} className={field}>
                <option value="">{t("새 노트북 만들기")}</option>
                {free.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
          )}
          {!existing && !colId && (
            <label className="grid gap-1 text-ink-muted">
              {t("수업 이름")}
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("예: 운영체제")} required autoFocus className={field} />
            </label>
          )}
          <label className="grid gap-1 text-ink-muted">
            {t("교수(선택)")}
            <input value={professor} onChange={(e) => setProfessor(e.target.value)} className={field} />
          </label>
          <div className="grid gap-2">
            <span className="text-ink-muted">{t("시간·장소")}</span>
            {times.map((x, i) => (
              <div key={i} className="flex flex-wrap items-center gap-1.5">
                <select value={x.weekday} onChange={(e) => patch(i, { weekday: Number(e.target.value) })} aria-label={t("요일")} className={field}>
                  {WEEKDAYS.map((d, wd) => <option key={d} value={wd}>{t(d)}</option>)}
                </select>
                <input type="time" value={x.start} onChange={(e) => patch(i, { start: e.target.value })} aria-label={t("시작")} className={field} />
                <span>–</span>
                <input type="time" value={x.end} onChange={(e) => patch(i, { end: e.target.value })} aria-label={t("끝")} className={field} />
                <input value={x.location ?? ""} onChange={(e) => patch(i, { location: e.target.value })} placeholder={t("강의실")}
                  aria-label={t("강의실")} className={cn(field, "w-28 flex-1")} />
                {times.length > 1 && (
                  <button type="button" onClick={() => setTimes((ts) => ts.filter((_, j) => j !== i))} aria-label={t("지우기")}
                    className="grid size-8 place-items-center rounded-md text-ink-muted hover:bg-sunken"><Icon name="x" size={13} /></button>
                )}
              </div>
            ))}
            <button type="button" onClick={() => setTimes((ts) => [...ts, { ...ts[ts.length - 1], weekday: Math.min(ts[ts.length - 1].weekday + 2, 6) }])}
              className="flex w-fit items-center gap-1 rounded-md px-2 py-1 text-ink-muted hover:bg-sunken hover:text-ink">
              <Icon name="plus" size={13} /> {t("시간 추가")}
            </button>
          </div>
          {error && <p className="error-text">{error}</p>}
        </div>
        <div className="flex items-center gap-2 border-t border-line px-4 py-3">
          {existing && (
            <>
              <Link href={`/n/${existing.col.id}`} className="rounded-full bg-sunken px-3 py-1.5 text-ui no-underline hover:bg-sunken">{t("노트북 열기")}</Link>
              <button type="button" onClick={() => void remove()} className="rounded-md px-3 py-1.5 text-ui text-ink-muted hover:bg-sunken hover:text-ink">
                {t("시간표에서 빼기")}
              </button>
            </>
          )}
          <button type="submit" disabled={busy || (!existing && !colId && !name.trim())}
            className="ml-auto rounded-md bg-accent px-4 py-1.5 text-ui text-on-accent disabled:opacity-50">{busy ? t("저장 중...") : t("저장")}</button>
        </div>
      </form>
    </div>,
    document.body,
  );
}

/** 과목별 — 시간표의 과목마다 다음 수업 · 다가오는 시험·과제(D-day) · 공부 할 일 진행. '+'로 그 과목 일정·공부를 바로 건다. */
function CourseGoals({ courses, cols, milestones, tasks, today, onAddMilestone, onChanged }: {
  courses: Course[]; cols: CollectionOut[]; milestones: Milestone[]; tasks: Task[]; today: string;
  onAddMilestone: (collectionId: string) => void; onChanged: () => void;
}) {
  const t = useT();
  // 시간표에 없어도 시험·과제가 걸린 노트북은 보인다
  const ids = [...new Set([...courses.map((c) => c.col.id), ...milestones.map((m) => m.collection_id).filter((x): x is string => !!x)])];
  const rows = ids.map((id) => cols.find((c) => c.id === id)).filter((c): c is CollectionOut => !!c);
  if (!rows.length) {
    return (
      <section data-ui className="rounded-[20px] bg-surface/60 p-4 text-meta text-ink-muted">
        <div className="mb-1 text-ui font-semibold text-ink">{t("과목별")}</div>
        {t("수업을 추가하면 과목마다 시험·과제·공부를 모아 봅니다")}
      </section>
    );
  }
  return (
    <section data-ui className="rounded-[20px] bg-surface">
      <div className="border-b border-line px-4 py-2.5 text-ui font-semibold">{t("과목별")}</div>
      <ul className="divide-y divide-line">
        {rows.map((col) => (
          <CourseRow key={col.id} col={col} slots={courses.find((c) => c.col.id === col.id)?.slots ?? []}
            milestones={milestones.filter((m) => m.collection_id === col.id && diffDays(m.date, today) >= 0)}
            tasks={tasks.filter((x) => x.collection_id === col.id)} today={today}
            onAddMilestone={() => onAddMilestone(col.id)} onChanged={onChanged} />
        ))}
      </ul>
    </section>
  );
}

function CourseRow({ col, slots, milestones, tasks, today, onAddMilestone, onChanged }: {
  col: CollectionOut; slots: ClassSlot[]; milestones: Milestone[]; tasks: Task[]; today: string;
  onAddMilestone: () => void; onChanged: () => void;
}) {
  const t = useT();
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const nxt = slots.length ? nextClass(slots, new Date()) : null;
  const open = tasks.filter((x) => x.status !== "done");
  const done = tasks.length - open.length;
  const addTask = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    await api.createTask({ title: title.trim(), collection_id: col.id, status: "todo" }).catch(() => undefined);
    setTitle("");
    setAdding(false);
    onChanged();
  };
  return (
    <li className="px-4 py-3">
      <div className="flex items-center gap-2">
        <span aria-hidden className="grid size-7 flex-none place-items-center rounded-full bg-sunken text-ink"><Icon name={notebookIcon(col)} size={14} /></span>
        <Link href={`/n/${col.id}`} className="min-w-0 flex-1 truncate text-ui font-semibold text-ink no-underline hover:underline">{col.name}</Link>
        {nxt && <span className="flex-none text-micro text-ink-muted tabular-nums">{t(WEEKDAYS[nxt.weekday])} {nxt.start}</span>}
        <button type="button" onClick={onAddMilestone} aria-label={t("시험·과제 추가")} title={t("시험·과제 추가")}
          className="grid size-7 flex-none place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"><Icon name="flag" size={14} /></button>
        <button type="button" onClick={() => setAdding((v) => !v)} aria-label={t("공부 할 일 추가")} title={t("공부 할 일 추가")}
          className="grid size-7 flex-none place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"><Icon name="plus" size={14} /></button>
      </div>
      {milestones.slice(0, 3).map((m) => {
        const left = diffDays(m.date, today);
        return (
          <div key={m.id} className="mt-1.5 flex items-center gap-2 pl-9 text-meta">
            <Icon name={MILESTONE_KIND_ICON[m.kind]} size={13} />
            <span className="min-w-0 flex-1 truncate">{m.title}</span>
            <span className="flex-none text-micro text-ink-muted">{t(MILESTONE_KIND_LABEL[m.kind])}</span>
            <span className={cn("flex-none rounded-full px-1.5 text-micro font-semibold tabular-nums",
              left <= 3 ? "bg-state-due text-on-accent" : "bg-sunken text-ink-muted")}>{left === 0 ? "D-day" : `D-${left}`}</span>
          </div>
        );
      })}
      {tasks.length > 0 && (
        <div className="mt-1.5 flex items-center gap-2 pl-9 text-micro text-ink-muted">
          <span className="h-1 flex-1 overflow-hidden rounded-full bg-sunken">
            <span className="block h-full rounded-full bg-accent" style={{ width: `${(done / tasks.length) * 100}%` }} />
          </span>
          {t("공부 {done}/{n}", { done, n: tasks.length })}
        </div>
      )}
      {open.slice(0, 2).map((x) => (
        <div key={x.id} className="mt-1 truncate pl-9 text-meta text-ink-muted">· {x.title}</div>
      ))}
      {adding && (
        <form onSubmit={addTask} className="mt-2 flex gap-1.5 pl-9">
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("예: 3장 복습")} autoFocus
            className="h-8 min-w-0 flex-1 rounded-lg bg-sunken px-2 text-meta" />
          <button type="submit" className="rounded-md bg-accent px-2.5 text-meta text-on-accent">{t("추가")}</button>
        </form>
      )}
    </li>
  );
}

/** 다가오는 개인 일정 — 과목에 안 걸린 일정(스터디·동아리·약속). 주기적이지 않은 일은 시간표 대신 여기서 챙긴다. */
function UpcomingEvents({ milestones, today, onAdd }: { milestones: Milestone[]; today: string; onAdd: () => void }) {
  const t = useT();
  const items = milestones.filter((m) => !m.collection_id && diffDays(m.date, today) >= 0).slice(0, 5);
  return (
    <section data-ui className="rounded-[20px] bg-surface">
      <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
        <span className="text-ui font-semibold">{t("다가오는 일정")}</span>
        <button type="button" onClick={onAdd} aria-label={t("일정 추가")} title={t("일정 추가")}
          className="grid size-7 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"><Icon name="plus" size={14} /></button>
      </div>
      {items.length === 0 ? (
        <p className="px-4 py-3 text-meta text-ink-muted">{t("스터디·동아리 같은 일정을 더해 보세요")}</p>
      ) : (
        <ul className="divide-y divide-line">
          {items.map((m) => (
            <li key={m.id} className="flex items-center gap-2 px-4 py-2 text-meta">
              <Icon name={MILESTONE_KIND_ICON[m.kind]} size={13} />
              <span className="min-w-0 flex-1 truncate">{m.title}</span>
              <span className="flex-none text-micro text-ink-muted tabular-nums">{m.date.slice(5)}{m.start_time ? ` ${m.start_time}` : ""}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

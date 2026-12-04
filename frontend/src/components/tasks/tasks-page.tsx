"use client";

// 할 일 — 배치 3차(2026-10-02 관리자: "시선이 상하로만 반복된다, 좌우·상하로 섹션을 나누고 흐름 좋게").
//   왼쪽 칸: 모아 보기(전체·오늘·중요·메모)·마일스톤 목록·태그  ← 무엇을 볼지
//   가운데 위: 얇은 도구줄(보기 전환·찾기·학습 보조 토글) + 한 줄 추가 칸  ← 무엇을 할지
//   가운데: 고른 보기(보드는 칸마다 따로 스크롤)  ← 할 일 자체
//   학습 보조·상세·마일스톤 창은 필요할 때만 떠오르고, 닫을 때도 부드럽게 사라진다(lib/presence)
// 바꾸기는 낙관적으로(화면 먼저, 실패하면 되돌리고 알린다) — 끌어 놓기가 서버를 기다리면 굼뜨다.
// embedded(2026-10-31) = 일정 탭에 붙인 일정(처음엔 로비): 왼쪽 칸 없이 보기 둘(달력·보드, 11-30), 기본 '달력',
//   새 껍데기 스타일 도구줄, 키보드 단축키 끔(로비에는 다른 입력이 있다).
// 2026-11-30: 로비에서 일정 탭(/schedule)으로 옮겼다 — 시간표·과목별 칸과 같은 화면이라 refreshKey(밖에서 바뀜)·onChanged(안에서 바뀜)로 서로 알린다.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon, type IconName } from "@/components/icon";
import { tk, useI18n } from "@/i18n";
import { api } from "@/lib/api";
import { toISO, type ISODate } from "@/lib/dates";
import { cn } from "@/lib/cn";
import { usePresence } from "@/lib/presence";
import type { LearningAssist, Milestone, PlanSuggestion, Task, TaskInput } from "@/lib/types";
import { BoardView } from "./board-view";
import { CalendarView } from "./calendar-view";
import { Composer, type ComposerType } from "./composer";
import { AgentProposals } from "@/components/agent-proposals";
import { LearningAssistPanel } from "./learning-assist";
import { ListView } from "./list-view";
import { MilestoneDialog } from "./milestone-dialog";
import { WeekView } from "./planner-parts";
import { TaskDrawer } from "./task-drawer";
import { matchesFilter, TasksRail, type RailFilter } from "./tasks-rail";
import { TimelineView } from "./timeline-view";

type View = "week" | "board" | "list" | "timeline" | "calendar";
const VIEWS: { key: View; label: string; icon: IconName }[] = [
  { key: "week", label: tk("주"), icon: "calendar" },
  { key: "calendar", label: tk("달력"), icon: "calendar" },
  { key: "board", label: tk("보드"), icon: "board" },
  { key: "list", label: tk("목록"), icon: "list" },
  { key: "timeline", label: tk("타임라인"), icon: "timeline" },
];
const VIEW_KEY = "synapse.tasks.view";
const LOBBY_VIEW_KEY = "synapse.lobby.plan.view";
const ASSIST_KEY = "synapse.tasks.assist";

export function TasksPage({ embedded = false, refreshKey = 0, onChanged }: {
  embedded?: boolean; refreshKey?: number; onChanged?: () => void;
} = {}) {
  const { t } = useI18n();
  const viewKey = embedded ? LOBBY_VIEW_KEY : VIEW_KEY;
  // 일정 탭에서는 달력·보드 둘만(2026-11-30 관리자: "주별 보기는 달력에 흡수, 중복을 줄이자") — 위의 시간표·과목별 칸이
  // 주 단위와 과목 단위를 이미 보여 준다. 옛 전체 화면(embedded 아님)은 그대로.
  const views = embedded ? VIEWS.filter((v) => v.key === "calendar" || v.key === "board") : VIEWS.filter((v) => v.key !== "week");
  const [today] = useState<ISODate>(() => toISO(new Date()));
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [milestones, setMilestones] = useState<Milestone[]>([]);
  const [learning, setLearning] = useState<LearningAssist | null>(null);
  const [proposals, setProposals] = useState<PlanSuggestion[]>([]); // 에이전트 제안(승인 대기·0040)
  const [view, setView] = useState<View>(embedded ? "calendar" : "board");
  const [filter, setFilter] = useState<RailFilter>({ kind: "all" });
  const [openId, setOpenId] = useState<string | null>(null);
  const [msDialog, setMsDialog] = useState<Milestone | "new" | null>(null);
  const [presetDate, setPresetDate] = useState<ISODate | null>(null);
  const [composerType, setComposerType] = useState<ComposerType>(embedded ? "task" : "memo");
  const [assistOpen, setAssistOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const quickRef = useRef<HTMLInputElement>(null);

  // 닫힐 때도 내용을 유지한 채 사라지도록 마지막 대상을 기억해 둔다
  const drawer = usePresence(openId !== null, 220);
  const assist = usePresence(assistOpen, 220);
  const dialog = usePresence(msDialog !== null, 200);
  const [lastOpen, setLastOpen] = useState<string | null>(null);
  if (openId && openId !== lastOpen) setLastOpen(openId);
  const [lastDialog, setLastDialog] = useState<Milestone | "new" | null>(null);
  if (msDialog && msDialog !== lastDialog) setLastDialog(msDialog);

  const tRef = useRef(t);   // 언어를 바꿔도 목록을 다시 받지 않게 — 오류 문구만 ref로(코드 리뷰 2026-10-12)
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const loadTasks = useCallback(() => api.tasks().then(setTasks, () => setNotice(tRef.current(tk("할 일을 불러오지 못했습니다.")))), []);
  const loadMilestones = useCallback(() => api.milestones().then(setMilestones, () => {}), []);
  const loadLearning = useCallback(() => api.learningAssist(42).then(setLearning, () => {}), []);
  const loadProposals = useCallback(() => api.suggestions().then(setProposals, () => {}), []);

  useEffect(() => {
    try {
      const v = localStorage.getItem(viewKey) as View | null;
      if (v && views.some((x) => x.key === v)) setView(v);
      setAssistOpen(localStorage.getItem(ASSIST_KEY) === "1");
    } catch {
      // 저장소가 막혀도 동작한다
    }
    void loadTasks();
    void loadMilestones();
    void loadLearning();
    void loadProposals();
  }, [loadTasks, loadMilestones, loadLearning, loadProposals]); // eslint-disable-line react-hooks/exhaustive-deps -- 보기 키는 처음 한 번만

  // 같은 화면의 과목별 칸에서 일정을 바꾸면 다시 받는다(처음 한 번은 위에서 받았다)
  useEffect(() => {
    if (!refreshKey) return;
    void loadTasks();
    void loadMilestones();
    void loadLearning();
  }, [refreshKey, loadTasks, loadMilestones, loadLearning]);
  // 여기서 바뀐 것을 과목별 칸에 알린다 — 목록이 처음 들어올 때는 알리지 않는다
  const onChangedRef = useRef(onChanged);
  useEffect(() => {
    onChangedRef.current = onChanged;
  }, [onChanged]);
  // 처음 받기·밖에서 다시 받기 직후 1.5초는 알리지 않는다 — 할 일·마일스톤이 따로 도착해 같은 요청을 두 번 보내던 것
  const quietUntil = useRef(0);
  useEffect(() => {
    quietUntil.current = Date.now() + 1500;
  }, [refreshKey]);
  useEffect(() => {
    if (tasks === null || Date.now() < quietUntil.current) return;
    onChangedRef.current?.();
  }, [tasks, milestones]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(timer);
  }, [notice]);

  const pickView = useCallback((v: View) => {
    setView(v);
    try {
      localStorage.setItem(viewKey, v);
    } catch {
      // 무시
    }
  }, [viewKey]);

  const toggleAssist = useCallback(() => {
    setAssistOpen((open) => {
      try {
        localStorage.setItem(ASSIST_KEY, open ? "0" : "1");
      } catch {
        // 무시
      }
      return !open;
    });
  }, []);

  // 키보드: n 추가 칸 · 1~4 보기 전환(Linear식) · Esc 학습 보조 닫기. 입력 중에는 무시
  useEffect(() => {
    if (embedded) return;
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el?.tagName === "INPUT" || el?.tagName === "TEXTAREA" || el?.isContentEditable) return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "Escape" && assistOpen && !openId) toggleAssist();
      if (e.key === "n") {
        e.preventDefault();
        quickRef.current?.focus();
      }
      const i = Number(e.key);
      if (i >= 1 && i <= views.length) pickView(views[i - 1].key);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pickView, assistOpen, openId, toggleAssist, embedded, views]);

  const msMap = useMemo(() => new Map(milestones.map((m) => [m.id, m])), [milestones]);
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (tasks ?? []).filter(
      (x) =>
        matchesFilter(x, filter, today) &&
        (!q || x.title.toLowerCase().includes(q) || x.tags.some((g) => g.toLowerCase().includes(q.replace(/^#/, "")))),
    );
  }, [tasks, query, filter, today]);
  // 마일스톤으로 거르면 달력·타임라인도 그 마일스톤만
  const visibleMilestones = filter.kind === "milestone" ? milestones.filter((m) => m.id === filter.id) : milestones;

  async function create(input: TaskInput) {
    try {
      const created = await api.createTask(input);
      setTasks((all) => [...(all ?? []), created]);
      setPresetDate(null);
      if (created.milestone_id) void loadMilestones();
    } catch {
      setNotice(t("할 일을 만들지 못했습니다."));
    }
  }

  async function createMilestone(body: Partial<Milestone>) {
    try {
      await api.createMilestone(body);
      await loadMilestones();
      void loadLearning();
    } catch {
      setNotice(t("마일스톤을 만들지 못했습니다."));
    }
  }

  // 실패하면 **그 할 일만** 되돌린다 — 예전엔 렌더 시점 목록 전체로 되돌려, 빠르게 옮긴 다른 카드의 성공한 변경까지 지웠다(코드 리뷰 2026-10-12)
  async function update(id: string, patch: TaskInput) {
    const prev = tasks?.find((x) => x.id === id);
    setTasks((all) => all?.map((x) => (x.id === id ? ({ ...x, ...patch } as Task) : x)) ?? all);
    try {
      const saved = await api.updateTask(id, patch);
      setTasks((all) => all?.map((x) => (x.id === id ? saved : x)) ?? all);
      if (saved.spawned_id) {
        setNotice(t("다음 회차를 만들었습니다 ({title})", { title: saved.title }));
        void loadTasks();
      }
      if ("milestone_id" in patch || "status" in patch) void loadMilestones();
    } catch {
      if (prev) setTasks((all) => all?.map((x) => (x.id === id ? prev : x)) ?? all);
      setNotice(t("저장하지 못했습니다. 되돌렸습니다."));
    }
  }

  async function remove(id: string) {
    const prev = tasks?.find((x) => x.id === id);
    setTasks((all) => all?.filter((x) => x.id !== id) ?? all);
    setOpenId(null);
    try {
      await api.deleteTask(id);
      void loadMilestones();
    } catch {
      if (prev) setTasks((all) => (all && !all.some((x) => x.id === id) ? [...all, prev] : all));
      setNotice(t("지우지 못했습니다."));
    }
  }

  const toggleDone = (x: Task) => void update(x.id, { status: x.status === "done" ? "todo" : "done" });
  const shownTask = tasks?.find((x) => x.id === (openId ?? lastOpen)) ?? null;
  const shownDialog = msDialog ?? lastDialog;
  const filterTitle =
    filter.kind === "milestone"
      ? msMap.get(filter.id)?.title
      : filter.kind === "tag"
        ? `#${filter.tag}`
        : filter.kind === "today"
          ? t("오늘")
          : filter.kind === "important"
            ? t("중요")
            : filter.kind === "memo"
              ? t("메모")
              : null;

  const addOn = (d: ISODate) => {
    setPresetDate(d);
    setComposerType("task");
    quickRef.current?.focus();
  };

  return (
    <div className={`tasks-page${embedded ? " is-embedded" : ""}`}>
      {!embedded && <TasksRail
        tasks={tasks ?? []}
        milestones={milestones}
        today={today}
        filter={filter}
        onFilter={setFilter}
        onEditMilestone={setMsDialog}
        onNewMilestone={() => {
          setComposerType("milestone");
          quickRef.current?.focus();
        }}
      />}

      <div className="tasks-main">
        {embedded ? (
          <header data-ui className="flex flex-wrap items-center gap-2">
            <div role="tablist" aria-label={t("보기")} className="flex items-center gap-0.5 rounded-full bg-sunken p-0.5">
              {views.map((v) => (
                <button key={v.key} type="button" role="tab" aria-selected={view === v.key} onClick={() => pickView(v.key)} title={t(v.label)}
                  className={cn("flex h-8 items-center gap-1.5 rounded-full px-3 text-ui transition-colors",
                    view === v.key ? "bg-surface text-ink shadow-[0_1px_3px_rgb(0_0_0/0.08)]" : "text-ink-muted hover:text-ink")}>
                  <Icon name={v.icon} size={15} /> <span className="max-sm:hidden">{t(v.label)}</span>
                </button>
              ))}
            </div>
            <button type="button" onClick={toggleAssist} aria-pressed={assistOpen}
              title={t("복습 예보·시험 준비도 — 켜면 달력·타임라인에도 복습 일정이 겹쳐 보입니다")}
              className={cn("ml-auto flex h-8 items-center gap-1.5 rounded-full px-3 text-ui", assistOpen ? "bg-sunken text-ink" : "text-ink-muted hover:bg-sunken hover:text-ink")}>
              <Icon name="book" size={15} /> <span className="max-sm:hidden">{t("학습 보조")}</span>
            </button>
          </header>
        ) : (
        <header className="tasks-top">
          <div className="view-switch" role="tablist" aria-label={t("보기")}>
            {views.map((v, i) => (
              <button
                key={v.key}
                type="button"
                role="tab"
                aria-selected={view === v.key}
                className={view === v.key ? "on" : undefined}
                onClick={() => pickView(v.key)}
                title={`${t(v.label)} (${i + 1})`}
              >
                <Icon name={v.icon} size={15} />
                <span>{t(v.label)}</span>
              </button>
            ))}
          </div>
          {filterTitle && (
            <button type="button" className="filter-pill" onClick={() => setFilter({ kind: "all" })} title={t("필터 해제")}>
              <Icon name="filter" size={13} />
              <span>{filterTitle}</span>
              <Icon name="x" size={13} />
            </button>
          )}
          <input className="graph-search tasks-search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("찾기 · #태그")} aria-label={t("할 일 찾기")} />
          <button
            type="button"
            className={`assist-toggle${assistOpen ? " on" : ""}`}
            aria-pressed={assistOpen}
            onClick={toggleAssist}
            title={t("복습 예보·시험 준비도 — 켜면 달력·타임라인에도 복습 일정이 겹쳐 보입니다")}
          >
            <Icon name="book" size={15} />
            <span>{t("학습 보조")}</span>
          </button>
        </header>
        )}

        <AgentProposals items={proposals} onDecided={(s) => { if (s.status === "applied") void loadTasks(); }} />

        <Composer
          ref={quickRef}
          today={today}
          milestones={milestones.filter((m) => m.date >= today)}
          type={composerType}
          onType={setComposerType}
          presetDate={presetDate}
          onClearPreset={() => setPresetDate(null)}
          onCreateTask={create}
          onCreateMilestone={createMilestone}
          compact={embedded}
        />

        {/* 보기를 바꾸면 살짝 떠오르며 바뀐다(key로 다시 그린다) */}
        <div className={`tasks-view v-${view}`} key={view}>
          {tasks === null ? (
            <p className="hint tasks-loading">{t("불러오는 중...")}</p>
          ) : view === "week" ? (
            <WeekView tasks={visible} milestones={visibleMilestones} today={today} onOpen={setOpenId} onToggleDone={toggleDone}
              onAddOn={addOn} onOpenMilestone={setMsDialog} />
          ) : view === "board" ? (
            <BoardView
              tasks={visible}
              milestones={msMap}
              today={today}
              onOpen={setOpenId}
              onToggleDone={toggleDone}
              onMove={(id, status, position) => void update(id, { status, position })}
              onAddIn={(s) => {
                setComposerType(s === "backlog" ? "memo" : "task");
                quickRef.current?.focus();
              }}
            />
          ) : view === "list" ? (
            <ListView tasks={visible} milestones={msMap} today={today} onOpen={setOpenId} onToggleDone={toggleDone} />
          ) : view === "timeline" ? (
            <TimelineView
              tasks={visible}
              milestones={visibleMilestones}
              learning={assistOpen ? learning : null}
              today={today}
              onOpen={setOpenId}
              onReschedule={(id, start_date, due_date) => void update(id, { start_date, due_date })}
              onOpenMilestone={setMsDialog}
            />
          ) : (
            <CalendarView
              tasks={visible}
              milestones={visibleMilestones}
              learning={assistOpen ? learning : null}
              today={today}
              onOpen={setOpenId}
              onReschedule={(id, due_date) => void update(id, { due_date })}
              onAddOn={(d) => {
                setPresetDate(d);
                quickRef.current?.focus();
              }}
              onOpenMilestone={setMsDialog}
            />
          )}
        </div>
      </div>

      {assist.mounted && (
        <LearningAssistPanel
          closing={assist.closing}
          data={learning}
          today={today}
          onClose={toggleAssist}
          onMakeTask={(title) => void create({ title, status: "todo", due_date: today, priority: 3, tags: [t("복습")] })}
        />
      )}

      {drawer.mounted && shownTask && (
        <TaskDrawer
          closing={drawer.closing}
          task={shownTask}
          milestones={milestones}
          onChange={(patch) => void update(shownTask.id, patch)}
          onDelete={() => void remove(shownTask.id)}
          onClose={() => setOpenId(null)}
        />
      )}
      {dialog.mounted && shownDialog && (
        <MilestoneDialog
          closing={dialog.closing}
          milestone={shownDialog === "new" ? null : shownDialog}
          today={today}
          onSave={async (body) => {
            if (shownDialog === "new") await api.createMilestone(body);
            else await api.updateMilestone(shownDialog.id, body);
            await loadMilestones();
            void loadLearning();
          }}
          onDelete={
            shownDialog === "new"
              ? undefined
              : async () => {
                  await api.deleteMilestone(shownDialog.id);
                  if (filter.kind === "milestone" && filter.id === shownDialog.id) setFilter({ kind: "all" });
                  await Promise.all([loadMilestones(), loadTasks()]);
                  void loadLearning();
                }
          }
          onClose={() => setMsDialog(null)}
        />
      )}
      {notice && (
        <div className="graph-toast" role="status" onClick={() => setNotice(null)}>
          {notice}
        </div>
      )}
    </div>
  );
}

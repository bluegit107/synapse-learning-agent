"use client";

// 달력(TickTick·Google 캘린더식 월 보기): 마감일 기준으로 할 일, 그날의 마일스톤, 그리고 복습 예보 배지(학습 보조 — 점선, 다른 모양).
// 할 일을 다른 날로 끌어 놓으면 마감일이 바뀐다. 날짜 칸의 +로 그날 마감인 할 일을 바로 추가한다.
import { useState, type DragEvent } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { useI18n } from "@/i18n";
import { fromISO, monthGrid, monthLabel, type ISODate } from "@/lib/dates";
import type { LearningAssist, Milestone, Task } from "@/lib/types";
import { isImportant, MILESTONE_KIND_LABEL } from "./shared";

const MAX_IN_CELL = 3;
const WEEK_KO = ["월", "화", "수", "목", "금", "토", "일"]; // i18n-ignore (영어 요일은 아래에서 고른다)

interface Props {
  tasks: Task[];
  milestones: Milestone[];
  learning: LearningAssist | null;
  today: ISODate;
  onOpen: (id: string) => void;
  onReschedule: (id: string, due: ISODate) => void;
  onAddOn: (date: ISODate) => void;
  onOpenMilestone: (m: Milestone) => void;
}

export function CalendarView({ tasks, milestones, learning, today, onOpen, onReschedule, onAddOn, onOpenMilestone }: Props) {
  const { t, locale } = useI18n();
  const t0 = fromISO(today);
  const [ym, setYm] = useState({ y: t0.getFullYear(), m: t0.getMonth() });
  const [over, setOver] = useState<ISODate | null>(null);
  const [expanded, setExpanded] = useState<ISODate | null>(null);
  const cells = monthGrid(ym.y, ym.m);
  const byDay = new Map<ISODate, Task[]>();
  for (const t of tasks) {
    if (!t.due_date) continue;
    byDay.set(t.due_date, [...(byDay.get(t.due_date) ?? []), t]);
  }
  for (const list of byDay.values())
    list.sort((a, b) => Number(a.status === "done") - Number(b.status === "done") || b.priority - a.priority);
  const msByDay = new Map<ISODate, Milestone[]>();
  for (const m of milestones) msByDay.set(m.date, [...(msByDay.get(m.date) ?? []), m]);
  const forecast = new Map((learning?.forecast ?? []).map((f) => [f.date, f.count]));

  const shift = (n: number) =>
    setYm(({ y, m }) => {
      const d = new Date(y, m + n, 1);
      return { y: d.getFullYear(), m: d.getMonth() };
    });

  function onDrop(e: DragEvent, day: ISODate) {
    e.preventDefault();
    setOver(null);
    const id = e.dataTransfer.getData("text/plain");
    if (id) onReschedule(id, day);
  }

  return (
    <div className="calendar">
      <div className="view-nav">
        <div className="view-nav-group">
          <button type="button" className="icon-btn" onClick={() => shift(-1)} aria-label={t("이전 달")}>
            <Icon name="chevron-left" />
          </button>
          <strong className="cal-title">{monthLabel(ym.y, ym.m, locale)}</strong>
          <button type="button" className="icon-btn" onClick={() => shift(1)} aria-label={t("다음 달")}>
            <Icon name="chevron-right" />
          </button>
          <button type="button" className="chip-btn" onClick={() => setYm({ y: t0.getFullYear(), m: t0.getMonth() })}>
            {t("오늘")}
          </button>
        </div>
        <InfoTip>
          <p>{t("할 일을 다른 날로 끌면 마감일이 바뀝니다")}</p>
          {learning && (
            <p>
              <span className="cal-legend-review">{t("복습 N")}</span> {t("= 그날 복습할 카드")}
            </p>
          )}
        </InfoTip>
      </div>
      <div className="cal-grid" role="grid" aria-label={monthLabel(ym.y, ym.m, locale)}>
        {(locale === "en" ? ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] : WEEK_KO).map((w) => (
          <div key={w} className="cal-wd" role="columnheader">
            {w}
          </div>
        ))}
        {cells.map((d) => {
          const dt = fromISO(d);
          const inMonth = dt.getMonth() === ym.m;
          const list = byDay.get(d) ?? [];
          const showAll = expanded === d;
          // 칸 하나에 3줄까지(마일스톤 포함) — 넘치면 "+n개 더". 펼친 칸은 이웃 위로 떠오른다(겹쳐 그리지 않는다)
          const dayMs = msByDay.get(d) ?? [];
          const slots = Math.max(0, MAX_IN_CELL - dayMs.length);
          const visible = showAll ? list : list.slice(0, slots);
          const hidden = list.length - visible.length;
          const review = forecast.get(d) ?? 0;
          return (
            <div
              key={d}
              role="gridcell"
              className={`cal-cell${inMonth ? "" : " out"}${d === today ? " today" : ""}${over === d ? " over" : ""}${d < today ? " past" : ""}${showAll ? " expanded" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                if (over !== d) setOver(d);
              }}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(null);
              }}
              onDrop={(e) => onDrop(e, d)}
            >
              <div className="cal-cell-head">
                <span className="cal-date">{dt.getDate()}</span>
                <button type="button" className="cal-add" onClick={() => onAddOn(d)} aria-label={t("{date}에 추가", { date: d })}>
                  <Icon name="plus" size={14} />
                </button>
              </div>
              {dayMs.map((m) => (
                <button key={m.id} type="button" className={`cal-ms k-${m.kind}`} onClick={() => onOpenMilestone(m)} title={`${t(MILESTONE_KIND_LABEL[m.kind])} · ${m.title}`}>
                  <Icon name="diamond" size={11} />
                  <span className="cal-ellipsis">{m.title}</span>
                </button>
              ))}
              {visible.map((task) => (
                <button
                  key={task.id}
                  type="button"
                  className={`cal-task${isImportant(task.priority) ? " important" : ""}${task.status === "done" ? " done" : ""}`}
                  draggable
                  onDragStart={(e) => {
                    e.dataTransfer.setData("text/plain", task.id);
                    e.dataTransfer.effectAllowed = "move";
                  }}
                  onClick={() => onOpen(task.id)}
                  title={task.title}
                >
                  {task.due_time && <span className="cal-time">{task.due_time.slice(0, 5)}</span>}
                  {task.title}
                </button>
              ))}
              {(hidden > 0 || showAll) && list.length > slots && (
                <button type="button" className="cal-more" onClick={() => setExpanded(showAll ? null : d)}>
                  {showAll ? t("접기") : t("+{n}개 더", { n: hidden })}
                </button>
              )}
              {review > 0 && (
                <span className="cal-review" title={t("{date} · 복습할 카드 {n}장", { date: d, n: review })}>
                  <Icon name="book" size={11} /> {review}
                </span>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

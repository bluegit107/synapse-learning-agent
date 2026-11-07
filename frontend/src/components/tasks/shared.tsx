"use client";

// 할 일 공통 조각 — 중요 표시, 마감 칩, 할 일 카드(보드·목록·달력이 같이 쓴다)..
// 정보는 라인 아이콘으로(2026-10-02 사용자 피드백), 글자는 화면 언어로.
import type { DragEvent } from "react";
import { StateBadge } from "@/components/graph/node-inspector";
import { Icon } from "@/components/icon";
import { tk, useI18n } from "@/i18n";
import { relativeLabel, type ISODate } from "@/lib/dates";
import type { Milestone, MilestoneKind, Task, TaskStatus } from "@/lib/types";

// 첫 칸은 "메모" — 추가 칸의 기본(날짜·중요도 없이 적어 두는 것). 할 일 칸으로 끌면 할 일이 된다
export const STATUS_LABEL: Record<TaskStatus, string> = {
  backlog: tk("메모@@status"),
  todo: tk("할 일@@status"),
  doing: tk("진행 중"),
  done: tk("완료"),
};
export const STATUSES: TaskStatus[] = ["backlog", "todo", "doing", "done"];
export const MILESTONE_KIND_LABEL: Record<MilestoneKind, string> = {
  exam: tk("시험"),
  deadline: tk("마감"),
  event: tk("일정"),
  goal: tk("목표"),
};
export const MILESTONE_KIND_ICON = { exam: "book", deadline: "flag", event: "calendar", goal: "target" } as const;

// 중요도는 하나의 표시(★)로 단순화했다(2026-10-02 사용자 피드백 — 5단계는 고르기 애매). priority ≥ 3 = 중요
export const isImportant = (priority: number) => priority >= 3;

export function ImportantStar({ priority }: { priority: number }) {
  const { t } = useI18n();
  if (!isImportant(priority)) return null;
  return (
    <span className="star-mark" title={t("중요")} aria-label={t("중요")}>
      <Icon name="star" filled size={14} />
    </span>
  );
}

export function DueChip({ task, today }: { task: Task; today: ISODate }) {
  const { locale } = useI18n();
  if (!task.due_date) return null;
  const late = task.status !== "done" && task.due_date < today;
  const soon = task.status !== "done" && task.due_date === today;
  return (
    <span className={`due-chip${late ? " late" : soon ? " today" : ""}`} title={task.due_date}>
      <Icon name={late ? "alert" : "calendar"} size={12} />
      {relativeLabel(task.due_date, today, locale)}
      {task.due_time ? ` ${task.due_time.slice(0, 5)}` : ""}
      {task.recurrence && <Icon name="repeat" size={12} />}
    </span>
  );
}

interface CardProps {
  task: Task;
  today: ISODate;
  milestone?: Milestone;
  onOpen: (id: string) => void;
  onToggleDone: (task: Task) => void;
  onDragStart?: (e: DragEvent, task: Task) => void;
  compact?: boolean;
}

export function TaskCard({ task, today, milestone, onOpen, onToggleDone, onDragStart, compact }: CardProps) {
  const { t } = useI18n();
  const done = task.status === "done";
  const steps = task.checklist.length;
  const stepsDone = task.checklist.filter((c) => c.done).length;
  return (
    <article
      className={`task-card${done ? " done" : ""}${compact ? " compact" : ""}${task.status === "backlog" ? " memo" : ""}${isImportant(task.priority) ? " important" : ""}`}
      draggable={!!onDragStart}
      onDragStart={onDragStart ? (e) => onDragStart(e, task) : undefined}
      onClick={() => onOpen(task.id)}
      onKeyDown={(e) => e.key === "Enter" && onOpen(task.id)}
      tabIndex={0}
      data-task-id={task.id}
      aria-label={task.title}
    >
      <div className="task-card-row">
        <button
          type="button"
          className={`task-check${done ? " on" : ""}`}
          aria-label={done ? t("완료 취소") : t("완료")}
          onClick={(e) => {
            e.stopPropagation();
            onToggleDone(task);
          }}
        >
          {done && <Icon name="check" size={12} />}
        </button>
        <span className="task-title">{task.title}</span>
        <ImportantStar priority={task.priority} />
      </div>
      {!compact && (task.due_date || steps > 0 || milestone || task.entity || task.source || task.tags.length > 0) && (
        <div className="task-meta">
          <DueChip task={task} today={today} />
          {steps > 0 && (
            <span className="meta-chip" title={t("체크리스트")}>
              <Icon name="checklist" size={12} /> {stepsDone}/{steps}
            </span>
          )}
          {milestone && (
            <span className="meta-chip ms">
              <Icon name="diamond" size={12} /> {milestone.title}
            </span>
          )}
          {task.entity && (
            <span className="meta-chip concept" title={t("연결된 개념 — 지금 학습 상태")}>
              <Icon name="graph" size={12} /> {task.entity.name} {task.entity.state && <StateBadge state={task.entity.state} />}
            </span>
          )}
          {task.source && (
            <span className="meta-chip">
              <Icon name="file" size={12} /> {task.source.name.replace(/\.[^.]+$/, "")}
            </span>
          )}
          {task.tags.map((g) => (
            <span key={g} className="meta-chip tag">
              #{g}
            </span>
          ))}
        </div>
      )}
    </article>
  );
}

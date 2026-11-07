"use client";

// 목록(Things의 오늘·다가오는 묶음): 메모 · 지연 · 오늘 · 내일 · 7일 안 · 이후 · 날짜 없음 · 완료(접힘).
// 메모(날짜 없이 적어 둔 것)는 맨 위 — 잊지 않으려고 적은 것이라 가장 먼저 눈에 띄어야 한다.
// 묶음 안은 우선순위 → 마감 시각 → 순서. 체크 한 번으로 끝낸다.
import { useState } from "react";
import { Icon } from "@/components/icon";
import { tk, useI18n } from "@/i18n";
import { addDays, type ISODate } from "@/lib/dates";
import type { Milestone, Task } from "@/lib/types";
import { TaskCard } from "./shared";

interface Props {
  tasks: Task[];
  milestones: Map<string, Milestone>;
  today: ISODate;
  onOpen: (id: string) => void;
  onToggleDone: (t: Task) => void;
}

const GROUPS = ["memo", "late", "today", "tomorrow", "week", "later", "none"] as const;
type Group = (typeof GROUPS)[number];
const GROUP_LABEL: Record<Group, string> = {
  memo: tk("메모"),
  late: tk("지연"),
  today: tk("오늘"),
  tomorrow: tk("내일"),
  week: tk("7일 안"),
  later: tk("이후"),
  none: tk("날짜 없음"),
};

function groupOf(t: Task, today: ISODate): Group {
  if (!t.due_date) return t.status === "backlog" ? "memo" : "none";
  if (t.due_date < today) return "late";
  if (t.due_date === today) return "today";
  if (t.due_date === addDays(today, 1)) return "tomorrow";
  if (t.due_date <= addDays(today, 7)) return "week";
  return "later";
}

export function ListView({ tasks, milestones, today, onOpen, onToggleDone }: Props) {
  const [showDone, setShowDone] = useState(false);
  const { t: tr } = useI18n();
  const open = tasks.filter((t) => t.status !== "done");
  const done = tasks
    .filter((t) => t.status === "done")
    .sort((a, b) => (b.completed_at ?? "").localeCompare(a.completed_at ?? ""));
  const sorted = [...open].sort(
    (a, b) =>
      (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999") ||
      b.priority - a.priority ||
      (a.status === "backlog" ? b.created_at.localeCompare(a.created_at) : 0) ||
      (a.due_time ?? "99").localeCompare(b.due_time ?? "99") ||
      a.position - b.position,
  );
  return (
    <div className="task-list">
      {GROUPS.map((g) => {
        const items = sorted.filter((t) => groupOf(t, today) === g);
        if (!items.length) return null;
        return (
          <section key={g} className={`list-group g-${g}`}>
            <h3>
              {tr(GROUP_LABEL[g])} <span className="count">{items.length}</span>
            </h3>
            {items.map((t) => (
              <TaskCard
                key={t.id}
                task={t}
                today={today}
                milestone={t.milestone_id ? milestones.get(t.milestone_id) : undefined}
                onOpen={onOpen}
                onToggleDone={onToggleDone}
              />
            ))}
          </section>
        );
      })}
      {open.length === 0 && <p className="hint list-empty">{tr("남은 할 일이 없습니다. 위 입력칸에서 바로 추가하세요.")}</p>}
      {done.length > 0 && (
        <section className="list-group">
          <button type="button" className="btn-ghost" onClick={() => setShowDone((v) => !v)} aria-expanded={showDone}>
            <Icon name={showDone ? "chevron-down" : "chevron-right"} size={14} /> {tr("완료")} {done.length}
          </button>
          {showDone &&
            done.slice(0, 50).map((t) => (
              <TaskCard key={t.id} task={t} today={today} onOpen={onOpen} onToggleDone={onToggleDone} compact />
            ))}
        </section>
      )}
    </div>
  );
}

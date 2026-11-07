"use client";

// 칸반(Linear·Trello식): 나중에 · 할 일 · 진행 중 · 완료. 카드를 끌어 칸·순서를 바꾼다(HTML5 끌어 놓기 — 의존성 없음).
// 키보드 대안: 카드에 포커스하고 Alt+←/→ 칸 이동, Alt+↑/↓ 순서 이동. 순서값은 앞뒤 카드의 중간(분수 인덱스).
import { useState, type DragEvent, type KeyboardEvent } from "react";
import { Icon } from "@/components/icon";
import { useI18n } from "@/i18n";
import type { ISODate } from "@/lib/dates";
import type { Milestone, Task, TaskStatus } from "@/lib/types";
import { STATUS_LABEL, STATUSES, TaskCard } from "./shared";

const GAP = 1024;
const DONE_VISIBLE = 15; // 완료 칸은 최근 것만 펼쳐 둔다

function between(before?: Task, after?: Task): number {
  if (!before && !after) return GAP;
  if (!before) return after!.position - GAP;
  if (!after) return before.position + GAP;
  return (before.position + after.position) / 2;
}

interface Props {
  tasks: Task[];
  milestones: Map<string, Milestone>;
  today: ISODate;
  onOpen: (id: string) => void;
  onToggleDone: (t: Task) => void;
  onMove: (id: string, status: TaskStatus, position: number) => void;
  onAddIn: (status: TaskStatus) => void;
}

export function BoardView({ tasks, milestones, today, onOpen, onToggleDone, onMove, onAddIn }: Props) {
  const [drag, setDrag] = useState<{ id: string; over: TaskStatus | null; index: number } | null>(null);
  const [showAllDone, setShowAllDone] = useState(false);
  const { t } = useI18n();
  const cols = Object.fromEntries(
    STATUSES.map((s) => [
      s,
      tasks
        .filter((t) => t.status === s)
        .sort((a, b) => (s === "done" ? (b.completed_at ?? "").localeCompare(a.completed_at ?? "") : a.position - b.position)),
    ]),
  ) as Record<TaskStatus, Task[]>;

  function dropIndex(e: DragEvent, status: TaskStatus): number {
    // 끌고 있는 카드는 빼고 센다 — drop()이 그 카드를 뺀 목록에 이 번호를 쓴다(예전: 같은 칸에서 아래로 옮기면 한 칸 어긋남)
    const cards = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>(".task-card")].filter((c) => !c.closest(".dragging"));
    const y = e.clientY;
    const i = cards.findIndex((c) => {
      const r = c.getBoundingClientRect();
      return y < r.top + r.height / 2;
    });
    return i === -1 ? cols[status].filter((t) => t.id !== drag?.id).length : i;
  }

  function drop(status: TaskStatus, index: number) {
    if (!drag) return;
    const list = cols[status].filter((t) => t.id !== drag.id);
    onMove(drag.id, status, between(list[index - 1], list[index])); // 완료 칸은 끝낸 시각순으로 보이므로 순서값은 형식상
    setDrag(null);
  }

  function onCardKey(e: KeyboardEvent, task: Task) {
    if (!e.altKey) return;
    const ci = STATUSES.indexOf(task.status);
    const list = cols[task.status];
    const i = list.findIndex((t) => t.id === task.id);
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      const next = STATUSES[ci + (e.key === "ArrowRight" ? 1 : -1)];
      if (!next) return;
      e.preventDefault();
      onMove(task.id, next, between(cols[next][cols[next].length - 1], undefined));
    } else if (task.status !== "done" && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      e.preventDefault();
      const rest = list.filter((t) => t.id !== task.id);
      const at = Math.max(0, Math.min(rest.length, i + (e.key === "ArrowUp" ? -1 : 1)));
      onMove(task.id, task.status, between(rest[at - 1], rest[at]));
    }
  }

  return (
    <div className="board" role="list" aria-label={t("칸반 보드")}>
      {STATUSES.map((s) => {
        const list = cols[s];
        const visible = s === "done" && !showAllDone ? list.slice(0, DONE_VISIBLE) : list;
        const isOver = drag?.over === s;
        return (
          <section
            key={s}
            className={`board-col col-${s}${isOver ? " over" : ""}`}
            role="listitem"
            aria-label={t(STATUS_LABEL[s])}
            onDragOver={(e) => {
              if (!drag) return;
              e.preventDefault();
              const index = dropIndex(e, s);
              if (drag.over !== s || drag.index !== index) setDrag({ ...drag, over: s, index });
            }}
            onDragLeave={(e) => {
              if (drag && !e.currentTarget.contains(e.relatedTarget as Node)) setDrag({ ...drag, over: null });
            }}
            onDrop={(e) => {
              e.preventDefault();
              drop(s, dropIndex(e, s));
            }}
          >
            <header className="board-col-head">
              <h3>{t(STATUS_LABEL[s])}</h3>
              <span className="count">{list.length}</span>
              {s !== "done" && (
                <button type="button" className="col-add" onClick={() => onAddIn(s)} aria-label={t("{col}에 추가", { col: t(STATUS_LABEL[s]) })}>
                  <Icon name="plus" size={14} />
                </button>
              )}
            </header>
            <div className="board-col-body">
              {visible.map((t, i) => (
                <div key={t.id} onKeyDown={(e) => onCardKey(e, t)}>
                  {isOver && drag.id !== t.id && drag.index === visible.slice(0, i).filter((x) => x.id !== drag.id).length && (
                    <div className="drop-line" aria-hidden />
                  )}
                  <div className={drag?.id === t.id ? "dragging" : undefined} onDragEnd={() => setDrag(null)}>
                    <TaskCard
                      task={t}
                      today={today}
                      milestone={t.milestone_id ? milestones.get(t.milestone_id) : undefined}
                      onOpen={onOpen}
                      onToggleDone={onToggleDone}
                      onDragStart={(e, task) => {
                        e.dataTransfer.effectAllowed = "move";
                        e.dataTransfer.setData("text/plain", task.id);
                        setDrag({ id: task.id, over: null, index: -1 });
                      }}
                    />
                  </div>
                </div>
              ))}
              {isOver && drag.index >= visible.filter((x) => x.id !== drag.id).length && <div className="drop-line" aria-hidden />}
              {list.length === 0 && <p className="hint board-empty">–</p>}
              {s === "done" && list.length > DONE_VISIBLE && (
                <button type="button" className="btn-ghost" onClick={() => setShowAllDone((v) => !v)}>
                  {showAllDone ? t("접기") : t("완료 {n}개 더 보기", { n: list.length - DONE_VISIBLE })}
                </button>
              )}
            </div>
          </section>
        );
      })}
      {drag && <span className="sr-only" aria-live="polite">{t("끌어서 칸에 놓으세요")}</span>}
    </div>
  );
}

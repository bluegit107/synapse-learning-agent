"use client";

// 할 일 왼쪽 칸(2026-10-02 사용자 피드백: "시선이 상하로만 반복된다 — 마일스톤을 왼쪽에 리스트처럼").
// 위: 모아 보기(전체·오늘·중요·메모 — 개수와 함께) / 가운데: 마일스톤 목록(종류 아이콘·D-day·진척) / 아래: 태그.
// 고르면 가운데 보기가 그것만 보여 준다. 상용 할 일 도구(Things·Todoist)의 왼쪽 목록과 같은 자리·같은 역할.
import { useState } from "react";
import { Icon, type IconName } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { useI18n } from "@/i18n";
import { dDay, diffDays, type ISODate } from "@/lib/dates";
import type { Milestone, Task } from "@/lib/types";
import { isImportant, MILESTONE_KIND_ICON, MILESTONE_KIND_LABEL } from "./shared";

export type RailFilter =
  | { kind: "all" }
  | { kind: "today" }
  | { kind: "important" }
  | { kind: "memo" }
  | { kind: "milestone"; id: string }
  | { kind: "tag"; tag: string };

export function matchesFilter(t: Task, f: RailFilter, today: ISODate): boolean {
  switch (f.kind) {
    case "all":
      return true;
    case "today":
      return t.status !== "done" && !!t.due_date && t.due_date <= today;
    case "important":
      return t.status !== "done" && isImportant(t.priority);
    case "memo":
      return t.status === "backlog";
    case "milestone":
      return t.milestone_id === f.id;
    case "tag":
      return t.tags.includes(f.tag);
  }
}

const same = (a: RailFilter, b: RailFilter) => JSON.stringify(a) === JSON.stringify(b);

interface Props {
  tasks: Task[];
  milestones: Milestone[];
  today: ISODate;
  filter: RailFilter;
  onFilter: (f: RailFilter) => void;
  onEditMilestone: (m: Milestone) => void;
  onNewMilestone: () => void;
}

export function TasksRail({ tasks, milestones, today, filter, onFilter, onEditMilestone, onNewMilestone }: Props) {
  const { t } = useI18n();
  const [showPast, setShowPast] = useState(false);
  const count = (f: RailFilter) => tasks.filter((x) => matchesFilter(x, f, today) && (f.kind === "all" ? x.status !== "done" : true)).length;
  const smart: { f: RailFilter; icon: IconName; label: string }[] = [
    { f: { kind: "all" }, icon: "inbox", label: t("전체") },
    { f: { kind: "today" }, icon: "calendar", label: t("오늘") },
    { f: { kind: "important" }, icon: "star", label: t("중요") },
    { f: { kind: "memo" }, icon: "note", label: t("메모@@list") },
  ];
  const upcoming = milestones.filter((m) => m.date >= today);
  const past = milestones.filter((m) => m.date < today).reverse();
  const tags = [...new Set(tasks.filter((x) => x.status !== "done").flatMap((x) => x.tags))].sort();

  const msRow = (m: Milestone) => {
    const active = same(filter, { kind: "milestone", id: m.id });
    const pct = m.task_total ? m.task_done / m.task_total : 0;
    return (
      <li key={m.id} className={`rail-ms k-${m.kind}${active ? " on" : ""}${m.date < today ? " past" : ""}`}>
        <button type="button" className="rail-ms-main" onClick={() => onFilter(active ? { kind: "all" } : { kind: "milestone", id: m.id })} title={t(MILESTONE_KIND_LABEL[m.kind])}>
          <span className="rail-ms-icon">
            <Icon name={MILESTONE_KIND_ICON[m.kind]} size={15} />
          </span>
          <span className="rail-ms-text">
            <span className="rail-ms-title">{m.title}</span>
            {m.task_total > 0 && (
              <span className="rail-ms-progress" aria-label={t("할 일 {done}/{total}", { done: m.task_done, total: m.task_total })}>
                <i style={{ width: `${pct * 100}%` }} />
              </span>
            )}
          </span>
          <span className={`rail-dday${diffDays(m.date, today) >= 0 && diffDays(m.date, today) <= 3 ? " soon" : ""}`}>
            {dDay(m.date, today)}
          </span>
        </button>
        <button type="button" className="rail-ms-edit" onClick={() => onEditMilestone(m)} aria-label={t("{title} 고치기", { title: m.title })}>
          <Icon name="pencil" size={14} />
        </button>
      </li>
    );
  };

  return (
    <nav className="tasks-rail" aria-label={t("할 일 모아 보기")}>
      <ul className="rail-smart">
        {smart.map((s) => (
          <li key={s.f.kind}>
            <button type="button" className={same(filter, s.f) ? "on" : undefined} onClick={() => onFilter(s.f)} aria-current={same(filter, s.f) ? "true" : undefined}>
              <Icon name={s.icon} size={16} filled={s.f.kind === "important" && same(filter, s.f)} />
              <span>{s.label}</span>
              <span className="rail-count">{count(s.f) || ""}</span>
            </button>
          </li>
        ))}
      </ul>

      <section className="rail-section">
        <header>
          <h2>
            {t("마일스톤@@list")}
            <InfoTip>{t("시험·마감·발표 같은 날을 추가하면 D-day와 함께 여기 모입니다")}</InfoTip>
          </h2>
          <button type="button" className="rail-add" onClick={onNewMilestone} aria-label={t("마일스톤 추가")} title={t("마일스톤 추가")}>
            <Icon name="plus" size={14} />
          </button>
        </header>
        {upcoming.length === 0 && past.length === 0 ? (
          <button type="button" className="rail-empty-add" onClick={onNewMilestone}>
            <Icon name="plus" size={13} /> {t("새 마일스톤")}
          </button>
        ) : (
          <ul className="rail-ms-list">{upcoming.map(msRow)}</ul>
        )}
        {past.length > 0 && (
          <>
            <button type="button" className="rail-more" onClick={() => setShowPast((v) => !v)} aria-expanded={showPast}>
              <Icon name={showPast ? "chevron-down" : "chevron-right"} size={14} />
              <span>{t("지난 마일스톤 {n}", { n: past.length })}</span>
            </button>
            {showPast && <ul className="rail-ms-list past-list">{past.map(msRow)}</ul>}
          </>
        )}
      </section>

      {tags.length > 0 && (
        <section className="rail-section">
          <header>
            <h2>{t("태그")}</h2>
          </header>
          <ul className="rail-tags">
            {tags.map((g) => {
              const f: RailFilter = { kind: "tag", tag: g };
              return (
                <li key={g}>
                  <button type="button" className={same(filter, f) ? "on" : undefined} onClick={() => onFilter(same(filter, f) ? { kind: "all" } : f)}>
                    #{g}
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </nav>
  );
}

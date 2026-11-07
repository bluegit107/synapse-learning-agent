"use client";

// 타임라인(Notion·Asana식): 6주 창에 할 일을 시작~마감 막대로, 마일스톤은 세로선 + 마름모.
// 막대를 끌면 날짜가 함께 밀리고, 오른쪽 끝을 끌면 마감만 바뀐다(하루 단위로 맞춘다).
// 맨 아래 "복습 예보" 줄은 FSRS가 정한 날짜별 복습 카드 수 — 내 할 일과 섞지 않고 다른 모양(점선 막대)으로 둔다.
import { useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { useI18n } from "@/i18n";
import { addDays, diffDays, fromISO, shortDate, weekStart, weekdayLabel, type ISODate } from "@/lib/dates";
import type { LearningAssist, Milestone, Task } from "@/lib/types";
import { ImportantStar, MILESTONE_KIND_LABEL, isImportant } from "./shared";

const DAY = 34; // 하루 폭(px)
const SPAN = 42; // 6주

interface Props {
  tasks: Task[];
  milestones: Milestone[];
  learning: LearningAssist | null;
  today: ISODate;
  onOpen: (id: string) => void;
  onReschedule: (id: string, start: ISODate | null, due: ISODate | null) => void;
  onOpenMilestone: (m: Milestone) => void;
}

interface Drag {
  id: string;
  mode: "move" | "end";
  x0: number;
  days: number;
}

export function TimelineView({ tasks, milestones, learning, today, onOpen, onReschedule, onOpenMilestone }: Props) {
  const [offset, setOffset] = useState(0); // 주 단위 이동
  const { t: tr, locale } = useI18n();
  const [drag, setDrag] = useState<Drag | null>(null);
  const moved = useRef(false);
  const start = addDays(weekStart(today), -7 + offset * 7);
  const end = addDays(start, SPAN - 1);
  const days = Array.from({ length: SPAN }, (_, i) => addDays(start, i));
  const col = (d: ISODate) => diffDays(d, start);

  const rows = tasks
    .filter((t) => {
      const a = t.start_date ?? t.due_date;
      const b = t.due_date ?? t.start_date;
      return a && b && b >= start && a <= end;
    })
    .sort((a, b) => (a.start_date ?? a.due_date!).localeCompare(b.start_date ?? b.due_date!) || b.priority - a.priority);
  const undated = tasks.filter((t) => !t.start_date && !t.due_date && t.status !== "done").length;
  const msInRange = milestones.filter((m) => m.date >= start && m.date <= end);
  // 가까운 마일스톤은 이름표가 겹친다(2026-10-02 사용자 피드백) — 앞 이름표와 겹치면 아래 줄로 비튼다.
  // 이름표 폭은 글자 수로 어림(한글 13px·그 밖 7px + 마름모·여백 26px)
  const msLanes = (() => {
    const lastRight: number[] = [];
    const lane = new Map<string, number>();
    for (const m of [...msInRange].sort((a, b) => a.date.localeCompare(b.date))) {
      const x = col(m.date) * DAY + DAY / 2 - 7;
      const w = [...m.title].reduce((sum, ch) => sum + (/[\uac00-\ud7a3]/.test(ch) ? 13 : 7), 26);
      let i = lastRight.findIndex((r) => x > r + 8);
      if (i === -1) i = lastRight.length;
      lastRight[i] = x + w;
      lane.set(m.id, i);
    }
    return { lane, count: Math.max(1, lastRight.length) };
  })();
  const forecast = new Map((learning?.forecast ?? []).map((f) => [f.date, f.count]));
  const maxF = Math.max(1, ...days.map((d) => forecast.get(d) ?? 0));
  const peak = days.reduce<ISODate | null>((best, d) => ((forecast.get(d) ?? 0) > (best ? forecast.get(best) ?? 0 : 0) ? d : best), null);

  function beginDrag(e: ReactPointerEvent, t: Task, mode: Drag["mode"]) {
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    moved.current = false;
    setDrag({ id: t.id, mode, x0: e.clientX, days: 0 });
  }
  function onMove(e: ReactPointerEvent) {
    if (!drag) return;
    const d = Math.round((e.clientX - drag.x0) / DAY);
    if (d !== drag.days) {
      moved.current = true;
      setDrag({ ...drag, days: d });
    }
  }
  function endDrag(t: Task) {
    if (!drag) return;
    const d = drag.days;
    setDrag(null);
    if (!d) return;
    if (drag.mode === "move") {
      onReschedule(t.id, t.start_date ? addDays(t.start_date, d) : null, t.due_date ? addDays(t.due_date, d) : null);
    } else {
      // 끝 끌기 = 마감만 바꾼다. 시작보다 앞으로 끌면 시작도 그날로
      const due = addDays(t.due_date ?? t.start_date!, d);
      onReschedule(t.id, t.start_date && due < t.start_date ? due : t.start_date, due);
    }
  }

  const monthLabel = (d: ISODate) => (locale === "en" ? shortDate(d, "en").split(" ")[0] : `${fromISO(d).getMonth() + 1}월`); // i18n-ignore
  return (
    <div className="timeline">
      <div className="view-nav">
        <div className="view-nav-group">
          <button type="button" className="icon-btn" onClick={() => setOffset((o) => o - 1)} aria-label={tr("이전 주")}>
            <Icon name="chevron-left" />
          </button>
          <strong className="cal-title">
            {shortDate(start, locale)} – {shortDate(end, locale)}
          </strong>
          <button type="button" className="icon-btn" onClick={() => setOffset((o) => o + 1)} aria-label={tr("다음 주")}>
            <Icon name="chevron-right" />
          </button>
          <button type="button" className="chip-btn" onClick={() => setOffset(0)}>
            {tr("오늘")}
          </button>
        </div>
        <InfoTip>
          <p>{tr("막대를 끌면 날짜가, 끝을 끌면 마감이 바뀝니다")}</p>
          {undated > 0 && <p>{tr("날짜 없는 할 일 {n}개는 보드·목록에", { n: undated })}</p>}
        </InfoTip>
      </div>
      <div className="timeline-scroll">
        <div className="timeline-grid" style={{ width: 200 + SPAN * DAY }}>
          {/* 머리: 월·날짜·요일 */}
          <div className="tl-head">
            <div className="tl-label tl-corner" />
            {days.map((d) => {
              const dt = fromISO(d);
              const wd = dt.getDay();
              return (
                <div key={d} className={`tl-day${d === today ? " today" : ""}${wd === 0 || wd === 6 ? " weekend" : ""}`} style={{ width: DAY }}>
                  {dt.getDate() === 1 || d === start ? <span className="tl-month">{monthLabel(d)}</span> : null}
                  <span className="tl-date">{dt.getDate()}</span>
                  <span className="tl-wd">{weekdayLabel(d, locale)}</span>
                </div>
              );
            })}
          </div>

          <div className="tl-body">
            {/* 주말 음영·오늘 선·마일스톤 세로선은 행 뒤에 깐다 */}
            <div className="tl-backdrop" style={{ left: 200 }} aria-hidden>
              {days.map((d) => {
                const wd = fromISO(d).getDay();
                return <span key={d} className={wd === 0 || wd === 6 ? "we" : undefined} style={{ width: DAY }} />;
              })}
              {today >= start && today <= end && <i className="tl-today-line" style={{ left: col(today) * DAY + DAY / 2 }} />}
              {msInRange.map((m) => (
                <i key={m.id} className={`tl-ms-line k-${m.kind}`} style={{ left: col(m.date) * DAY + DAY / 2 }} />
              ))}
            </div>

            {msInRange.length > 0 && (
              <div className="tl-row tl-ms-row" style={{ minHeight: 14 + msLanes.count * 22 }}>
                <div className="tl-label">{tr("마일스톤")}</div>
                <div className="tl-track">
                  {msInRange.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      className={`tl-ms k-${m.kind}`}
                      style={{ left: col(m.date) * DAY + DAY / 2, top: 6 + (msLanes.lane.get(m.id) ?? 0) * 22 }}
                      onClick={() => onOpenMilestone(m)}
                      title={`${tr(MILESTONE_KIND_LABEL[m.kind])} · ${m.date}`}
                    >
                      <i aria-hidden />
                      <span>{m.title}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {rows.map((t) => {
              const a = t.start_date ?? t.due_date!;
              const b = t.due_date ?? t.start_date!;
              const dd = drag?.id === t.id ? drag.days : 0;
              const s0 = drag?.id === t.id && drag.mode === "move" ? addDays(a, dd) : a;
              const e0 = drag?.id === t.id ? addDays(b, dd) : b;
              const left = Math.max(0, col(s0)) * DAY;
              const right = (Math.min(SPAN - 1, col(e0)) + 1) * DAY;
              const point = !t.start_date || !t.due_date;
              return (
                <div key={t.id} className={`tl-row${t.status === "done" ? " done" : ""}`}>
                  <button type="button" className="tl-label tl-task-label" onClick={() => onOpen(t.id)} title={t.title}>
                    <ImportantStar priority={t.priority} />
                    <span>{t.title}</span>
                  </button>
                  <div className="tl-track" onPointerMove={onMove}>
                    <div
                      className={`tl-bar${isImportant(t.priority) ? " important" : ""}${point ? " point" : ""}${drag?.id === t.id ? " dragging" : ""}`}
                      style={point ? { left: left + DAY / 2 - 9 } : { left: left + 3, width: Math.max(DAY - 6, right - left - 6) }}
                      onPointerDown={(e) => beginDrag(e, t, "move")}
                      onPointerUp={() => endDrag(t)}
                      onPointerCancel={() => setDrag(null)}
                      onClick={() => !moved.current && onOpen(t.id)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => e.key === "Enter" && onOpen(t.id)}
                      aria-label={`${t.title} ${a}${a !== b ? ` ~ ${b}` : ""}`}
                      title={`${t.title} · ${a}${a !== b ? ` ~ ${b}` : ""}`}
                    >
                      {!point && <span className="tl-bar-text">{t.title}</span>}
                      {!point && (
                        <span
                          className="tl-handle"
                          onPointerDown={(e) => beginDrag(e, t, "end")}
                          onPointerUp={(e) => {
                            e.stopPropagation();   // 막대의 onPointerUp까지 올라가 저장이 두 번 나가던 것(코드 리뷰 2026-10-12)
                            endDrag(t);
                          }}
                          aria-hidden
                        />
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
            {rows.length === 0 && (
              <div className="tl-row">
                <div className="tl-label hint">–</div>
              </div>
            )}

            {/* 학습 보조 줄 — 복습 예보(FSRS). 학습 보조를 켰을 때만. 단일 계열이라 범례 없이 줄 이름이 계열 이름이다 */}
            {learning && (
            <div className="tl-row tl-learning">
              <div className="tl-label">
                <Icon name="book" size={14} /> {tr("복습 예보")}
              </div>
              <div className="tl-track tl-forecast">
                {days.map((d) => {
                  const n = forecast.get(d) ?? 0;
                  return (
                    <div key={d} className="tl-f-cell" style={{ width: DAY }} data-tip={tr("{date} · 복습 {n}장", { date: d, n })}>
                      {n > 0 && <i style={{ height: `${Math.max(8, (n / maxF) * 100)}%` }} />}
                      {n > 0 && (d === today || d === peak) && <b>{n}</b>}
                    </div>
                  );
                })}
              </div>
            </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

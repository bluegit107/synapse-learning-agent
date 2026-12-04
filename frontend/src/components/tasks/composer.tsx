"use client";

// 추가 칸 하나로 메모·할 일·마일스톤. 기본은 "메모": 적고 Enter면 끝.
// 한 줄로 얇게(2026-10-02 관리자: "얇게 만들어 상단에") — [종류] [입력칸] [아이콘 옵션들] [추가]. 아이콘은 라인, 이름은 말풍선.
// 오목한 우물 한 겹 안에 평평한 버튼 — 뉴모픽 층을 겹치지 않는다.
import { forwardRef, useEffect, useRef, useState, type FormEvent } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { Select } from "@/components/select";
import { tk, useI18n } from "@/i18n";
import { addDays, fromISO, nextWeekday, relativeLabel, shortDate, type ISODate } from "@/lib/dates";
import { usePresence } from "@/lib/presence";
import type { Milestone, MilestoneKind, Recurrence, TaskInput } from "@/lib/types";
import { MILESTONE_KIND_LABEL } from "./shared";

export type ComposerType = "memo" | "task" | "milestone";
// 입력칸 안 문구는 설명이 아니라 예시 — 설명은 ⓘ 안에(2026-10-07 사용자 피드백)
const TYPES: { key: ComposerType; label: string; hint: string }[] = [
  { key: "memo", label: tk("메모@@type"), hint: tk("메모 추가") },
  { key: "task", label: tk("할 일@@type"), hint: tk("할 일 추가") },
  { key: "milestone", label: tk("마일스톤"), hint: tk("마일스톤 추가") },
];
const RECUR: { value: Recurrence | ""; label: string }[] = [
  { value: "", label: tk("반복 안 함") },
  { value: "daily", label: tk("매일") },
  { value: "weekdays", label: tk("평일마다") },
  { value: "weekly", label: tk("매주") },
  { value: "monthly", label: tk("매월") },
];

function DateMenu({ value, today, onChange, label, required }: {
  value: ISODate | null;
  today: ISODate;
  onChange: (d: ISODate | null) => void;
  label: string;
  required?: boolean;
}) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const pop = usePresence(open, 160);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("pointerdown", close);
    window.addEventListener("keydown", esc);
    return () => {
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("keydown", esc);
    };
  }, [open]);
  const presets: [string, ISODate][] = [
    [t("오늘"), today],
    [t("내일"), addDays(today, 1)],
    [t("이번 주 금요일"), fromISO(today).getDay() === 5 ? today : nextWeekday(today, 5)],
    [t("다음 주 월요일"), nextWeekday(today, 1)],
    [t("일주일 뒤"), addDays(today, 7)],
  ];
  return (
    <div className="cm-menu" ref={ref}>
      <button type="button" className={`cm-opt${value ? " on" : ""}`} onClick={() => setOpen((v) => !v)} aria-expanded={open} title={label}>
        <Icon name="calendar" />
        <span>{value ? relativeLabel(value, today, locale) : label}</span>
      </button>
      {pop.mounted && (
        <div className={`cm-pop${pop.closing ? " is-closing" : ""}`} role="menu">
          {presets.map(([name, d]) => (
            <button
              key={name}
              type="button"
              role="menuitem"
              className={value === d ? "on" : undefined}
              onClick={() => {
                onChange(d);
                setOpen(false);
              }}
            >
              <span>{name}</span>
              <span className="hint">{shortDate(d, locale)}</span>
            </button>
          ))}
          <label className="cm-pick">
            <span>{t("직접 고르기")}</span>
            <input
              type="date"
              value={value ?? ""}
              onChange={(e) => {
                onChange(e.target.value || null);
                if (e.target.value) setOpen(false);
              }}
            />
          </label>
          {value && !required && (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                onChange(null);
                setOpen(false);
              }}
            >
              <span>{t("날짜 지우기")}</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}

interface Props {
  today: ISODate;
  milestones: Milestone[];
  type: ComposerType;
  onType: (t: ComposerType) => void;
  presetDate?: ISODate | null; // 달력 날짜 칸의 + 를 눌렀을 때
  onClearPreset?: () => void;
  onCreateTask: (input: TaskInput) => Promise<void>;
  onCreateMilestone: (body: Partial<Milestone>) => Promise<void>;
  compact?: boolean; // 일정 탭(11-30): 할 일·일정 둘만, 메모·중요·설명 없이 — 줄이 덜 복잡하게
}

export const Composer = forwardRef<HTMLInputElement, Props>(function Composer(
  { today, milestones, type, onType, presetDate, onClearPreset, onCreateTask, onCreateMilestone, compact = false },
  ref,
) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const [important, setImportant] = useState(false);
  const [date, setDate] = useState<ISODate | null>(null);
  const [time, setTime] = useState("");
  const [milestoneId, setMilestoneId] = useState("");
  const [recurrence, setRecurrence] = useState<Recurrence | "">("");
  const [kind, setKind] = useState<MilestoneKind>("event"); // 가장 중립적인 기본값 — 시험이면 골라서 바꾼다
  const [busy, setBusy] = useState(false);

  // 달력에서 날짜를 골라 들어오면 그 날짜의 할 일로
  const [seenPreset, setSeenPreset] = useState<ISODate | null>(null);
  if (presetDate && presetDate !== seenPreset) {
    setSeenPreset(presetDate);
    setDate(presetDate);
    if (type === "memo") onType("task");
  }

  const canSubmit = text.trim().length > 0 && (type !== "milestone" || !!date) && !busy;

  function reset() {
    setText("");
    setImportant(false);
    setDate(null);
    setTime("");
    setMilestoneId("");
    setRecurrence("");
    onClearPreset?.();
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    try {
      if (type === "milestone") {
        await onCreateMilestone({ title: text.trim(), kind, date: date! });
      } else {
        await onCreateTask({
          title: text.trim(),
          // 메모 = 첫 칸(메모), 할 일 = 할 일 칸. 메모를 할 일 칸으로 끌면 할 일이 된다
          status: type === "memo" ? "backlog" : "todo",
          priority: important ? 3 : 0,
          due_date: date,
          due_time: type === "task" && date && time ? `${time}:00` : null,
          milestone_id: type === "task" && milestoneId ? milestoneId : null,
          recurrence: type === "task" && date && recurrence ? recurrence : null,
        });
      }
      reset();
    } finally {
      setBusy(false);
    }
  }

  const current = TYPES.find((x) => x.key === type)!;
  return (
    <form className={`composer t-${type}`} onSubmit={submit}>
      <div className="cm-types" role="tablist" aria-label={t("무엇을 추가할까요")}>
        {TYPES.filter((x) => !compact || x.key !== "memo").map((x) => (
          <button key={x.key} type="button" role="tab" aria-selected={type === x.key} className={type === x.key ? "on" : undefined} onClick={() => onType(x.key)}>
            <Icon name={x.key === "memo" ? "note" : x.key === "task" ? "check" : "diamond"} size={14} />
            <span>{compact && x.key === "milestone" ? t("일정") : t(x.label)}</span>
          </button>
        ))}
      </div>
      {!compact && <InfoTip>
        <p>
          <strong>{t("메모@@type")}</strong> — {t("날짜 없이 잊지 않게 적어 두는 것. 보드 첫 칸에 모입니다.")}
        </p>
        <p>
          <strong>{t("할 일@@type")}</strong> — {t("마감·시각·반복·마일스톤을 붙일 수 있습니다.")}
        </p>
        <p>
          <strong>{t("마일스톤")}</strong> — {t("시험·제출 마감·발표 같은 그날의 일. 날짜가 필요합니다.")}
        </p>
        <p className="hint">{t("Enter로 추가 · Esc로 지우기 · n 키로 이 칸에 바로 오기")}</p>
      </InfoTip>}
      <input
        ref={ref}
        className="cm-input"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={t(current.hint)}
        aria-label={t(current.label)}
        onKeyDown={(e) => e.key === "Escape" && (reset(), (e.target as HTMLInputElement).blur())}
      />
      <div className="cm-opts">
        {type !== "milestone" && !compact && (
          <button
            type="button"
            className={`cm-opt star${important ? " on" : ""}`}
            aria-pressed={important}
            onClick={() => setImportant((v) => !v)}
            title={t("중요한 것은 왼쪽 '중요'에 모입니다")}
          >
            <Icon name="star" filled={important} />
            <span>{t("중요")}</span>
          </button>
        )}
        {type === "milestone" && (
          <Select
            className="cm-select"
            value={kind}
            ariaLabel={t("마일스톤 종류")}
            onChange={(v) => setKind(v as MilestoneKind)}
            options={(Object.keys(MILESTONE_KIND_LABEL) as MilestoneKind[]).map((k) => ({ value: k, label: t(MILESTONE_KIND_LABEL[k]) }))}
          />
        )}
        <DateMenu
          value={date}
          today={today}
          onChange={setDate}
          label={type === "milestone" ? t("날짜(필수)") : type === "task" ? t("마감") : t("날짜")}
          required={type === "milestone"}
        />
        {type === "task" && date && (
          <label className="cm-opt cm-time" title={t("시각")}>
            <Icon name="clock" />
            <input type="time" value={time} onChange={(e) => setTime(e.target.value)} aria-label={t("시각")} />
          </label>
        )}
        {type === "task" && milestones.length > 0 && (
          <Select
            className="cm-select"
            value={milestoneId}
            ariaLabel={t("마일스톤에 묶기")}
            onChange={setMilestoneId}
            options={[{ value: "", label: t("마일스톤 없음") }, ...milestones.map((m) => ({ value: m.id, label: m.title }))]}
          />
        )}
        {type === "task" && date && (
          <Select
            className="cm-select"
            value={recurrence}
            ariaLabel={t("반복")}
            onChange={(v) => setRecurrence(v as Recurrence | "")}
            options={RECUR.map((r) => ({ value: r.value, label: t(r.label) }))}
          />
        )}
      </div>
      <button type="submit" className="cm-submit" disabled={!canSubmit} aria-label={t("추가")}>
        <Icon name="plus" />
        <span>{t("추가")}</span>
      </button>
    </form>
  );
});

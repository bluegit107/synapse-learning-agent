// 수업 시간표 도우미(alembic 0036 · 0039) — 시간표 화면은 일정 탭(components/app/schedule.tsx).
// 지금인지는 브라우저 시각으로 정한다(서버는 시간표만 저장). 로비 '이어서 하기'가 지금(곧) 수업인 노트북을 먼저 띄운다.
import { tk } from "@/i18n";
import type { ClassSlot } from "@/lib/types";

export const WEEKDAYS = [tk("월"), tk("화"), tk("수"), tk("목"), tk("금"), tk("토"), tk("일")];
const SOON_MIN = 60;

const minutes = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));

/** 지금 수업 중인 칸, 없으면 오늘 SOON_MIN분 안에 시작하는 칸. */
export function currentClass(slots: ClassSlot[], now: Date): { slot: ClassSlot; live: boolean } | null {
  const wd = (now.getDay() + 6) % 7;   // JS 0 = 일요일 → 0 = 월요일
  const m = now.getHours() * 60 + now.getMinutes();
  const today = slots.filter((s) => s.weekday === wd);
  const live = today.find((s) => minutes(s.start) <= m && m < minutes(s.end));
  if (live) return { slot: live, live: true };
  const soon = today.filter((s) => minutes(s.start) > m && minutes(s.start) - m <= SOON_MIN).sort((a, b) => minutes(a.start) - minutes(b.start))[0];
  return soon ? { slot: soon, live: false } : null;
}

/** 지금 수업 중이면 그 칸, 아니면 다음에 시작하는 칸(이번 주에 지났으면 다음 주). */
export function nextClass(slots: ClassSlot[], now: Date): ClassSlot | null {
  const WEEK = 7 * 1440;
  const wd = (now.getDay() + 6) % 7;
  const m = now.getHours() * 60 + now.getMinutes();
  const until = (s: ClassSlot) => {
    if (s.weekday === wd && minutes(s.start) <= m && m < minutes(s.end)) return 0;
    const d = ((s.weekday - wd + 7) % 7) * 1440 + minutes(s.start) - m;
    return d < 0 ? d + WEEK : d;
  };
  return [...slots].sort((a, b) => until(a) - until(b))[0] ?? null;
}

// 현지 날짜(YYYY-MM-DD) 도우미 — 할 일의 날짜는 시각이 아니라 "날"이다. Date 객체는 현지 자정으로만 만든다.
// 의존성 없음(Node 테스트에서 바로 불러 쓴다).

export type ISODate = string;

export function toISO(d: Date): ISODate {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

export function fromISO(s: ISODate): Date {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function addDays(s: ISODate, n: number): ISODate {
  const d = fromISO(s);
  d.setDate(d.getDate() + n);
  return toISO(d);
}

export function diffDays(a: ISODate, b: ISODate): number {
  return Math.round((fromISO(a).getTime() - fromISO(b).getTime()) / 86_400_000);
}

// 주는 월요일에 시작한다(한국 달력 관습)
export function weekStart(s: ISODate): ISODate {
  const wd = (fromISO(s).getDay() + 6) % 7; // 월=0
  return addDays(s, -wd);
}

export function monthGrid(year: number, month0: number): ISODate[] {
  const first = toISO(new Date(year, month0, 1));
  const start = weekStart(first);
  return Array.from({ length: 42 }, (_, i) => addDays(start, i));
}

// 화면 언어별 요일·상대 표기. 기본은 한국어
export type Lang = "ko" | "en";
const WD: Record<Lang, string[]> = {
  ko: ["일", "월", "화", "수", "목", "금", "토"], // i18n-ignore
  en: ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
};
const WD_LONG_EN = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTH_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const REL: Record<Lang, [string, string, string]> = { ko: ["오늘", "내일", "어제"], en: ["Today", "Tomorrow", "Yesterday"] }; // i18n-ignore

export function weekdayLabel(s: ISODate, lang: Lang = "ko"): string {
  return WD[lang][fromISO(s).getDay()];
}

// 날짜 한 줄: ko "10/5 (일)" · en "Oct 5 (Sun)"
export function shortDate(s: ISODate, lang: Lang = "ko"): string {
  const dt = fromISO(s);
  return lang === "en"
    ? `${MONTH_EN[dt.getMonth()]} ${dt.getDate()} (${weekdayLabel(s, lang)})`
    : `${dt.getMonth() + 1}/${dt.getDate()} (${weekdayLabel(s, lang)})`;
}

// "오늘", "내일", "어제", "월요일", "10/5 (일)" — 마감 칩
export function relativeLabel(s: ISODate, today: ISODate, lang: Lang = "ko"): string {
  const d = diffDays(s, today);
  if (d === 0) return REL[lang][0];
  if (d === 1) return REL[lang][1];
  if (d === -1) return REL[lang][2];
  if (d > 1 && d < 7) return lang === "en" ? WD_LONG_EN[fromISO(s).getDay()] : `${weekdayLabel(s)}요일`; // i18n-ignore
  return shortDate(s, lang);
}

export function monthLabel(year: number, month0: number, lang: Lang = "ko"): string {
  return lang === "en" ? `${MONTH_EN[month0]} ${year}` : `${year}년 ${month0 + 1}월`; // i18n-ignore
}

export function dDay(s: ISODate, today: ISODate): string {
  const d = diffDays(s, today);
  return d === 0 ? "D-day" : d > 0 ? `D-${d}` : `D+${-d}`;
}

// 다음 X요일(0=일 … 6=토). 오늘이 그 요일이면 일주일 뒤
export function nextWeekday(today: ISODate, wd: number): ISODate {
  const cur = fromISO(today).getDay();
  return addDays(today, ((wd - cur + 7) % 7) || 7);
}

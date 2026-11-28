// 수업 도우미의 '어디·언제' — 순수 함수라 node --test로 검사한다(tests/lecture-assist.test.ts).
//   어디: 도우미 메모는 녹음에서 따온 말(quote)과 가장 많이 겹치는 슬라이드 줄 옆에 붙인다(쪽 글자 층 대조, LLM 없음).
//   언제: 기본은 사용자가 요청할 때만. '자동 메모'를 켜면 강조 단서가 들린 조각에서만, 같은 쪽 2분에 1번, 한 시간에 상한,
//         필기 중(최근 펜 입력)에는 미룬다 — 수업 중 엉뚱한 때 끼어들지 않게.

export interface TextLine {
  top: number; // 쪽 높이 기준 0~1
  text: string;
}

function grams(s: string): Set<string> {
  const t = s.toLowerCase().replace(/[\s\p{P}\p{S}]+/gu, "");
  const out = new Set<string>();
  for (let i = 0; i < t.length - 1; i++) out.add(t.slice(i, i + 2));
  return out;
}

// 줄마다 quote와 겹치는 2글자 조각 비율 — 가장 높은 줄의 번호(겹침이 MIN_OVERLAP 미만이면 -1: 억지로 붙이지 않는다)
export const MIN_OVERLAP = 0.18;

export function pickLine(lines: TextLine[], quote: string): number {
  const q = grams(quote);
  if (!q.size) return -1;
  let best = -1;
  let score = 0;
  lines.forEach((l, i) => {
    const g = grams(l.text);
    if (g.size < 2) return;
    let hit = 0;
    for (const x of g) if (q.has(x)) hit++;
    const s = hit / Math.min(g.size, q.size);
    if (s > score) {
      score = s;
      best = i;
    }
  });
  return score >= MIN_OVERLAP ? best : -1;
}

// 메모 위치(쪽 기준 0~1) — 고른 줄 높이에, 오른쪽 여백. 같은 쪽 다른 메모와 겹치면 아래로 비킨다
export const NOTE_X = 0.68;
const NOTE_H = 0.11; // 도우미 메모는 접힌 한 줄(시각 + 앞부분) 높이 — 72% 배율 쪽에서도 겹치지 않는 간격(2026-11-01 실측)

export function placeNote(lineTop: number | null, others: { x: number; y: number }[], fallbackY = 0.06): { x: number; y: number } {
  const want = Math.max(0.02, Math.min(0.9, lineTop ?? fallbackY));
  const free = (y: number) => !others.some((o) => Math.abs(o.x - NOTE_X) < 0.25 && Math.abs(o.y - y) < NOTE_H);
  // 원하는 높이에서 아래로, 바닥(0.9)까지 막히면 맨 위부터 다시 — 쪽이 차면 0.9에 겹겹이 쌓였다(11-16 재생)
  for (let y = want; y <= 0.9 + 1e-9; y += NOTE_H) if (free(y)) return { x: NOTE_X, y: Math.round(y * 1000) / 1000 };
  for (let y = 0.02; y < want; y += NOTE_H) if (free(y)) return { x: NOTE_X, y: Math.round(y * 1000) / 1000 };
  return { x: NOTE_X, y: want }; // 쪽이 꽉 찼다 — 원하는 자리에 겹친다(펼치면 읽힌다)
}

// 강조 단서 — 교수님이 "이건 시험에 나와요", "중요합니다", "과제는…", "the advantage is" 같은 말을 할 때.
// 백엔드 app/agents/lecture.py CUES와 같게 유지. 영어는 낱말 경계로('exam'이 'example'에 걸렸다, 실측)
const CUES =
  /시험|중요|꼭\s*(?:기억|알아|나와)|핵심|주의|헷갈|자주\s*틀|외워|기억하세요|과제|숙제|정의(?:는|가|를|자체)|장점|단점|한계|차이(?:점|는)|\b(?:exams?|midterm|final exam|important|key point|assignment|homework|definition|advantage|limitation|make sure|remember)\b/i; // i18n-ignore — 들리는 말 단서(화면 글 아님)

export const AUTO = {
  cueWaitMs: 20_000, // 단서를 들으면 다음 조각(설명은 단서 뒤에 온다)까지 기다렸다 부른다 — 안 오면 이만큼 뒤에
  penQuietMs: 5_000, // 최근 이만큼 안에 펜을 썼으면 미룬다(필기 방해 금지)
  perPageMs: 120_000, // 같은 쪽은 2분에 한 번
  perHour: 12, // 한 시간 상한
};

export type AutoDecision = "note" | "skip" | "defer";

export function shouldAutoNote(o: {
  text: string;
  page: number;
  now: number;
  lastPenAt: number;
  lastNoteAtByPage: Record<number, number>;
  recentNoteTimes: number[]; // 최근 자동 메모 시각들
}): AutoDecision {
  if (!CUES.test(o.text)) return "skip";
  if (o.now - (o.lastNoteAtByPage[o.page] ?? -Infinity) < AUTO.perPageMs) return "skip";
  if (o.recentNoteTimes.filter((t) => o.now - t < 3_600_000).length >= AUTO.perHour) return "skip";
  if (o.now - o.lastPenAt < AUTO.penQuietMs) return "defer";
  return "note";
}

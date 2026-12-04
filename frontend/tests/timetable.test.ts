// 시간표 시각 계산(일정 탭, 2026-11-30, node --test) — 로비 '이어서 하기'와 과목별 '다음 수업'이 쓴다
import assert from "node:assert/strict";
import { test } from "node:test";
import { currentClass, nextClass } from "../src/components/app/timetable.tsx";
import type { ClassSlot } from "../src/lib/types.ts";

const slot = (id: string, weekday: number, start: string, end: string): ClassSlot => ({ id, collection_id: id, weekday, start, end });
const at = (y: number, mo: number, d: number, h: number, mi: number) => new Date(y, mo - 1, d, h, mi);
// 2026-11-30은 월요일(weekday 0)
const slots = [slot("os", 0, "09:00", "10:15"), slot("dl", 1, "13:00", "14:15"), slot("la", 4, "10:30", "12:00")];

test("수업 중이면 그 칸, 1시간 안에 시작하면 '곧', 아니면 없음", () => {
  assert.deepEqual(currentClass(slots, at(2026, 11, 30, 9, 30)), { slot: slots[0], live: true });
  assert.deepEqual(currentClass(slots, at(2026, 11, 30, 8, 10)), { slot: slots[0], live: false });
  assert.equal(currentClass(slots, at(2026, 11, 30, 7, 59)), null);      // 61분 전
  assert.equal(currentClass(slots, at(2026, 11, 30, 10, 15)), null);     // 끝난 순간
});

test("다음 수업 — 지금 수업이면 그 칸, 이번 주에 지났으면 다음 주로 돈다", () => {
  assert.equal(nextClass(slots, at(2026, 11, 30, 9, 30))?.id, "os");    // 수업 중
  assert.equal(nextClass(slots, at(2026, 11, 30, 11, 0))?.id, "dl");    // 월 오전 수업 뒤 → 화요일
  assert.equal(nextClass(slots, at(2026, 12, 4, 12, 30))?.id, "os");    // 금 마지막 수업 뒤 → 다음 주 월
  assert.equal(nextClass([], at(2026, 11, 30, 9, 0)), null);
});

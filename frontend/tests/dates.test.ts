// 날짜 도우미 — node --test (할 일의 날짜는 현지 "날")
import assert from "node:assert/strict";
import { test } from "node:test";
import { addDays, dDay, diffDays, monthGrid, monthLabel, nextWeekday, relativeLabel, shortDate, weekStart } from "../src/lib/dates.ts";

const TODAY = "2026-10-02"; // 금요일

test("더하기·차이는 월말과 해를 넘어도 맞다", () => {
  assert.equal(addDays("2026-12-31", 1), "2027-01-01");
  assert.equal(addDays("2026-03-01", -1), "2026-02-28");
  assert.equal(diffDays("2026-10-12", TODAY), 10);
});

test("주는 월요일에 시작하고, 월 달력은 6주(42칸)", () => {
  assert.equal(weekStart(TODAY), "2026-09-28");
  const g = monthGrid(2026, 9); // 10월
  assert.equal(g.length, 42);
  assert.equal(g[0], "2026-09-28");
  assert.ok(g.includes("2026-10-31"));
});

test("다음 요일: 오늘이 그 요일이면 일주일 뒤", () => {
  assert.equal(nextWeekday(TODAY, 1), "2026-10-05");
  assert.equal(nextWeekday(TODAY, 5), "2026-10-09");
});

test("상대 표기와 D-day", () => {
  assert.equal(relativeLabel(TODAY, TODAY), "오늘");
  assert.equal(relativeLabel("2026-10-03", TODAY), "내일");
  assert.equal(relativeLabel("2026-10-01", TODAY), "어제");
  assert.equal(relativeLabel("2026-10-05", TODAY), "월요일");
  assert.equal(relativeLabel("2026-10-20", TODAY), "10/20 (화)");
  assert.equal(dDay("2026-10-14", TODAY), "D-12");
  assert.equal(dDay(TODAY, TODAY), "D-day");
  assert.equal(dDay("2026-09-30", TODAY), "D+2");
});

test("영어 표기", () => {
  assert.equal(relativeLabel(TODAY, TODAY, "en"), "Today");
  assert.equal(relativeLabel("2026-10-05", TODAY, "en"), "Monday");
  assert.equal(relativeLabel("2026-10-20", TODAY, "en"), "Oct 20 (Tue)");
  assert.equal(shortDate("2026-10-20", "ko"), "10/20 (화)");
  assert.equal(monthLabel(2026, 9, "en"), "Oct 2026");
  assert.equal(monthLabel(2026, 9), "2026년 10월");
});

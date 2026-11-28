// 수업 도우미의 '어디·언제'
import assert from "node:assert/strict";
import { test } from "node:test";
import { AUTO, NOTE_X, pickLine, placeNote, shouldAutoNote } from "../src/lib/lecture-assist.ts";

const lines = [
  { top: 0.08, text: "Thread-Level Parallelism" },
  { top: 0.3, text: "스레드 수가 코어 수보다 많으면" },
  { top: 0.4, text: "동기화 비용이 커진다" },
  { top: 0.6, text: "Office: R911" },
];

test("녹음 문장과 가장 겹치는 줄을 고르고, 겹침이 약하면 고르지 않는다", () => {
  assert.equal(pickLine(lines, "스레드 수를 코어 수보다 많이 늘리면 느려져요"), 1);
  assert.equal(pickLine(lines, "이건 동기화 비용 때문이죠"), 2);
  assert.equal(pickLine(lines, "오늘 점심 뭐 먹지"), -1);
  assert.equal(pickLine(lines, ""), -1);
});

test("메모는 줄 높이·오른쪽 여백에, 다른 메모와 겹치면 아래로 비킨다", () => {
  assert.deepEqual(placeNote(0.3, []), { x: NOTE_X, y: 0.3 });
  const p = placeNote(0.3, [{ x: NOTE_X, y: 0.32 }]);
  assert.ok(p.y >= 0.39);
  assert.equal(placeNote(null, []).y, 0.06);
  // 아래가 다 찼으면 위로 돌아간다 — 0.9에 겹겹이 쌓이지 않게
  const low = [0.68, 0.79, 0.9].map((y) => ({ x: NOTE_X, y }));
  assert.ok(placeNote(0.7, low).y < 0.6);
});

test("자동 메모는 강조 단서가 있을 때만, 쪽마다 2분에 한 번, 필기 중이면 미룬다", () => {
  const base = { page: 3, now: 1_000_000, lastPenAt: 0, lastNoteAtByPage: {}, recentNoteTimes: [] };
  assert.equal(shouldAutoNote({ ...base, text: "다음 슬라이드로 넘어갈게요" }), "skip");
  assert.equal(shouldAutoNote({ ...base, text: "이건 시험에 꼭 나옵니다" }), "note");
  assert.equal(shouldAutoNote({ ...base, text: "so for example if you look at this" }), "skip");
  assert.equal(shouldAutoNote({ ...base, text: "the task of the assignment will be" }), "note");
  assert.equal(shouldAutoNote({ ...base, text: "과제는 다음 주에 공지합니다" }), "note");
  assert.equal(shouldAutoNote({ ...base, text: "중요합니다", lastPenAt: base.now - 1000 }), "defer");
  assert.equal(shouldAutoNote({ ...base, text: "중요합니다", lastNoteAtByPage: { 3: base.now - 60_000 } }), "skip");
  assert.equal(shouldAutoNote({ ...base, text: "중요합니다", lastNoteAtByPage: { 3: base.now - AUTO.perPageMs - 1 } }), "note");
  const many = Array.from({ length: AUTO.perHour }, (_, i) => base.now - i * 60_000);
  assert.equal(shouldAutoNote({ ...base, text: "핵심이에요", recentNoteTimes: many }), "skip");
});

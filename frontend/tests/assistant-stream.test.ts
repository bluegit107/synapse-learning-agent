// 학습 도우미 진행 이벤트 → 화면 상태(node --test)
import assert from "node:assert/strict";
import { test } from "node:test";
import { applyEvent, initialRun, partialResponse, type LiveRun, type StreamEvent } from "../src/lib/assistant-stream.ts";

const ev = (event: string, data: Record<string, unknown> = {}): StreamEvent => ({ event, data });
const play = (events: StreamEvent[], run: LiveRun = initialRun()) => events.reduce(applyEvent, run);
const src = (id: string) => ({ id, title: id, source_id: "doc", source_filename: "os.pdf", section_path: [] });

test("걸음·도구·작성·검증 진행 줄이 순서대로 쌓이고 앞 단계는 끝남으로 바뀐다", () => {
  const run = play([
    ev("start", { run_id: "r1" }),
    ev("step", { step: 1, phase: "thinking" }),
    ev("step", { step: 1, phase: "decided", tools: ["search_documents", "get_review_status"] }),
    ev("tool_start", { step: 1, tool: "search_documents", arguments: { query: "fork" } }),
    ev("tool_start", { step: 1, tool: "get_review_status", arguments: {} }),
    ev("tool_end", { step: 1, ref: "S1", tool: "search_documents", arguments: {}, ok: true, summary: "자료 1개", latency_ms: 12 }),
  ]);
  assert.equal(run.runId, "r1");
  assert.deepEqual(run.items.map((i) => [i.kind, i.status]), [["tool", "ok"], ["tool", "active"]]);   // '고르는 중' 줄은 사라짐
  assert.equal(run.items[0].detail, "자료 1개");
  const after = play([ev("tool_end", { step: 1, ref: "T1", tool: "get_review_status", ok: false, summary: "x", latency_ms: 1 }),
    ev("compose", { partial: false, stop_reason: "done" }), ev("verify", { claims: 2 })], run);
  assert.deepEqual(after.items.map((i) => [i.kind, i.status]), [["tool", "ok"], ["tool", "fail"], ["compose", "ok"], ["verify", "active"]]);
  assert.equal(after.trace.length, 2);
});

test("도구를 고르지 않고 끝난 걸음의 '고르는 중' 줄은 작성이 시작되면 사라진다", () => {
  const run = play([ev("step", { step: 2, phase: "thinking" }), ev("compose", { partial: false, stop_reason: "done" })]);
  assert.deepEqual(run.items.map((i) => i.kind), ["compose"]);
});

test("claim은 하나씩 쌓이고 근거는 처음 인용된 순서로 한 번만", () => {
  const run = play([
    ev("claim", { index: 0, claim: { text: "A", source_ids: ["s1"], tool_refs: [] }, sources: [src("s1")] }),
    ev("claim", { index: 1, claim: { text: "B", source_ids: ["s2", "s1"], tool_refs: [] }, sources: [src("s2"), src("s1")] }),
  ]);
  assert.deepEqual(run.sources.map((s) => s.id), ["s1", "s2"]);
  const partial = partialResponse(run, "cancelled");
  assert.equal(partial.answer, "A B");
  assert.ok(partial.grounded);
  assert.equal(partial.stop_reason, "cancelled");
});

test("중단 뒤 작성은 부분 답 문구로, done이 최종 상태가 된다", () => {
  const run = play([
    ev("tool_start", { step: 1, tool: "search_documents" }),
    ev("compose", { partial: true, stop_reason: "cancelled" }),
  ]);
  assert.ok(run.partial);
  assert.equal(run.items.at(-1)?.active, "중단 — 지금까지 찾은 근거로 정리하는 중…");
  assert.equal(run.items[0].status, "ok");
  const done = play([ev("done", { answer: "A", grounded: true, stop_reason: "cancelled", claims: [], sources: [], trace: [], steps: 1, proposals: [], rejected_count: 0 })], run);
  assert.equal(done.final?.stop_reason, "cancelled");
  assert.ok(done.items.every((i) => i.status !== "active"));
});

test("근거 없이 끝나면 부분 응답은 grounded가 아니다", () => {
  assert.equal(partialResponse(initialRun(), "cancelled").grounded, false);
});

test("자료 밖 보충은 근거 문장과 따로 쌓이고 웹 출처는 한 번만", () => {
  const web = { ref: "W1", title: "t", url: "https://example.org/a", snippet: "s" };
  const run = play([
    ev("tool_start", { step: 2, tool: "web_search" }),
    ev("tool_end", { step: 2, ref: "W1", tool: "web_search", arguments: {}, ok: true, summary: "웹 결과 1개", latency_ms: 3 }),
    ev("supplement", { index: 0, supplement: { text: "A", kind: "web", refs: ["W1"] }, sources: [web] }),
    ev("supplement", { index: 1, supplement: { text: "B", kind: "web", refs: ["W1"] }, sources: [web] }),
  ]);
  assert.equal(run.items[0].done, "웹 검색");
  assert.deepEqual(run.supplement.map((s) => s.text), ["A", "B"]);
  assert.equal(run.webSources.length, 1);
  const partial = partialResponse(run, "done");
  assert.equal(partial.grounded, false);                     // 보충만 있으면 문서 근거 답이 아니다
  assert.equal(partial.supplement?.length, 2);
});

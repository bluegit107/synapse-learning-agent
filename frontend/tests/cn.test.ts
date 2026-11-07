// cn — 우리 테마 이름을 아는 클래스 합치기(src/lib/cn.ts)
import assert from "node:assert/strict";
import { test } from "node:test";
import { cn } from "../src/lib/cn.ts";

test("글 크기와 글 색은 서로 지우지 않는다", () => {
  assert.equal(cn("text-body text-ink"), "text-body text-ink");
  assert.equal(cn("text-ui text-ink-muted", "text-meta"), "text-ink-muted text-meta");
});

test("같은 속성은 뒤에 온 것이 이긴다", () => {
  assert.equal(cn("bg-surface px-4", "bg-sunken"), "px-4 bg-sunken");
  assert.equal(cn("max-w-reading", "max-w-page"), "max-w-page");
  assert.equal(cn("rounded-md", false && "rounded-lg", "rounded-xl"), "rounded-xl");
});

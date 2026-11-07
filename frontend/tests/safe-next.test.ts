// ?next= 열린 리다이렉트 방어(코드 리뷰 2026-10-12)
import assert from "node:assert/strict";
import { test } from "node:test";
import { safeNext } from "../src/lib/safe-next.ts";

const O = "https://demo.trycloudflare.com";

test("같은 출처 경로만 통과", () => {
  assert.equal(safeNext("/graph?doc=1#x", O), "/graph?doc=1#x");
  assert.equal(safeNext("/", O), "/");
});

test("외부 출처로 바뀌는 입력은 거부", () => {
  assert.equal(safeNext("//evil.com", O), null);
  assert.equal(safeNext(String.raw`/\evil.com`, O), null); // 브라우저 URL 파서가 \를 /로 → 외부 출처
  assert.equal(safeNext("/%5Cevil.com", O), "/%5Cevil.com"); // 인코딩된 \는 같은 출처의 경로로 남는다
  assert.equal(safeNext("https://evil.com", O), null);
  assert.equal(safeNext("javascript:alert(1)", O), null);
  assert.equal(safeNext(null, O), null);
});

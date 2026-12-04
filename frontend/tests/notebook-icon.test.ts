// 노트북 아이콘 자동 고르기(2026-11-30, node --test) — 이름 키워드 규칙(비용 0), 사용자가 고른 값이 먼저
import assert from "node:assert/strict";
import { test } from "node:test";
import { guessNotebookIcon, notebookIcon } from "../src/lib/notebook-icon.ts";

test("과목 이름 키워드로 아이콘을 고르고, 모르면 책", () => {
  assert.equal(guessNotebookIcon("운영체제"), "cpu");
  assert.equal(guessNotebookIcon("딥러닝 스터디"), "brain");
  assert.equal(guessNotebookIcon("알고리즘"), "code");
  assert.equal(guessNotebookIcon("영어 문법"), "languages");   // '문법'의 '법'이 법학으로 가지 않는다
  assert.equal(guessNotebookIcon("민법총칙"), "scale");
  assert.equal(guessNotebookIcon("Linear Algebra"), "sigma");
  assert.equal(guessNotebookIcon("동아리 회의록"), "book");
});

test("고른 아이콘이 있으면 그것, 모르는 이름이면 자동", () => {
  assert.equal(notebookIcon({ name: "운영체제", icon: "leaf" }), "leaf");
  assert.equal(notebookIcon({ name: "운영체제", icon: "nope" }), "cpu");
  assert.equal(notebookIcon({ name: "운영체제", icon: null }), "cpu");
});

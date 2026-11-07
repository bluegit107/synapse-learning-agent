// 화면 언어 점검: node scripts/i18n-check.mjs [경로 접두사...]
//  1) t("…")로 감쌌는데 영어 사전(src/i18n/en/*.ts)에 없는 키
//  2) 아무도 쓰지 않는 사전 항목
//  3) 감싸지 않은 한국어가 남은 줄(주석 제외). 일부러 남기는 줄은 끝에 `// i18n-ignore`
// 사전 파일은 한 줄에 한 항목 `"키": "값",` 형식이어야 한다(이 스크립트가 줄 단위로 읽는다).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("..", import.meta.url).pathname;
const SRC = join(ROOT, "src");
const only = process.argv.slice(2);
const HANGUL = /[가-힣]/;
const T_CALL = /\b(?:tk?|tr)\(\s*"((?:[^"\\]|\\.)*)"/g; // t("…")·tk("…")·tr("…")(t가 가려진 곳의 별칭)

function walk(dir) {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? walk(p) : /\.(tsx?|mts)$/.test(f) ? [p] : [];
  });
}

const dict = new Map();
for (const f of walk(join(SRC, "i18n", "en"))) {
  for (const line of readFileSync(f, "utf8").split("\n")) {
    const m = line.match(/^\s*("(?:[^"\\]|\\.)*")\s*:\s*("(?:[^"\\]|\\.)*"),?\s*(\/\/.*)?$/);
    if (m) dict.set(JSON.parse(m[1]), JSON.parse(m[2]));
  }
}

const used = new Set();
const missing = [];
const raw = [];
for (const file of walk(SRC)) {
  const rel = relative(ROOT, file);
  if (rel.startsWith("src/i18n/")) continue;
  const scoped = !only.length || only.some((o) => rel.startsWith(o));
  let inBlock = false;
  readFileSync(file, "utf8").split("\n").forEach((line, i) => {
    for (const m of line.matchAll(T_CALL)) {
      const key = JSON.parse(`"${m[1]}"`);
      used.add(key);
      if (scoped && !dict.has(key)) missing.push(`${rel}:${i + 1}  ${key}`);
    }
    if (!scoped || line.includes("i18n-ignore")) return;
    // 주석을 걷어 낸다(블록 주석·JSX 주석·줄 주석)
    let code = line;
    if (inBlock) {
      const end = code.indexOf("*/");
      if (end === -1) return;
      code = code.slice(end + 2);
      inBlock = false;
    }
    code = code.replace(/\{?\/\*.*?\*\/\}?/g, "");
    const open = code.indexOf("/*");
    if (open !== -1) {
      inBlock = true;
      code = code.slice(0, open);
    }
    code = code.replace(/(^|[^:"'`])\/\/.*$/, "$1");
    code = code.replace(T_CALL, "");
    if (HANGUL.test(code)) raw.push(`${rel}:${i + 1}  ${code.trim().slice(0, 110)}`);
  });
}

const unused = [...dict.keys()].filter((k) => !used.has(k));
const show = (title, list) => list.length && console.log(`\n## ${title} (${list.length})\n${list.join("\n")}`);
show("영어 사전에 없는 키", missing);
show("감싸지 않은 한국어", raw);
if (!only.length) show("쓰이지 않는 사전 항목", unused);
console.log(`\n키 ${used.size}개 · 사전 ${dict.size}개 · 빠진 번역 ${missing.length} · 남은 한국어 ${raw.length}`);
process.exitCode = missing.length || raw.length ? 1 : 0;

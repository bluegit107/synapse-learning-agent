// 원색 금지 검사 — 새 화면은 styles/theme.css의 의미 토큰 유틸리티만 쓴다.
//  1) 임의 색 값 유틸리티: bg-[#fff] · text-[rgb(…)] · border-[oklch(…)] …
//  2) Tailwind 기본 팔레트 이름: text-red-500 · bg-white … — 팔레트를 지워서(--color-*: initial) 아무 효과 없이 조용히 무시된다
// 일부러 남기는 줄은 끝에 `// token-ignore`.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("../src", import.meta.url).pathname;
const UTIL = "(?:bg|text|border(?:-[xytrbl])?|ring|outline|fill|stroke|from|via|to|divide|decoration|shadow|accent|caret|placeholder)";
const ARBITRARY = new RegExp(`\\b${UTIL}-\\[(?:#|rgb|hsl|oklch|oklab|lab|lch|color:)`);
const PALETTE = new RegExp(
  `\\b${UTIL}-(?:(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\\d{2,3}|white|black)\\b`,
);

function walk(dir) {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) return walk(p);
    return /\.(tsx?|mts)$/.test(f) ? [p] : [];
  });
}

const problems = [];
for (const file of walk(ROOT)) {
  readFileSync(file, "utf8").split("\n").forEach((line, i) => {
    if (line.includes("token-ignore")) return;
    if (ARBITRARY.test(line) || PALETTE.test(line)) problems.push(`${relative(ROOT, file)}:${i + 1}  ${line.trim()}`);
  });
}
if (problems.length) {
  console.error(`원색 유틸리티 ${problems.length}곳 — styles/theme.css의 의미 토큰으로 바꾸세요:\n` + problems.join("\n"));
  process.exit(1);
}
console.log("원색 유틸리티 0");

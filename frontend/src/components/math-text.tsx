"use client";

// 글 속 수식(2026-11-30, 스튜디오 비교 품질) — $…$(한 줄)·$$…$$(블록)만 KaTeX로 그리고 나머지는 글자 그대로.
// 모델이 쓴 수식이 깨져도 원문 글자를 보여 준다(throwOnError: false). 금액 같은 '$5'는 짝이 맞지 않아 수식으로 읽지 않는다.
import katex from "katex";
import { Fragment, useMemo } from "react";

const MATH = /\$\$([^$]+?)\$\$|\$([^$\n]+?)\$/g;

function render(tex: string, display: boolean): string {
  return katex.renderToString(tex, { throwOnError: false, displayMode: display, output: "html", strict: "ignore" });
}

export function MathText({ text, className }: { text: string; className?: string }) {
  const parts = useMemo(() => {
    const out: { t: "text" | "math"; v: string; display?: boolean }[] = [];
    let last = 0;
    for (const m of text.matchAll(MATH)) {
      if (m.index! > last) out.push({ t: "text", v: text.slice(last, m.index) });
      out.push({ t: "math", v: render((m[1] ?? m[2]).trim(), m[1] !== undefined), display: m[1] !== undefined });
      last = m.index! + m[0].length;
    }
    if (last < text.length) out.push({ t: "text", v: text.slice(last) });
    return out;
  }, [text]);
  if (!parts.some((p) => p.t === "math")) return <span className={className}>{text}</span>;
  return (
    <span className={className}>
      {parts.map((p, i) => p.t === "text"
        ? <Fragment key={i}>{p.v}</Fragment>
        : <span key={i} className={p.display ? "my-1 block overflow-x-auto" : undefined} dangerouslySetInnerHTML={{ __html: p.v }} />)}
    </span>
  );
}

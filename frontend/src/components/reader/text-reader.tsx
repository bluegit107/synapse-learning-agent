"use client";

// PDF가 아닌 원문(docx·txt·md) 보기 — 파싱한 마크다운을 제목·문단·목록 정도로만 그린다(서식 재현이 목적이 아니다).
// 인용·개념에서 오면 원문 조각(anchor)이 든 문단으로 가서 잠깐 밝힌다.
import { useEffect, useMemo, useRef, useState } from "react";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { ReaderTarget } from "./pdf-reader";

type Block = { kind: "h1" | "h2" | "h3" | "p" | "li"; text: string };

function toBlocks(text: string): Block[] {
  const out: Block[] = [];
  for (const raw of text.split(/\n{2,}/)) {
    for (const line of raw.split("\n")) {
      const s = line.trim();
      if (!s) continue;
      const h = /^(#{1,6})\s+(.*)$/.exec(s);
      if (h) out.push({ kind: h[1].length === 1 ? "h1" : h[1].length === 2 ? "h2" : "h3", text: h[2] });
      else if (/^[-*+]\s+/.test(s)) out.push({ kind: "li", text: s.replace(/^[-*+]\s+/, "") });
      else if (out.length && out[out.length - 1].kind === "p" && !raw.startsWith(line)) out[out.length - 1].text += ` ${s}`;
      else out.push({ kind: "p", text: s });
    }
  }
  return out;
}

const norm = (s: string) => s.replace(/\s+/g, " ").trim().toLowerCase();

export function TextReader({ sourceId, target }: { sourceId: string; target: ReaderTarget | null }) {
  const t = useT();
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hl, setHl] = useState<number | null>(null);
  const refs = useRef<(HTMLElement | null)[]>([]);

  useEffect(() => {
    let cancelled = false;
    api.documentText(sourceId).then(
      (d) => !cancelled && setText(d.text),
      () => !cancelled && setError(t("원문을 열지 못했습니다.")),
    );
    return () => {
      cancelled = true;
    };
  }, [sourceId, t]);

  const blocks = useMemo(() => (text ? toBlocks(text) : []), [text]);

  useEffect(() => {
    if (!target?.anchor || !blocks.length) return;
    const want = norm(target.anchor).slice(0, 30);
    const i = blocks.findIndex((b) => norm(b.text).includes(want));
    if (i < 0) return;
    refs.current[i]?.scrollIntoView({ block: "center", behavior: "smooth" });
    const show = setTimeout(() => setHl(i), 0);
    const hide = setTimeout(() => setHl(null), 2600);
    return () => {
      clearTimeout(show);
      clearTimeout(hide);
    };
  }, [target, blocks]);

  if (error) return <p className="error-text nb-pad">{error}</p>;
  if (text === null) return <p className="hint nb-pad">{t("원문을 여는 중...")}</p>;
  return (
    <div className="rd-scroll">
      <article className="rd-text">
        {blocks.map((b, i) => {
          const Tag = b.kind === "li" ? "p" : b.kind;
          return (
            <Tag
              key={i}
              ref={(el: HTMLElement | null) => {
                refs.current[i] = el;
              }}
              className={`${b.kind === "li" ? "rd-li" : ""}${hl === i ? " rd-hl" : ""}`}
            >
              {b.text}
            </Tag>
          );
        })}
      </article>
    </div>
  );
}

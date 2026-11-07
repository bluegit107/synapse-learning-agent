"use client";

// 노트북 학습 지도 머리글 — 순서·관계망이 같이 쓴다(도구줄 높이가 보기마다 흔들리지 않게).
// 자료 하나: 제목 + 한 문장 요약(문서 프로필) + '배경 지식 n' 칩(올리면 목록). 관계망 '모든 자료': 노트북 이름 + 자료 수.
// 요약이 ⓘ 안에 있으면 보기 어렵다(2026-11-01 사용자 피드백) — 요약은 늘 보이고, 배경 지식만 칩으로 접는다.
import { useEffect, useState } from "react";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { DocumentMapOut } from "@/lib/types";

export function LearnHead({ sourceId, notebookName, docCount }: { sourceId: string | null; notebookName: string; docCount: number }) {
  const t = useT();
  const [map, setMap] = useState<DocumentMapOut | null>(null);
  useEffect(() => {
    setMap(null);
    if (!sourceId) return;
    let live = true;
    api.documentMap(sourceId).then((m) => live && setMap(m), () => undefined);
    return () => {
      live = false;
    };
  }, [sourceId]);

  if (!sourceId) {
    return (
      <header data-ui className="flex-none px-[18px] pt-4">
        <h2 className="truncate font-serif text-title text-ink">{notebookName}</h2>
        <p className="mt-0.5 text-meta text-ink-muted">{t("모든 자료 · {n}개", { n: docCount })}</p>
      </header>
    );
  }
  const bg = map?.background ?? [];
  return (
    <header data-ui className="flex-none px-[18px] pt-4">
      <div className="flex items-start gap-3">
        <h2 className="min-w-0 flex-1 truncate font-serif text-title text-ink" title={map?.filename}>{map ? map.filename.replace(/\.[^.]+$/, "") : " "}</h2>
        {bg.length > 0 && (
          <span className="group relative mt-1.5 flex-none">
            <button type="button" className="flex h-6 items-center gap-1 rounded-full border border-line px-2 text-micro text-ink-muted hover:bg-sunken hover:text-ink focus-visible:bg-sunken">
              {t("배경 지식 {n}", { n: bg.length })}
            </button>
            <div className="invisible absolute top-7 right-0 z-30 w-72 rounded-md border border-line bg-surface p-1.5 opacity-0 shadow-[0_8px_24px_rgb(0_0_0/0.1)] transition-opacity group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100">
              <ul>
                {bg.map((b) => <li key={b} className="rounded-sm px-2 py-1 text-meta text-ink">{b}</li>)}
              </ul>
            </div>
          </span>
        )}
      </div>
      {map?.summary && <p className="mt-0.5 line-clamp-2 max-w-3xl text-meta text-ink-muted">{map.summary}</p>}
    </header>
  );
}

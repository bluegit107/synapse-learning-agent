"use client";

// 설정 › 사용량(0.6) — 5시간·주 한도 막대 + 최근 30일 비용(용도별·자료별). 측정값만(llm_calls 기록 시점 단가).
// 질문마다의 도구 호출·근거·비용은 '실행 기록'(/runs)에서.
import { useEffect, useState } from "react";
import { UsageBar, useUsageLimits } from "@/components/app/usage-bar";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import type { UsageOut } from "@/lib/types";

const PURPOSE: Record<string, string> = {
  concept_map: tk("개념 지도"), concept_reduce: tk("개념 지도"), skeleton_relations: tk("관계"), doc_profile: tk("문서 프로필"),
  vision_page: tk("쪽 이미지 읽기"), generate_card: tk("카드"), embed: tk("임베딩"), decompose: tk("분해"), relate: tk("관계"),
  assistant_step: tk("질문"), assistant_compose: tk("질문"), assistant_web_compose: tk("질문"), web_search: tk("웹 검색"),
  quiz: tk("퀴즈"), lecture_note: tk("수업 메모"), course_info: tk("수업 정보"), stt: tk("녹음 전사"),
};

export function UsageSection() {
  const t = useT();
  const limits = useUsageLimits(0);
  const [u, setU] = useState<UsageOut | null>(null);
  useEffect(() => {
    api.usage(30).then(setU, () => setU(null));
  }, []);
  const groups = new Map<string, number>();
  for (const b of u?.by_purpose ?? []) {
    const k = PURPOSE[b.key] ?? b.key;
    groups.set(k, (groups.get(k) ?? 0) + b.cost_usd);
  }
  const rows = [...groups.entries()].filter(([, c]) => c >= 0.0005).sort((a, b) => b[1] - a[1]);
  return (
    <div data-ui className="space-y-4 px-5 py-4">
      <UsageBar limits={limits} />
      {u && (
        <div className="space-y-3">
          <div className="flex items-baseline gap-2">
            <span className="text-micro text-ink-faint">{t("최근 {d}일", { d: u.days })}</span>
            <span className="font-serif text-heading tabular-nums">${u.cost_usd.toFixed(3)}</span>
            <span className="text-micro text-ink-faint tabular-nums">{t("호출 {n}", { n: u.calls })}</span>
          </div>
          {rows.length > 0 && (
            <ul className="grid grid-cols-2 gap-x-6 gap-y-1 text-meta">
              {rows.map(([k, c]) => (
                <li key={k} className="flex justify-between gap-2"><span className="text-ink-muted">{t(k)}</span><span className="tabular-nums">${c.toFixed(3)}</span></li>
              ))}
            </ul>
          )}
          {u.by_source.length > 0 && (
            <ul className="space-y-1 border-t border-line pt-3 text-meta">
              {u.by_source.slice(0, 5).map((s) => (
                <li key={s.source_id} className="flex justify-between gap-3">
                  <span className="min-w-0 truncate text-ink-muted">{s.filename ?? "–"}</span>
                  <span className="flex-none tabular-nums">${s.cost_usd.toFixed(3)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

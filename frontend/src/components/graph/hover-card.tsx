"use client";

// 그래프 노드 호버 카드 — 개념 이름 · 상태 · 한 줄 설명(원자문서 첫 문장, LLM 생성 아님) · 실제 정답률.
// 상세는 처음 올렸을 때 한 번 받아 모듈 안에 기억한다(같은 노드에 다시 올려도 요청하지 않는다).
// 그림(개념 그림)은 문서 처리 2단계에서 그림을 뽑기 시작하면 여기에 붙인다 — 지금은 칸을 두지 않는다.
import { useEffect, useState } from "react";
import { StateBadge } from "@/components/graph/node-inspector";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { GraphNodeDetailOut, NodeState } from "@/lib/types";

const cache = new Map<string, GraphNodeDetailOut | "error">();

export function GraphHoverCard({ id, name, state }: { id: string; name: string; state: NodeState }) {
  const t = useT();
  const [detail, setDetail] = useState(() => cache.get(id) ?? null);
  useEffect(() => {
    const hit = cache.get(id);
    if (hit) return setDetail(hit);
    setDetail(null);
    let live = true;
    // 지나가며 스치는 노드마다 요청하지 않게 잠깐 머문 뒤에 받는다
    const timer = setTimeout(() => {
      api.graphNode(id).then(
        (d) => {
          cache.set(id, d);
          if (live) setDetail(d);
        },
        () => {
          cache.set(id, "error");
          if (live) setDetail("error");
        },
      );
    }, 180);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [id]);

  const d = detail && detail !== "error" ? detail : null;
  const first = d?.explanation?.split(/(?<=[.!?。])\s/)[0];
  return (
    <>
      <div className="graph-hover-head">
        <strong>{name}</strong>
        <StateBadge state={state} />
      </div>
      {d ? (
        <>
          {first && <p className="graph-hover-def">{first.replace(/\*\*/g, "")}</p>}
          <p className="graph-hover-meta">
            {d.reviews_total > 0
              ? t("정답률 {p}% · {n}회", { p: Math.round((d.reviews_correct / d.reviews_total) * 100), n: d.reviews_total })
              : t("아직 푼 기록 없음")}
            {" · "}
            {t("카드 {n}장", { n: d.card_count })}
          </p>
        </>
      ) : detail === null ? (
        <p className="graph-hover-meta">{t("불러오는 중...")}</p>
      ) : null}
    </>
  );
}

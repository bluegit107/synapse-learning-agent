"use client";

import { useCallback, useEffect, useState } from "react";
import { RequireAuth } from "@/components/require-auth";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import type { MergeSuggestionOut, RelationReviewOut } from "@/lib/types";

const VERDICT_LABEL: Record<string, string> = {
  same: tk("LLM 판단: 같은 개체"),
  different: tk("LLM 판단: 다른 개체"),
};

//: 신뢰도 높은 구간(유사도 임계치 이상)은 체크박스 일괄 승인, 낮은 구간만 개별 확인.
const HIGH_CONFIDENCE = 0.92;

function SuggestionQueue() {
  const t = useT();
  const [items, setItems] = useState<MergeSuggestionOut[] | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const rows = await api.listMerges();
      rows.sort((a, b) => b.similarity - a.similarity);
      setItems(rows);
      setSelected(new Set());
    } catch {
      setError(tk("승인 큐를 불러오지 못했습니다."));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function approve(id: string) {
    await api.approveMerge(id);
    void load();
  }

  async function reject(id: string) {
    await api.rejectMerge(id);
    void load();
  }

  async function bulkApprove() {
    if (selected.size === 0) return;
    await api.bulkApproveMerges(Array.from(selected));
    void load();
  }

  if (error) return <p className="error-text">{t(error)}</p>;
  if (items === null) return <p className="hint">{t("불러오는 중...")}</p>;
  if (items.length === 0) return <p className="empty-state">{t("대기 중인 병합 제안이 없습니다.")}</p>;

  return (
    <div>
      <div className="btn-row" style={{ marginBottom: 12 }}>
        <button className="btn" type="button" disabled={selected.size === 0} onClick={bulkApprove}>
          {t("선택 {n}건 일괄 승인", { n: selected.size })}
        </button>
        <button
          className="btn-secondary"
          type="button"
          onClick={() =>
            setSelected(new Set(items.filter((i) => i.similarity >= HIGH_CONFIDENCE).map((i) => i.id)))
          }
        >
          {t("고신뢰(≥{n}) 전체 선택", { n: HIGH_CONFIDENCE })}
        </button>
      </div>
      {items.map((it) => (
        <div key={it.id} className="card suggestion">
          <label style={{ display: "flex", gap: 10, alignItems: "flex-start", cursor: "pointer" }}>
            <input type="checkbox" checked={selected.has(it.id)} onChange={() => toggle(it.id)} />
            <div style={{ flex: 1 }}>
              <p className="card-title">
                {it.entity_a.name ?? "?"} ↔ {it.entity_b.name ?? "?"}
              </p>
              <p className="hint">
                {t("유사도 {n}", { n: it.similarity.toFixed(3) })}
                {it.llm_verdict && ` · ${VERDICT_LABEL[it.llm_verdict] ? t(VERDICT_LABEL[it.llm_verdict]) : it.llm_verdict}`}
              </p>
            </div>
          </label>
          <div className="btn-row" style={{ marginTop: 10 }}>
            <button className="btn" type="button" onClick={() => approve(it.id)}>
              {t("승인(병합)")}
            </button>
            <button className="btn-secondary" type="button" onClick={() => reject(it.id)}>
              {t("거부")}
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

// PART_OF 방향 검증 큐 — 목차가 명시적으로 반대면 이미 자동으로 뒤집혔고, 여기엔 본문 분포로만 어긋난 것이 온다
function RelationReviewQueue() {
  const [items, setItems] = useState<RelationReviewOut[] | null>(null);
  const t = useT();
  const load = useCallback(async () => {
    try {
      setItems(await api.listRelationReviews());
    } catch {
      setItems([]);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  if (!items || items.length === 0) return null;
  return (
    <div>
      <h2>{t("포함관계 방향 확인 ({n})", { n: items.length })}</h2>
      <p className="hint">{t("문서의 목차 구조와 추출된 방향이 어긋나 보이는 관계입니다. 맞으면 유지, 반대면 뒤집기를 누르세요.")}</p>
      {items.map((r) => (
        <div key={r.id} className="card">
          <p>
            <strong>{r.subject}</strong> ⊂ <strong>{r.object}</strong>
            <span className="hint"> {t("(“{subject}”는 “{object}”의 일부)", { subject: r.subject, object: r.object })}</span>
          </p>
          <div className="btn-row">
            <button className="btn btn-secondary" onClick={async () => { await api.resolveRelation(r.id, "keep"); void load(); }}>
              {t("유지")}
            </button>
            <button className="btn" onClick={async () => { await api.resolveRelation(r.id, "flip"); void load(); }}>
              {t("뒤집기")}
            </button>
            <button className="btn btn-ghost" onClick={async () => { await api.resolveRelation(r.id, "delete"); void load(); }}>
              {t("삭제")}
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

export default function SuggestionsPage() {
  const t = useT();
  return (
    <RequireAuth>
      <h1>{t("승인 큐")}</h1>
      <p className="hint">
        {t("엔티티 병합은 사람이 확정합니다(자동 확정 없음). 표기만 다른 이름(대소문자·단복수·하이픈)은 처리 단계에서 이미 하나로 합쳐져 여기에 오지 않습니다.")}
      </p>
      <SuggestionQueue />
      <RelationReviewQueue />
    </RequireAuth>
  );
}

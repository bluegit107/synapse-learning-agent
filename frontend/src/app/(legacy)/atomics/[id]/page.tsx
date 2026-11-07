"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { RequireAuth } from "@/components/require-auth";
import { useI18n, useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { readerHref } from "@/lib/reader-link";
import type { AtomicDetailOut } from "@/lib/types";

function AtomicDetail({ atomicId }: { atomicId: string }) {
  const [atomic, setAtomic] = useState<AtomicDetailOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { locale, t } = useI18n();

  useEffect(() => {
    api
      .getAtomic(atomicId)
      .then(setAtomic)
      .catch((err) => setError(err instanceof ApiError ? err.message : t("불러오지 못했습니다.")));
  }, [atomicId, t]);

  if (error) return <p className="error-text">{error}</p>;
  if (atomic === null) return <p className="hint">{t("불러오는 중...")}</p>;

  return (
    <div>
      {atomic.source_id && (
        <p className="hint">
          {/* 원문 위치 — 인용을 누른 사용자가 이 단위문서가 원본 어디에서 왔는지 알 수 있게(핵심 루프) */}
          <Link href={`/documents/${atomic.source_id}`}>{atomic.source_filename}</Link>
          {atomic.section_path.length > 0 && ` › ${atomic.section_path.join(" › ")}`}
          {atomic.page && (
            <Link className="src-page" href={readerHref(atomic.source_id, atomic.page, atomic.id)}>
              {t("원문 {n}쪽에서 보기", { n: atomic.page })}
            </Link>
          )}
        </p>
      )}
      <h1>{atomic.title}</h1>
      <div>
        {atomic.tags.map((tag) => (
          <span key={tag} className="tag">
            {tag}
          </span>
        ))}
      </div>
      <p style={{ whiteSpace: "pre-wrap", lineHeight: 1.7 }}>{atomic.body_md}</p>

      <h2>{t("관련 개념")}</h2>
      {atomic.entities.length === 0 ? (
        <p className="hint">{t("추출된 개념이 없습니다.")}</p>
      ) : (
        <div>
          {atomic.entities.map((e) => (
            // 개념 → 그래프의 그 노드로(인용 → 원문 → 그래프로 이어지는 핵심 루프)
            <Link key={e.id} href={`/library?node=${e.id}`} className="tag" style={{ textDecoration: "none" }}>
              {e.name}
            </Link>
          ))}
        </div>
      )}

      <h2>{t("생성된 카드")}</h2>
      {atomic.cards.length === 0 ? (
        <p className="hint">{t("아직 카드가 생성되지 않았습니다.")}</p>
      ) : (
        atomic.cards.map((c) => (
          <div key={c.id} className="card">
            <p className="card-title">{c.question}</p>
            <p className="hint">
              {c.card_type} · {c.state} ·{" "}
              {t("다음 복습 {date}", { date: new Date(c.due).toLocaleString(locale === "en" ? "en-US" : "ko-KR") })}
            </p>
          </div>
        ))
      )}
    </div>
  );
}

export default function AtomicDetailPage() {
  const params = useParams<{ id: string }>();
  const t = useT();
  return (
    <RequireAuth>
      <p>
        <Link href="/library">{t("← 문서 목록")}</Link>
      </p>
      <AtomicDetail atomicId={params.id} />
    </RequireAuth>
  );
}

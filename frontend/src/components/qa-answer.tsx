"use client";

import Link from "next/link";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { readerHref } from "@/lib/reader-link";
import type { AssistantResponse, QAClaimOut, QAResponse, QASourceOut } from "@/lib/types";

// 질문 답변. 답은 검증을 통과한 문장만 — 문장마다 근거 번호를 달고, 번호는 아래 근거 목록과 이어진다.
// onPickEntity가 있으면(노트북의 질문칸) "그래프에서 보기"가 페이지 이동 대신 옆 그래프의 노드를 고른다.
export function QAAnswer({
  result, onPickEntity, onOpenSource,
}: {
  result: QAResponse | AssistantResponse;
  onPickEntity?: (id: string) => void;
  onOpenSource?: (sourceId: string, page: number, anchor?: string | null, pageEnd?: number | null) => void; // 노트북 안: 가운데 칸 원문으로
}) {
  const t = useT();
  const sources = result.sources ?? [];
  const number = new Map(sources.map((s, i) => [s.id, i + 1]));
  // 에이전트 답은 문장마다 학습 기록 근거(T번호)도 달 수 있다 — 아래 "에이전트가 한 일"로 이어진다
  const claims: (QAClaimOut & { tool_refs?: string[]; confidence?: "high" | "medium" | null })[] | null = result.claims?.length
    ? result.claims
    : null;
  return (
    <div className="card qa-answer">
      {claims ? (
        <p className="qa-text">
          {claims.map((c, i) => (
            <span key={i}>
              {c.text}
              {/* 확신도 점·근거 번호를 한 덩어리로 문장 끝에 붙이고 뒤에 틈을 둔다 — 번호가 다음 문장 머리처럼 읽혔다(디자인 검토 2026-10-14) */}
              <span className="qa-marks">
              {c.confidence && (
                // 확신도: 인용 검증 유사도를 두 단계 점으로만 — 수치는 실행 기록에서
                <span
                  className={`qa-conf ${c.confidence}`}
                  role="img"
                  aria-label={c.confidence === "high" ? t("근거 일치 높음") : t("근거 일치 보통")}
                  title={c.confidence === "high" ? t("근거 일치 높음 — 문장이 근거 문서와 거의 같은 내용입니다") : t("근거 일치 보통 — 근거 문서로 뒷받침되지만 표현이 많이 다릅니다. 원문을 확인해 보세요")}
                />
              )}
              {c.source_ids.map((id) =>
                number.has(id) ? (
                  <a key={id} href={`#src-${number.get(id)}`} className="qa-ref" aria-label={t("근거 {n}", { n: number.get(id) ?? "" })}>
                    {number.get(id)}
                  </a>
                ) : null,
              )}
              {(c.tool_refs ?? []).map((r) => (
                <a key={r} href={`#trace-${r}`} className="qa-ref tool" title={t("학습 기록 근거")}>
                  {r}
                </a>
              ))}
              </span>{" "}
            </span>
          ))}
        </p>
      ) : (
        <p className="qa-text" style={{ whiteSpace: "pre-wrap" }}>{result.answer}</p>
      )}
      {sources.length > 0 && (
        <div className="qa-sources">
          <h2>{t("근거")}</h2>
          <ol>
            {sources.map((s, i) => (
              <SourceItem key={s.id} n={i + 1} source={s} onPickEntity={onPickEntity} onOpenSource={onOpenSource} />
            ))}
          </ol>
        </div>
      )}
      {result.rejected_count > 0 && (
        <p className="hint" title={t("인용한 문서가 그 문장을 뒷받침하지 못하면 보여주지 않습니다")}>
          {t("근거가 부족한 {n}개 문장을 제외했습니다 ⓘ", { n: result.rejected_count })}
        </p>
      )}
    </div>
  );
}

function SourceItem({
  n, source, onPickEntity, onOpenSource,
}: {
  n: number;
  source: QASourceOut;
  onPickEntity?: (id: string) => void;
  onOpenSource?: (sourceId: string, page: number, anchor?: string | null, pageEnd?: number | null) => void;
}) {
  const t = useT();
  const where = [source.source_filename.replace(/\.[^.]+$/, ""), ...source.section_path].join(" › ");
  return (
    <li id={`src-${n}`}>
      <span className="qa-ref static">{n}</span>
      <div>
        <Link href={`/atomics/${source.id}`}>{source.title}</Link>
        <div className="hint">
          {where}
          {source.page &&
            (onOpenSource ? (
              <button type="button" className="src-page" onClick={() => onOpenSource(source.source_id, source.page!, source.anchor_text, source.page_end)} title={t("원문 {n}쪽 보기", { n: source.page })}>
                <Icon name="file" size={12} /> p.{source.page}
              </button>
            ) : (
              <Link className="src-page" href={readerHref(source.source_id, source.page, source.id)} title={t("원문 {n}쪽 보기", { n: source.page })}>
                <Icon name="file" size={12} /> p.{source.page}
              </Link>
            ))}
        </div>
      </div>
      {source.entity_id &&
        (onPickEntity ? (
          <button type="button" className="btn-ghost qa-graph" onClick={() => onPickEntity(source.entity_id!)}>
            {t("그래프에서 보기")}
          </button>
        ) : (
          <Link className="btn-ghost qa-graph" href={`/library?node=${source.entity_id}`}>
            {t("그래프에서 보기")}
          </Link>
        ))}
    </li>
  );
}

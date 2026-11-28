"use client";

// 노드 상세 패널. 캔버스 위에 겹친다(overlay) — 그래프 레이아웃이 흔들리면 안 된다.
// 위→아래 = 중요도 순: 제목·상태 → 주 액션 → 쉬운 설명 → 핵심 설명 → 학습 상태 → 원문 쪽 → 선행 → 후행 → 상하위 → 관련.
// 원자문서(원문 조각)는 보이지 않는다 — 근거는 원문 쪽 링크로만(DECISIONS 0054).

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { tk, useI18n, useT } from "@/i18n";
import { ApiError, api, isConsentRequired } from "@/lib/api";
import { atomHref, readerHref } from "@/lib/reader-link";
import type { ConceptExplainOut, GraphNeighborOut, GraphNodeDetailOut, NodeState } from "@/lib/types";

export const STATE_LABEL: Record<NodeState, string> = {
  weak: tk("취약"),
  due: tk("복습 필요"),
  learning: tk("학습 중"),
  mastered: tk("익숙함"),   // 진척 막대·주제별 학습의 '익숙함'과 같은 이름(한 의미 한 이름)
  unlearned: tk("미학습"),
  isolated: tk("고립"),
};

export function StateBadge({ state }: { state: NodeState }) {
  const t = useT();
  return <span className={`state-badge state-${state}`}>{t(STATE_LABEL[state])}</span>;
}

function NeighborList({
  title, items, arrow, onPick,
}: {
  title: string;
  items: GraphNeighborOut[];
  arrow: string;
  onPick: (id: string) => void;
}) {
  const t = useT();
  if (items.length === 0) return null;
  return (
    <section className="insp-section">
      <h4>{title}</h4>
      <ul className="insp-list">
        {items.map((n, i) => (
          <li key={`${n.id}-${i}`}>
            <button type="button" className="insp-link" onClick={() => onPick(n.id)}>
              <span className="insp-arrow">{n.cross_cluster ? "⇢" : arrow}</span> {n.name}
              {n.cross_cluster && <span className="hint"> {t("(다른 노드군)")}</span>}
            </button>
            <StateBadge state={n.state} />
            {n.weaker_than_self && (
              <p className="insp-warn">⚠ {t("선행 개념이 더 약합니다. 먼저 복습하세요.")}</p>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

interface Props {
  open: boolean;
  detail: GraphNodeDetailOut | null;
  loading: boolean;
  onToggle: () => void;
  onPick: (id: string) => void;
  onReview: (community: number, label: string) => void;
}

export function NodeInspector({ open, detail, loading, onToggle, onPick, onReview }: Props) {
  const t = useT();
  return (
    <aside className={open ? "graph-inspector open" : "graph-inspector"} aria-label={t("노드 상세")}>
      <button type="button" className="insp-toggle" onClick={onToggle} title={t("상세 패널 (I)")} aria-expanded={open}>
        {/* 패널이 미끄러지는 동안 화살표가 반 바퀴 돈다(모션) */}
        <span className="insp-toggle-icon" aria-hidden>◀</span>
      </button>
      {/* 본문을 항상 그려 두고 패널을 이동만 시킨다 — 닫을 때도 내용이 사라지지 않고 함께 미끄러져 나간다 */}
      <div className="insp-body" inert={!open} aria-hidden={!open}>
          <NodeDetail detail={detail} loading={loading} onPick={onPick} onReview={onReview} />
      </div>
    </aside>
  );
}

// 노드 상세 본문 — 그래프 오버레이 패널(NodeInspector)과 노트북 스튜디오 패널이 같이 쓴다
export function NodeDetail({
  detail, loading, onPick, onReview, onQuiz, onMakeTask, onOpenSource,
}: {
  detail: GraphNodeDetailOut | null;
  loading: boolean;
  onPick: (id: string) => void;
  onReview: (community: number, label: string) => void;
  onQuiz?: (entityId: string, name: string) => void; // 이 개념만 퀴즈(어디서든 바로)
  onMakeTask?: (entityId: string, name: string) => void; // 노트북 → 할 일(개념 연결)
  onOpenSource?: (sourceId: string, page: number, anchor?: string | null) => void; // 노트북: 가운데 칸 원문
}) {
  const t = useT();
  // 원문 쪽으로 — 노트북 안이면 가운데 칸, 아니면 노트북 주소로
  const sourceLink = (a: GraphNodeDetailOut["atomics"][number], label: ReactNode, cls: string) =>
    !a.page ? null : onOpenSource ? (
      <button type="button" className={cls} onClick={() => onOpenSource(a.source_id, a.page!, a.anchor_text)} title={t("원문 {n}쪽 보기", { n: a.page })}>
        {label}
      </button>
    ) : (
      <Link className={cls} href={readerHref(a.source_id, a.page)} title={t("원문 {n}쪽 보기", { n: a.page })}>
        {label}
      </Link>
    );
  const explained = detail?.atomics.find((a) => a.id === detail.explanation_atomic_id);
  // 근거가 있는 원문 쪽 — 같은 쪽은 한 번, 자료·쪽 순서
  const pages = [...new Map((detail?.atomics ?? []).filter((a) => a.page).map((a) => [`${a.source_id}-${a.page}`, a])).values()]
    .sort((x, y) => (x.source_id === y.source_id ? (x.page ?? 0) - (y.page ?? 0) : x.source_id.localeCompare(y.source_id)));
  return (
    <>
      {loading && <p className="hint">{t("불러오는 중...")}</p>}
      {!loading && !detail && <p className="hint">{t("노드를 클릭하면 상세 정보가 여기에 표시됩니다.")}</p>}
      {!loading && detail && (
        <>
          <p className="insp-crumb">{detail.cluster_label} › {detail.name}</p>
          <div className="insp-title">
            <h3>{detail.name}</h3>
            <StateBadge state={detail.state} />
          </div>
          <div className="insp-actions">
            {onQuiz && (
              <button type="button" className="btn" onClick={() => onQuiz(detail.id, detail.name)} disabled={detail.card_count === 0}>
                {t("이 개념 퀴즈")}
              </button>
            )}
            <button type="button" className={onQuiz ? "btn-secondary" : "btn"} onClick={() => onReview(detail.community, detail.cluster_label)} disabled={detail.card_count === 0}>
              {t("이 노드군 복습")}
            </button>
            {detail.atomics[0] &&
              (sourceLink(explained ?? detail.atomics[0], <><Icon name="file" size={14} /> {t("원문")}</>, "btn-ghost") ?? (
                <Link className="btn-ghost" href={atomHref(detail.atomics[0].id)}>{t("원문")}</Link>
              ))}
            {onMakeTask && (
              <button type="button" className="btn-ghost" onClick={() => onMakeTask(detail.id, detail.name)} title={t("이 개념을 공부할 할 일로 — 할 일 카드에 학습 상태가 보입니다")}>
                {t("할 일 추가")}
              </button>
            )}
          </div>

          <EasyExplain entityId={detail.id}
            pageLink={(sid, page) => sourceLink({ id: "", title: "", source_id: sid, page, anchor_text: null }, <>p.{page}</>, "src-page")} />

          {detail.explanation && (
            <section className="insp-section insp-explain">
              <h4>
                <Icon name="book" size={14} /> {t("핵심 설명")}
              </h4>
              <p>{boldMarks(detail.explanation)}</p>
              {explained?.page && (
                <p className="hint insp-cite">
                  {t("출처")}: {sourceLink(explained, <>p.{explained.page}</>, "src-page")}
                </p>
              )}
            </section>
          )}

          <section className="insp-section">
            <h4>
              {t("학습 상태")}
              <InfoTip>{t("이 개념 카드를 실제로 푼 기록입니다 — '좋음'·'쉬움'으로 답한 비율. 추정치가 아닙니다.")}</InfoTip>
            </h4>
            {(detail.reviews_total ?? 0) === 0 && detail.card_count === 0 ? (
              <p className="hint">{t("카드가 없어 아직 학습 전입니다.")}</p>
            ) : !detail.reviews_total ? (
              <p className="hint">{t("아직 푼 기록이 없습니다")}</p>
            ) : (
              <>
                <p>
                  {t("정답률 {p}%", { p: Math.round((detail.reviews_correct / detail.reviews_total) * 100) })}
                  <span className="hint"> · {t("{k}/{n}회", { k: detail.reviews_correct, n: detail.reviews_total })}</span>
                </p>
                <div className="frag-bar"><div style={{ width: `${(detail.reviews_correct / detail.reviews_total) * 100}%` }} /></div>
              </>
            )}
            <p className="hint">
              {t("카드 {cards}장 · 복습 도래 {due}장 · 연결 {links}개", { cards: detail.card_count, due: detail.due_card_count, links: detail.degree })}
            </p>
          </section>

          {pages.length > 0 && (
            <section className="insp-section">
              <h4>{t("원문 쪽")}</h4>
              <p className="insp-pages">
                {pages.map((a) => <span key={`${a.source_id}-${a.page}`}>{sourceLink(a, <>p.{a.page}</>, "src-page")}</span>)}
              </p>
            </section>
          )}

          <NeighborList title={t("선행 개념 (먼저 알아야 함)")} items={detail.prerequisites} arrow="↑" onPick={onPick} />
          <NeighborList title={t("이 개념이 필요한 것")} items={detail.dependents} arrow="↓" onPick={onPick} />
          <NeighborList title={t("상위 개념")} items={detail.parents} arrow="⊃" onPick={onPick} />
          <NeighborList title={t("하위 개념")} items={detail.children} arrow="⊂" onPick={onPick} />
          <NeighborList title={t("분류(~의 일종)")} items={detail.kinds ?? []} arrow="⊑" onPick={onPick} />
          <NeighborList title={t("종류")} items={detail.instances ?? []} arrow="⊒" onPick={onPick} />
          <NeighborList title={t("이전 단계")} items={detail.prev_steps ?? []} arrow="←" onPick={onPick} />
          <NeighborList title={t("다음 단계")} items={detail.next_steps ?? []} arrow="→" onPick={onPick} />
          <NeighborList title={t("용도(~에 쓰인다)")} items={detail.used_for ?? []} arrow="⇒" onPick={onPick} />
          <NeighborList title={t("이 개념을 쓰는 것")} items={detail.uses ?? []} arrow="⇐" onPick={onPick} />
          <NeighborList title={t("대조되는 개념")} items={detail.contradicts} arrow="↔" onPick={onPick} />
          <NeighborList title={t("관련 개념")} items={detail.related} arrow="·" onPick={onPick} />
        </>
      )}
    </>
  );
}

/** 설명 원문의 **굵게** 표시를 글자 그대로 보이지 않게 굵은 글씨로 바꾼다 */
export function boldMarks(text: string): ReactNode[] {
  return text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}


// 쉬운 설명 — 개념을 처음 열 때 화면 언어로 한 번 만들고(bulk 1회) 다음부터는 저장된 것을 보인다.
// 자료 근거 문장(쪽으로 감)과 자료 밖 일반 설명(옅게, '일반 설명' 표시)을 나눈다 — 답변의 두 블록과 같은 규칙.
function EasyExplain({ entityId, pageLink }: { entityId: string; pageLink: (sourceId: string, page: number) => ReactNode }) {
  const t = useT();
  const { locale } = useI18n();
  const [ex, setEx] = useState<ConceptExplainOut | null>(null);
  const [state, setState] = useState<"loading" | "making" | "ready" | "consent" | "limit" | "failed">("loading");
  useEffect(() => {
    let live = true;
    setEx(null);
    setState("loading");
    api.conceptExplain(entityId, locale).then(async (have) => {
      if (have) return live && (setEx(have), setState("ready"));
      if (!live) return;
      setState("making");
      try {
        const made = await api.makeConceptExplain(entityId, locale);
        if (live) (setEx(made), setState("ready"));
      } catch (err) {
        if (live) setState(isConsentRequired(err) ? "consent" : err instanceof ApiError && err.status === 429 ? "limit" : "failed");
      }
    }, () => live && setState("failed"));
    return () => {
      live = false;
    };
  }, [entityId, locale]);
  if (state === "failed" || (state === "ready" && !ex?.sentences.length)) return null;
  const doc = ex?.sentences.filter((s) => s.kind === "doc") ?? [];
  const general = ex?.sentences.filter((s) => s.kind === "general") ?? [];
  return (
    <section className="insp-section insp-easy">
      <h4>
        <Icon name="sparkle" size={14} /> {t("쉬운 설명")}
        <InfoTip>{t("처음 열 때 한 번 만들어 둡니다. 자료 문장은 원문과 대조해 통과한 것만, '일반 설명'은 자료 밖 비유·배경입니다.")}</InfoTip>
      </h4>
      {(state === "loading" || state === "making") && <p className="hint">{state === "making" ? t("설명을 만드는 중…") : "…"}</p>}
      {state === "consent" && <p className="hint">{t("AI 처리 동의 후에 만들 수 있습니다")}</p>}
      {state === "limit" && <p className="hint">{t("사용량 한도에 닿아 지금은 만들 수 없습니다")}</p>}
      {doc.map((s, i) => (
        <p key={i}>
          {s.text} {s.source_id && s.page ? pageLink(s.source_id, s.page) : null}
        </p>
      ))}
      {general.length > 0 && (
        <div className="insp-general">
          <span className="hint">{t("일반 설명")}</span>
          {general.map((s, i) => <p key={i}>{s.text}</p>)}
        </div>
      )}
    </section>
  );
}

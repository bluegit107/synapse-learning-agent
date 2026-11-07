"use client";

import { Icon } from "@/components/icon";
import { NodeDetail } from "@/components/graph/node-inspector";
import { useT } from "@/i18n";
import type { GraphNodeDetailOut } from "@/lib/types";

// 서재 오른쪽 칸 — 개념을 골랐을 때만 열리는 개념 패널(옛 '스튜디오'를 해체했다).
// 오늘의 복습·주제별 학습은 복습 탭(대시보드)으로 옮겼다(components/review/topic-progress.tsx).
interface Props {
  detail: GraphNodeDetailOut | null;
  detailLoading: boolean;
  onPick: (id: string) => void;
  onClose: () => void;
  onReview: (community: number, label: string) => void;
  onQuiz: (entityId: string, name: string) => void;
  onMakeTask: (entityId: string, name: string) => void;
  onOpenSource: (sourceId: string, page: number, anchor?: string | null) => void;
}

export function ConceptPanel({ detail, detailLoading, onPick, onClose, onReview, onQuiz, onMakeTask, onOpenSource }: Props) {
  const t = useT();
  return (
    <section className="nb-panel nb-studio" aria-label={t("개념 상세")}>
      <header className="nb-panel-head nb-concept-head">
        <h2>{t("개념")}</h2>
        <button type="button" className="nb-icon-btn" onClick={onClose} aria-label={t("닫기")} title={t("닫기")}>
          <Icon name="x" size={16} />
        </button>
      </header>
      <div className="nb-scroll">
        <NodeDetail detail={detail} loading={detailLoading} onPick={onPick} onReview={onReview} onQuiz={onQuiz} onMakeTask={onMakeTask} onOpenSource={onOpenSource} />
      </div>
    </section>
  );
}

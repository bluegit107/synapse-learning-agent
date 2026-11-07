"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { InfoTip } from "@/components/info-tip";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import { usePresence } from "@/lib/presence";
import { stashSession } from "@/lib/review-session";
import type { IsolatedNodeOut } from "@/lib/types";

// "정리 필요" — 승인 큐(병합·관계 확인)와 연결이 끊긴 개념을 그래프 구석의 칩 하나로 묶었다(2026-09-30).
// 둘 다 "지도를 다듬는 일"이라 매일 하는 복습·질문과 떨어뜨려 두고, 필요할 때만 펼친다.
export function TidyCorner({ onPick, refreshKey }: { onPick: (id: string) => void; refreshKey: number }) {
  const t = useT();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const pop = usePresence(open, 180);
  const [merges, setMerges] = useState(0);
  const [relations, setRelations] = useState(0);
  const [isolated, setIsolated] = useState<IsolatedNodeOut[]>([]);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    api.listMerges().then((m) => setMerges(m.length), () => setMerges(0));
    api.listRelationReviews().then((r) => setRelations(r.length), () => setRelations(0));
    api.isolated().then(setIsolated, () => setIsolated([]));
  }, [refreshKey]);

  const total = merges + relations + isolated.length;
  if (total === 0) return null;

  async function reviewIsolated() {
    try {
      const s = await api.sessionFromIsolated();
      if (!s.card_ids.length) return setNotice(t("고립 개념에 대한 카드가 아직 없습니다."));
      stashSession({ source: "isolated", label: t("연결이 끊긴 개념"), card_ids: s.card_ids });
      router.push("/review");
    } catch {
      setNotice(t("복습 세션을 만들지 못했습니다."));
    }
  }

  return (
    <div className={`nb-tidy${open ? " open" : ""}`}>
      <button type="button" className="nb-tidy-chip" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        {t("정리 필요")} <span className="nb-count">{total}</span>
      </button>
      {pop.mounted && (
        <div className={`nb-tidy-pop${pop.closing ? " is-closing" : ""}`} role="dialog" aria-label={t("정리 필요")}>
          {merges + relations > 0 && (
            <section>
              <h3>{t("승인 대기 {n}", { n: merges + relations })}</h3>
              <p className="hint">
                {merges > 0 && t("같은 개념 병합 제안 {n}", { n: merges })}
                {merges > 0 && relations > 0 && " · "}
                {relations > 0 && t("관계 방향 확인 {n}", { n: relations })}
              </p>
              <Link className="btn-secondary" href="/suggestions">
                {t("승인 큐 열기")}
              </Link>
            </section>
          )}
          {isolated.length > 0 && (
            <section>
              <h3>
                {t("연결이 끊긴 개념 {n}", { n: isolated.length })}
                <InfoTip>{t("잊은 것이 아니라 다른 개념과 아직 이어지지 않은 것입니다.")}</InfoTip>
              </h3>
              <ul className="nb-iso-list">
                {isolated.slice(0, 30).map((n) => (
                  <li key={n.entity_id}>
                    <button type="button" className="lane-item" onClick={() => onPick(n.entity_id)}>
                      {n.name}
                    </button>
                  </li>
                ))}
              </ul>
              <button type="button" className="btn-ghost" onClick={reviewIsolated}>
                {t("이 개념들 복습")}
              </button>
            </section>
          )}
          {notice && <p className="hint" role="status">{notice}</p>}
        </div>
      )}
    </div>
  );
}

"use client";

// 학습 보조 — 같은 페이지지만 사용자의 할 일과 따로. 복습 일정은 기억 모델(FSRS)이 정하므로 "내가 만든 것"과 섞지 않는다.
// 구석 토글로 열고 닫는다(기본 닫힘). 오른쪽에서 떠오르고, 닫을 때 같은 길로 사라진다.
//  · 오늘 복습   · 2주 복습 예보(단일 계열 막대 — 범례 없이 제목이 계열 이름)
//  · 시험·마감 준비도(취약 → 새 카드 → 학습 중 → 익숙함 누적 막대, 색 + 숫자 라벨 + 범례 — dataviz 검증 팔레트)
//  · 취약 주제 → "할 일로"(누를 때만 만든다)
import Link from "next/link";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { tk, useI18n } from "@/i18n";
import { dDay, fromISO, weekdayLabel, type ISODate } from "@/lib/dates";
import type { LearningAssist, Readiness } from "@/lib/types";
import { MILESTONE_KIND_ICON, MILESTONE_KIND_LABEL } from "./shared";

interface Props {
  data: LearningAssist | null;
  today: ISODate;
  closing?: boolean;
  onMakeTask: (title: string) => void;
  onClose: () => void;
}

const SEGS = [
  { key: "weak", label: tk("취약") },
  { key: "new", label: tk("새 카드") },
  { key: "learning", label: tk("학습 중") },
  { key: "mature", label: tk("익숙함") },
] as const;

function ReadinessBar({ r }: { r: Readiness }) {
  const { t } = useI18n();
  const total = Math.max(1, r.total);
  return (
    <div className="ready-bar" role="img" aria-label={SEGS.map((s) => `${t(s.label)} ${r[s.key]}`).join(", ")}>
      {SEGS.map((s) =>
        r[s.key] > 0 ? (
          <span key={s.key} className={`seg-${s.key}`} style={{ flexGrow: r[s.key] / total }} title={t("{label} {n}장", { label: t(s.label), n: r[s.key] })}>
            {r[s.key] / total >= 0.12 ? r[s.key] : ""}
          </span>
        ) : null,
      )}
    </div>
  );
}

export function LearningAssistPanel({ data, today, closing, onMakeTask, onClose }: Props) {
  const { t, locale } = useI18n();
  const two = data?.forecast.slice(0, 14) ?? [];
  const max = Math.max(1, ...two.map((f) => f.count));
  const weekTotal = data?.forecast.slice(0, 7).reduce((s, f) => s + f.count, 0) ?? 0;
  return (
    <aside className={`assist${closing ? " is-closing" : ""}`} aria-label={t("학습 보조")}>
      <header className="assist-head">
        <div className="nb-tile-row">
          <h2>
            <Icon name="book" size={16} /> {t("학습 보조")}
            <InfoTip>{t("복습 일정은 기억 모델이 정합니다 — 내 할 일과 따로 보여요. 켜 둔 동안 달력·타임라인에도 겹쳐 보입니다")}</InfoTip>
          </h2>
          <button type="button" className="icon-btn" aria-label={t("학습 보조 닫기")} onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>
      </header>

      {!data ? (
        <p className="hint">{t("불러오는 중...")}</p>
      ) : (
        <>
          <div className="nb-tile assist-today">
            <div>
              <p className="nb-tile-label">{t("오늘 복습")}</p>
              <p className="nb-big">
                {data.due_today}
                <span className="hint"> {t("장")}</span>
              </p>
            </div>
            <Link className="btn" href="/review">
              {t("복습 시작")}
            </Link>
          </div>

          <div className="nb-tile">
            <div className="nb-tile-row">
              <p className="nb-tile-label">{t("복습 예보 · 2주")}</p>
              <span className="hint">{t("이번 주 {n}장", { n: weekTotal })}</span>
            </div>
            <div className="forecast" role="img" aria-label={two.map((f) => `${f.date} ${f.count}`).join(", ")}>
              {two.map((f, i) => {
                const isPeak = f.count === max && f.count > 0;
                return (
                  <div
                    key={f.date}
                    className={`fc-col${f.date === today ? " today" : ""}`}
                    data-tip={t("{date} ({wd}) · {n}장", { date: f.date.slice(5), wd: weekdayLabel(f.date, locale), n: f.count })}
                  >
                    {/* 숫자는 오늘·최댓값에만(선택적 직접 라벨), 나머지는 말풍선 */}
                    <span className="fc-val">{(i === 0 || isPeak) && f.count > 0 ? f.count : ""}</span>
                    <i style={{ height: `${f.count ? Math.max(6, (f.count / max) * 100) : 0}%` }} />
                    <span className="fc-day">{fromISO(f.date).getDate()}</span>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="nb-tile">
            <p className="nb-tile-label">
              {t("시험·마감 준비도")}
              <InfoTip>{t("마일스톤에 시험 범위 문서를 걸면 남은 날 동안 하루에 몇 장을 봐야 하는지 알려 드립니다.")}</InfoTip>
            </p>
            {data.milestones.length === 0 ? (
              <p className="hint">–</p>
            ) : (
              <>
                <p className="hint ready-legend">
                  {SEGS.map((s) => (
                    <span key={s.key}>
                      <i className={`seg-${s.key}`} /> {t(s.label)}
                    </span>
                  ))}
                </p>
                <ul className="ready-list">
                  {data.milestones.map((r) => (
                    <li key={r.milestone_id}>
                      <div className="ready-head">
                        <strong>
                          <Icon name={MILESTONE_KIND_ICON[r.kind]} size={14} /> {r.title}
                        </strong>
                        <span className={`dday${r.days_left <= 3 ? " soon" : ""}`}>{dDay(r.date, today)}</span>
                      </div>
                      <ReadinessBar r={r} />
                      <p className="hint">
                        {t(MILESTONE_KIND_LABEL[r.kind])} · {t("익숙함 {m}/{n}", { m: r.mature, n: r.total })}
                        {r.per_day !== null && r.total - r.mature > 0 && ` · ${t("남은 {d}일 동안 하루 {n}장", { d: r.days_left, n: r.per_day })}`}
                      </p>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>

          {data.weak_topics.length > 0 && (
            <div className="nb-tile">
              <p className="nb-tile-label">{t("취약 주제")}</p>
              <ul className="weak-list">
                {data.weak_topics.map((w) => (
                  <li key={w.community}>
                    <span className="weak-name" title={w.label}>
                      {w.label}
                    </span>
                    <span className="hint">{t("{n}장", { n: w.weak_card_count })}</span>
                    <button type="button" className="chip-btn" onClick={() => onMakeTask(t("복습: {topic}", { topic: w.label }))} title={t("오늘 마감 할 일로 만든다")}>
                      <Icon name="plus" size={12} /> {t("할 일로")}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </aside>
  );
}

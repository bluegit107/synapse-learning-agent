"use client";

// 그래프 임계값 디버그 패널(2026-10-07 사용자 피드백) — 노드·간선 임계값을 직접 움직여 보며 "의미 있는 그래프"의 기준을 찾는다.
// ?debug=1 또는 Ctrl+Shift+D로 연다. 화면에서만 거른다(서버 데이터·학습 기록은 그대로). 값은 이 브라우저에 남는다.
// 고른 값은 "설정 복사"로 넘겨 받아 기본 규칙으로 옮긴다.
import { useState } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { useT } from "@/i18n";
import { DEFAULT_TUNING, PREDICATES, type GraphTuning, type TuningStats } from "@/lib/graph-tuning";

function Range({
  label, value, min, max, step, onChange, format, info,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (v: number) => void;
  format?: (v: number) => string;
  info?: string;
}) {
  return (
    <label className="gt-range">
      <span className="gt-range-head">
        <span>
          {label}
          {info && <InfoTip>{info}</InfoTip>}
        </span>
        <b>{format ? format(value) : value}</b>
      </span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  );
}

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="gt-check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

export function GraphTuningPanel({
  tuning, onChange, stats, closing, onClose,
}: {
  tuning: GraphTuning;
  onChange: (t: GraphTuning) => void;
  stats: TuningStats | null;
  closing?: boolean;
  onClose: () => void;
}) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const set = (patch: Partial<GraphTuning>) => onChange({ ...tuning, ...patch });
  const off = (v: number) => (v === 0 ? t("끔") : String(v));

  return (
    <aside className={`gt-panel${closing ? " is-closing" : ""}`} aria-label={t("그래프 임계값")}>
      <header className="gt-head">
        <h3>
          <Icon name="filter" size={15} /> {t("그래프 임계값")}
          <InfoTip>{t("화면에서만 거릅니다 — 서버 데이터와 학습 기록은 그대로입니다. 값은 이 브라우저에 남습니다.")}</InfoTip>
        </h3>
        <button type="button" className="icon-btn sm" onClick={onClose} aria-label={t("닫기")}>
          <Icon name="x" size={14} />
        </button>
      </header>

      {stats && (
        <div className="gt-stats">
          <span>
            {t("노드")} <b>{stats.nodes}</b>/{stats.totalNodes}
          </span>
          <span>
            {t("간선")} <b>{stats.edges}</b>/{stats.totalEdges}
          </span>
          <span>
            {t("평균 차수")} <b>{stats.avgDegree.toFixed(1)}</b>
          </span>
          <span>
            {t("최대")} <b>{stats.maxDegree}</b>
          </span>
          {stats.hubs.length > 0 && (
            <p className="gt-hubs" title={t("차수가 가장 높은 노드")}>
              {stats.hubs.map((h) => `${h.label}(${h.degree})`).join(" · ")}
            </p>
          )}
        </div>
      )}

      <div className="gt-body">
        <section>
          <h4>{t("간선")}</h4>
          <div className="gt-preds">
            {PREDICATES.map((p) => (
              <Check key={p} label={p} checked={tuning.predicates[p]} onChange={(v) => set({ predicates: { ...tuning.predicates, [p]: v } })} />
            ))}
          </div>
          <Range label={t("확신도 하한")} value={tuning.minConfidence} min={0} max={1} step={0.05} onChange={(v) => set({ minConfidence: v })} format={(v) => v.toFixed(2)} info={t("LLM이 관계를 뽑을 때 붙인 확신도. RELATED_TO는 대부분 0.5~0.8입니다.")} />
          <Range label={t("함께 나온 횟수 하한")} value={tuning.minSupport} min={0} max={10} step={1} onChange={(v) => set({ minSupport: v })} info={t("두 개념이 같은 원자문서에 함께 나온 횟수 — 원문에 근거한 연결 강도입니다.")} />
          <Range label={t("노드당 상위 간선 수")} value={tuning.topK} min={0} max={15} step={1} onChange={(v) => set({ topK: v })} format={off} info={t("노드마다 점수(확신도 × 함께 나온 횟수) 상위 k개만 남깁니다. 허브의 간선 수가 줄어듭니다.")} />
          <Check label={t("양 끝 모두의 상위 k일 때만")} checked={tuning.mutual} onChange={(v) => set({ mutual: v })} />
          <Check label={t("노드군 사이 간선 숨김")} checked={tuning.hideCrossCluster} onChange={(v) => set({ hideCrossCluster: v })} />
        </section>

        <section>
          <h4>{t("노드")}</h4>
          <Range label={t("언급한 원자문서 수 하한")} value={tuning.minMentions} min={0} max={20} step={1} onChange={(v) => set({ minMentions: v })} />
          <Range label={t("나온 문서 수 하한")} value={tuning.minDocs} min={0} max={5} step={1} onChange={(v) => set({ minDocs: v })} />
          <Range label={t("PageRank 상위 노드 수")} value={tuning.maxNodes} min={0} max={400} step={10} onChange={(v) => set({ maxNodes: v })} format={off} />
          <Check label={t("코드 식별자처럼 생긴 이름 숨김")} checked={tuning.hideCodeLike} onChange={(v) => set({ hideCodeLike: v })} />
          <div className="gt-preds">
            <span className="hint">{t("승격 이유")}</span>
            {(["frequency", "heading", "user"] as const).map((r) => (
              <Check key={r} label={r} checked={tuning.reasons[r]} onChange={(v) => set({ reasons: { ...tuning.reasons, [r]: v } })} />
            ))}
          </div>
          <Check label={t("거른 뒤 연결 없는 노드 숨김")} checked={tuning.hideIsolated} onChange={(v) => set({ hideIsolated: v })} />
        </section>
      </div>

      <footer className="gt-foot">
        <button type="button" className="chip-btn" onClick={() => onChange(DEFAULT_TUNING)}>
          {t("초기화")}
        </button>
        <button
          type="button"
          className="chip-btn"
          onClick={() =>
            navigator.clipboard?.writeText(JSON.stringify(tuning, null, 2)).then(
              () => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1600);
              },
              () => undefined,
            )
          }
        >
          <Icon name={copied ? "check" : "file"} size={13} /> {copied ? t("복사했습니다") : t("설정 복사")}
        </button>
      </footer>
    </aside>
  );
}

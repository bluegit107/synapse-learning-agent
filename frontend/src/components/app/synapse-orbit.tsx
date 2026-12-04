"use client";

// 로비의 시냅스 궤도(2026-11-30 관리자: "애니메이션이 별로 — 21st.dev처럼 fancy하게, 노트북에 색은 빼고").
// 21st.dev의 Background Paths(흐르는 가는 곡선)와 Radial Orbital(가운데 코어를 도는 아이콘 노드)를 시냅스로 다시 짰다:
//   뒤: 흑백 곡선 다발이 천천히 흐른다(축삭) · 가운데: Synapse 표식 코어가 맥박처럼 번진다 · 둘레: 노트북 = 라인 아이콘 노드.
// 숫자는 측정값만 — 노드 둘레 호 = 익숙한 카드 비율, 배지 = 지금 복습할 카드. 실제로 도는 일만 따로 움직인다:
//   처리 중이면 코어 ↔ 노드 선을 따라 신호가 빠르게 오가고, 녹음 중이면 노드에 빨간 맥박.
// 노드는 링크(키보드로 닿는다), 끝의 점선 노드는 새 노트북. 움직임 줄이기면 멈춘 그림만.
import { motion, useReducedMotion } from "motion/react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { Icon, type IconName } from "@/components/icon";
import { useT } from "@/i18n";

export type OrbitLot = {
  id: string;
  name: string;
  icon: IconName;
  docs: number;
  processing: number;
  recording: boolean;
  familiar: number;   // 0~1 — 익숙한 카드 / 전체 카드(측정)
  due: number;        // 지금 복습할 카드
};

const H = 280;
const NODE = 48;

/** 흐르는 곡선 다발 — 폭에 맞춰 왼쪽 아래에서 오른쪽 위로 휘는 가는 선(번호마다 조금씩 어긋나게). */
function fiberPath(i: number, W: number, side: 1 | -1): string {
  const o = i * 7;
  const y0 = side === 1 ? H + 40 - o : -40 + o;
  const y1 = H / 2 + side * (24 - o * 0.6);
  return `M${-80} ${y0} C ${W * 0.22} ${y0 - side * 40}, ${W * 0.38} ${y1 + side * 60}, ${W * 0.55} ${y1} S ${W * 0.9} ${H / 2 - side * (60 + o)}, ${W + 80} ${y1 - side * (40 + o * 0.8)}`;
}

export function SynapseOrbit({ lots, onNew }: { lots: OrbitLot[]; onNew: () => void }) {
  const t = useT();
  const reduce = useReducedMotion();
  const box = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(960);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const cx = W / 2;
  const labelW = W < 560 ? 76 : 112;   // 좁은 화면(폰)에서는 이름 칸을 줄인다 — 양끝 노드 이름이 잘리지 않게
  const cy = H / 2 - 6;
  // 노드 자리 — 코어 둘레 타원. 노트북 수 + 새 노트북 자리 하나를 고르게(위쪽 가운데에서 시작)
  const nodes = useMemo(() => {
    const n = lots.length + 1;
    const rx = Math.min(W * 0.4, 420);
    const ry = H * 0.34;
    const twoRings = n > 8;   // 많으면 안팎 두 줄로 엇갈려 — 타원 양끝에서 노드·이름이 겹치지 않게
    return Array.from({ length: n }, (_, i) => {
      const a = -Math.PI / 2 + (i + 0.5) * ((Math.PI * 2) / n) + (n === 1 ? Math.PI / 2 : 0);
      const k = twoRings && i % 2 ? 0.72 : 1;
      return { x: cx + Math.cos(a) * rx * k, y: cy + Math.sin(a) * ry * k, lot: lots[i] ?? null };
    });
  }, [lots, W, cx, cy]);
  const fibers = useMemo(() => [
    ...Array.from({ length: 14 }, (_, i) => ({ d: fiberPath(i, W, 1), i })),
    ...Array.from({ length: 10 }, (_, i) => ({ d: fiberPath(i, W, -1), i: i + 14 })),
  ], [W]);
  const link = (x: number, y: number) => {
    // 코어 → 노드 곡선(가운데가 살짝 휘게 — 시냅스 가지처럼)
    const mx = (cx + x) / 2 + (y - cy) * 0.18;
    const my = (cy + y) / 2 - (x - cx) * 0.08;
    return `M${cx} ${cy} Q ${mx} ${my} ${x} ${y}`;
  };

  return (
    <div ref={box} className="relative overflow-hidden text-ink" style={{ height: H }}>
      <svg aria-hidden className="pointer-events-none absolute inset-0 h-full w-full" viewBox={`0 0 ${W} ${H}`}>
        {/* 축삭 — 흐르는 곡선 */}
        <g fill="none" stroke="currentColor">
          {fibers.map((f) => (
            <motion.path key={f.i} d={f.d} strokeWidth={0.5 + (f.i % 5) * 0.12} strokeOpacity={0.05 + (f.i % 6) * 0.018}
              initial={{ pathLength: 0.45, pathOffset: (f.i % 9) / 9 }}
              animate={reduce ? undefined : { pathOffset: [(f.i % 9) / 9, (f.i % 9) / 9 + 1] }}
              transition={{ duration: 24 + (f.i % 7) * 3, repeat: Infinity, ease: "linear" }} />
          ))}
        </g>
        {/* 코어 ↔ 노드 시냅스 — 신호가 오간다(처리 중이면 빠르게) */}
        {nodes.map((nd, i) => {
          const d = link(nd.x, nd.y);
          const busy = !!nd.lot?.processing;
          return (
            <g key={`l${i}`}>
              <path d={d} fill="none" stroke="currentColor" strokeOpacity={nd.lot ? 0.16 : 0.08} strokeWidth={1}
                strokeDasharray={nd.lot ? undefined : "3 5"} />
              {nd.lot && !reduce && (
                <circle r={busy ? 3 : 2.2} fill="currentColor" fillOpacity={busy ? 0.9 : 0.45}>
                  <animateMotion dur={`${busy ? 1.6 : 5 + (i % 3) * 1.3}s`} begin={`${(i * 0.7) % 3}s`} repeatCount="indefinite"
                    keyPoints={busy ? "0;1;0" : "0;1"} keyTimes={busy ? "0;0.5;1" : "0;1"} calcMode="linear" path={d} />
                </circle>
              )}
            </g>
          );
        })}
      </svg>

      {/* 코어 — Synapse 표식 + 번지는 고리 */}
      <div aria-hidden className="pointer-events-none absolute" style={{ left: cx - 34, top: cy - 34, width: 68, height: 68 }}>
        {!reduce && [0, 1].map((k) => (
          <motion.span key={k} className="absolute inset-0 rounded-full border border-ink/15"
            initial={{ scale: 0.7, opacity: 0.6 }} animate={{ scale: 1.9, opacity: 0 }}
            transition={{ duration: 3.6, repeat: Infinity, delay: k * 1.8, ease: "easeOut" }} />
        ))}
        <span className="absolute inset-1.5 grid place-items-center rounded-full bg-surface shadow-[0_6px_24px_rgb(0_0_0/0.08)]">
          <span className="size-7" style={{ background: "var(--syn-brand-mark) center / contain no-repeat" }} />
        </span>
      </div>

      {/* 노드 */}
      {nodes.map((nd, i) => (
        <motion.div key={nd.lot?.id ?? "new"} className="absolute flex flex-col items-center"
          style={{ left: nd.x - labelW / 2, top: nd.y - NODE / 2, width: labelW }}
          initial={{ opacity: 0, scale: 0.8 }} animate={{ opacity: 1, scale: 1, y: reduce ? 0 : [0, -4, 0] }}
          transition={{ opacity: { duration: 0.5, delay: i * 0.06 }, scale: { duration: 0.5, delay: i * 0.06 },
            y: { duration: 5 + (i % 3), repeat: Infinity, ease: "easeInOut", delay: i * 0.4 } }}>
          {nd.lot ? <NotebookNode lot={nd.lot} reduce={!!reduce} labelW={labelW} /> : (
            <button type="button" onClick={onNew} aria-label={t("새 노트북 만들기")} title={t("새 노트북 만들기")}
              className="grid place-items-center rounded-full border border-dashed border-ink/25 text-ink-muted transition-colors hover:border-ink/50 hover:text-ink"
              style={{ width: NODE, height: NODE }}>
              <Icon name="plus" size={18} />
            </button>
          )}
        </motion.div>
      ))}
    </div>
  );
}

function NotebookNode({ lot, reduce, labelW }: { lot: OrbitLot; reduce: boolean; labelW: number }) {
  const t = useT();
  const R = NODE / 2 + 3;
  const C = 2 * Math.PI * R;
  return (
    <Link href={`/n/${lot.id}`} title={lot.name}
      className="group flex flex-col items-center gap-1.5 no-underline focus-visible:outline-none">
      <span className="relative grid place-items-center rounded-full bg-surface text-ink shadow-[0_4px_16px_rgb(0_0_0/0.07)] transition-transform duration-(--dur-base) ease-soft group-hover:scale-110 group-focus-visible:ring-2 group-focus-visible:ring-focus"
        style={{ width: NODE, height: NODE }}>
        <Icon name={lot.icon} size={20} />
        {/* 익숙함 호 — 측정값(익숙한 카드 / 전체) */}
        <svg aria-hidden className="pointer-events-none absolute -inset-[3px] -rotate-90" viewBox={`0 0 ${2 * R + 2} ${2 * R + 2}`}>
          <circle cx={R + 1} cy={R + 1} r={R} fill="none" stroke="currentColor" strokeOpacity={0.08} strokeWidth={2} />
          {lot.familiar > 0 && (
            <circle cx={R + 1} cy={R + 1} r={R} fill="none" stroke="currentColor" strokeOpacity={0.7} strokeWidth={2}
              strokeLinecap="round" strokeDasharray={`${C * lot.familiar} ${C}`} />
          )}
        </svg>
        {lot.recording && !reduce && (
          <motion.span aria-hidden className="absolute inset-0 rounded-full border-2 border-accent"
            animate={{ scale: [1, 1.45], opacity: [0.9, 0] }} transition={{ duration: 1.4, repeat: Infinity, ease: "easeOut" }} />
        )}
        {lot.recording && <span className="absolute -top-0.5 -left-0.5 size-2.5 rounded-full bg-accent" title={t("녹음 중")} />}
        {lot.due > 0 && (
          <span className="absolute -top-1 -right-1 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-ink px-1 text-[10px] font-semibold text-surface tabular-nums"
            title={t("복습할 카드 {n}장", { n: lot.due })}>{lot.due > 99 ? "99+" : lot.due}</span>
        )}
      </span>
      <span className="truncate text-micro font-medium text-ink-muted transition-colors group-hover:text-ink" style={{ maxWidth: labelW }}>{lot.name}</span>
    </Link>
  );
}

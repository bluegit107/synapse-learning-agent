"use client";

// 떠 있는 녹음 창 — 어느 화면에 있어도 남는다. 끌어서 옮기고(위치는 기억), 접으면 점과 시간만.
// Notability처럼 필기를 가리지 않게 작게. 이름을 누르면 그 노트북으로 돌아간다.
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { formatClock, useRecorder } from "@/lib/recorder";

const POS_KEY = "synapse.recorder.pos";
const BARS = 14;

export function RecorderPip() {
  const t = useT();
  const r = useRecorder();
  const router = useRouter();
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const [mini, setMini] = useState(false);
  const [levels, setLevels] = useState<number[]>(() => Array(BARS).fill(0));
  const drag = useRef<{ dx: number; dy: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    try {
      const v = JSON.parse(localStorage.getItem(POS_KEY) ?? "null");
      if (v && typeof v.x === "number") setPos(v);
    } catch {
      // 저장소가 막혀도 기본 자리
    }
  }, []);
  useEffect(() => {
    setLevels((ls) => [...ls.slice(1), r.status === "recording" ? r.level : 0]);
  }, [r.elapsedMs, r.level, r.status]);

  if (r.status === "idle") return null;
  const recording = r.status === "recording";
  const ended = !!r.replay?.ended;

  const onDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("button,a")) return;
    const rect = box.current!.getBoundingClientRect();
    drag.current = { dx: e.clientX - rect.left, dy: e.clientY - rect.top };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const onMove = (e: React.PointerEvent) => {
    if (!drag.current) return;
    const w = box.current?.offsetWidth ?? 200;
    const h = box.current?.offsetHeight ?? 44;
    setPos({
      x: Math.min(window.innerWidth - w - 8, Math.max(8, e.clientX - drag.current.dx)),
      y: Math.min(window.innerHeight - h - 8, Math.max(8, e.clientY - drag.current.dy)),
    });
  };
  const onUp = () => {
    if (!drag.current) return;
    drag.current = null;
    try {
      if (pos) localStorage.setItem(POS_KEY, JSON.stringify(pos));
    } catch {
      // 무시
    }
  };

  return (
    <div
      data-ui
      ref={box}
      role="region"
      aria-label={t("녹음")}
      onPointerDown={onDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      style={pos ? { left: pos.x, top: pos.y } : { left: 16, bottom: 16 }}
      className="fixed z-50 flex touch-none select-none items-center gap-2 rounded-full border border-line-strong bg-surface py-1.5 pr-1.5 pl-3 text-meta text-ink shadow-[0_8px_24px_rgb(0_0_0/0.12)]"
    >
      <span className={cn("size-2.5 rounded-full", ended ? "bg-ink-faint" : "bg-state-weak", recording && "animate-pulse")} aria-hidden />
      {r.status === "error" ? (
        <span className="text-state-weak">
          {r.error === "NotAllowedError" ? t("마이크 권한이 필요해요") : r.error === "mic-ended" ? t("녹음이 멈췄어요") : t("마이크를 쓸 수 없어요")}
        </span>
      ) : (
        <>
          {!mini && (
            <button type="button" onClick={() => r.collectionId && router.push(`/n/${r.collectionId}`)}
              className="max-w-36 truncate text-ink-muted hover:text-ink">{r.notebookName}</button>
          )}
          <span className="font-medium tabular-nums">{r.status === "starting" ? "··:··" : formatClock(r.elapsedMs)}</span>
          {r.replay && (ended
            ? <span className="rounded-sm bg-sunken px-1.5 text-micro text-ink-muted">{t("재생 끝")}</span>
            : <span className="rounded-sm bg-sunken px-1.5 text-micro text-ink-muted" title={t("가져온 전사를 재생 중")}>×{r.replay.speed}</span>)}
          {r.muted && (
            <span className="text-micro text-state-weak" role="status" title={t("화면이 꺼졌거나 다른 앱이 마이크를 쓰는 중이에요. 이 동안은 녹음되지 않아요.")}>
              {t("마이크 끊김")}
            </span>
          )}
          {!mini && r.dropped > 0 && (
            <span className="text-micro text-state-weak" title={t("서버가 받지 않은 조각 {n}개 — 그 부분은 전사되지 않았어요", { n: r.dropped })}>
              <Icon name="alert" size={12} /> {r.dropped}
            </span>
          )}
          {!mini && !r.replay && (
            <span className="flex h-4 items-center gap-[2px]" aria-hidden>
              {levels.map((v, i) => (
                <span key={i} className="w-[3px] rounded-full bg-state-weak/70" style={{ height: `${Math.max(12, v * 100)}%` }} />
              ))}
            </span>
          )}
          {!mini && r.pending > 0 && (
            <span className="text-micro text-ink-faint" title={t("올리지 못한 조각 {n}개 — 연결되면 다시 보냅니다", { n: r.pending })}>
              <Icon name="upload" size={12} /> {r.pending}
            </span>
          )}
        </>
      )}
      <span className="flex items-center">
        {r.status !== "error" && !ended && (
          <button type="button" onClick={recording ? r.pause : r.resume} aria-label={recording ? t("일시정지") : t("다시 녹음")}
            className="grid size-8 place-items-center rounded-full text-ink-muted hover:bg-sunken hover:text-ink">
            <Icon name={recording ? "pause" : "mic"} size={16} />
          </button>
        )}
        <button type="button" onClick={() => void r.stop()} aria-label={t("녹음 끝내기")}
          className="grid size-8 place-items-center rounded-full text-ink-muted hover:bg-sunken hover:text-ink">
          <Icon name="stop" size={16} />
        </button>
        <button type="button" onClick={() => setMini((m) => !m)} aria-label={mini ? t("펼치기") : t("접기")}
          className="grid size-8 place-items-center rounded-full text-ink-faint hover:bg-sunken hover:text-ink">
          <Icon name={mini ? "maximize" : "minus"} size={14} />
        </button>
      </span>
    </div>
  );
}

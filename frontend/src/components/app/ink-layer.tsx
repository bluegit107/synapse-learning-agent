"use client";

// 원문 위 필기 — 쪽마다 투명 SVG. 획은 perfect-freehand(MIT)로 압력을 반영해 그린다. 좌표는 쪽 크기 기준 0~1이라
// 확대·축소해도 제자리. 펜(스타일러스)을 한 번이라도 쓰면 그 뒤로 손가락은 스크롤만(손바닥 무시) — GoodNotes·Notability 방식.
// 저장은 그 쪽 획 전체를 잠깐 모았다가 PUT(/ink/{자료}/{쪽}). 보이는 쪽만 불러온다.
import { getStroke } from "perfect-freehand";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { InkStroke } from "@/lib/types";

export type InkTool = "none" | "pen" | "highlighter" | "eraser" | "note";

let sawPen = false; // 이 탭에서 스타일러스를 본 적이 있다 → 손가락은 그리지 않는다

function pathOf(s: InkStroke, w: number, h: number, live = false): string {
  const pts = s.points.map(([x, y, p]) => [x * w, y * h, p] as [number, number, number]);
  const size = (s.size * w) / 800;
  const outline = getStroke(pts, {
    size: s.tool === "highlighter" ? size * 3 : size,
    thinning: s.tool === "highlighter" ? 0 : 0.55,
    smoothing: 0.5,
    streamline: 0.45,
    simulatePressure: pts.every((p) => p[2] === 0.5),
    last: !live,
  });
  if (!outline.length) return "";
  const d = outline.reduce<(string | number)[]>(
    (acc, [x0, y0], i, arr) => {
      const [x1, y1] = arr[(i + 1) % arr.length];
      acc.push(x0, y0, (x0 + x1) / 2, (y0 + y1) / 2);
      return acc;
    },
    ["M", ...outline[0], "Q"],
  );
  return `${d.join(" ")} Z`;
}

function near(s: InkStroke, x: number, y: number, r: number): boolean {
  return s.points.some(([px, py]) => Math.hypot(px - x, py - y) < r);
}

export function InkLayer({ sourceId, page, tool, color, onEdited, undoSignal, onPlaceNote }: {
  sourceId: string;
  page: number;
  tool: InkTool;
  color: string;
  onEdited: (page: number) => void; // 마지막으로 고친 쪽(되돌리기 대상)
  undoSignal: { page: number; n: number } | null;
  onPlaceNote: (page: number, x: number, y: number) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [strokes, setStrokes] = useState<InkStroke[] | null>(null);
  const [live, setLive] = useState<InkStroke | null>(null);
  const history = useRef<InkStroke[][]>([]);
  const save = useRef<ReturnType<typeof setTimeout> | null>(null);

  // 보일 때만 불러오기 + 크기 따라가기
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    const io = new IntersectionObserver((es) => {
      if (es.some((e) => e.isIntersecting)) {
        io.disconnect();
        api.getInk(sourceId, page).then((r) => setStrokes(r.strokes), () => setStrokes([]));
      }
    }, { rootMargin: "600px 0px" });
    io.observe(el);
    return () => {
      ro.disconnect();
      io.disconnect();
    };
  }, [sourceId, page]);

  const commit = (next: InkStroke[]) => {
    history.current.push(strokes ?? []);
    setStrokes(next);
    onEdited(page);
    if (save.current) clearTimeout(save.current);
    save.current = setTimeout(() => void api.putInk(sourceId, page, next).catch(() => undefined), 600);
  };

  // 되돌리기 — 부모가 이 쪽을 가리키면 한 단계
  const lastUndo = useRef(0);
  useEffect(() => {
    if (!undoSignal || undoSignal.page !== page || undoSignal.n === lastUndo.current) return;
    lastUndo.current = undoSignal.n;
    const prev = history.current.pop();
    if (prev) {
      setStrokes(prev);
      void api.putInk(sourceId, page, prev).catch(() => undefined);
    }
  }, [undoSignal, page, sourceId]);

  const pos = (e: React.PointerEvent) => {
    const r = host.current!.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, e.pointerType === "pen" ? e.pressure || 0.5 : 0.5] as [number, number, number];
  };
  const drawing = tool === "pen" || tool === "highlighter";
  const onDown = (e: React.PointerEvent) => {
    if (e.pointerType === "pen") sawPen = true;
    if (e.pointerType === "touch" && sawPen) return; // 손가락 = 스크롤
    if (tool === "note") {
      const [x, y] = pos(e);
      onPlaceNote(page, x, y);
      return;
    }
    if (!drawing && tool !== "eraser") return;
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    if (tool === "eraser") {
      const [x, y] = pos(e);
      const kept = (strokes ?? []).filter((s) => !near(s, x, y, 0.012));
      if (kept.length !== (strokes ?? []).length) commit(kept);
      return;
    }
    setLive({ tool: tool as "pen" | "highlighter", color, size: tool === "highlighter" ? 5 : 3, points: [pos(e)] });
  };
  const onMove = (e: React.PointerEvent) => {
    if (e.pointerType === "touch" && sawPen) return;
    if (tool === "eraser" && e.buttons) {
      const [x, y] = pos(e);
      const kept = (strokes ?? []).filter((s) => !near(s, x, y, 0.012));
      if (kept.length !== (strokes ?? []).length) commit(kept);
      return;
    }
    if (!live) return;
    setLive({ ...live, points: [...live.points, pos(e)] });
  };
  const onUp = () => {
    if (!live) return;
    if (live.points.length > 1) commit([...(strokes ?? []), live]);
    setLive(null);
  };

  const paths = useMemo(() => (strokes ?? []).map((s) => ({ s, d: size.w ? pathOf(s, size.w, size.h) : "" })), [strokes, size]);
  const active = tool !== "none";
  return (
    <div
      ref={host}
      className="ink-layer"
      style={{ pointerEvents: active ? "auto" : "none", touchAction: active && !sawPen ? "none" : "pan-y", cursor: tool === "note" ? "copy" : active ? "crosshair" : undefined }}
      onPointerDown={onDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={onUp}
    >
      {size.w > 0 && (
        <svg width={size.w} height={size.h} aria-hidden>
          {paths.map(({ s, d }, i) => (
            <path key={i} d={d} fill={s.color} opacity={s.tool === "highlighter" ? 0.32 : 1}
              style={s.tool === "highlighter" ? { mixBlendMode: "multiply" } : undefined} />
          ))}
          {live && <path d={pathOf(live, size.w, size.h, true)} fill={live.color} opacity={live.tool === "highlighter" ? 0.32 : 1} />}
        </svg>
      )}
    </div>
  );
}

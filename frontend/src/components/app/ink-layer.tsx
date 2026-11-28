"use client";

// 원문 위 필기 — 쪽마다 투명 SVG. 획은 perfect-freehand(MIT)로 압력을 반영해 그린다. 좌표는 쪽 크기 기준 0~1이라
// 확대·축소해도 제자리. 펜(스타일러스)을 한 번이라도 쓰면 그 뒤로 손가락은 스크롤만(손바닥 무시) — GoodNotes·Notability 방식.
// 저장은 그 쪽 획 전체를 잠깐 모았다가 PUT(/ink/{자료}/{쪽}). 보이는 쪽만 불러온다.
// 불러오기에 실패한 쪽은 그리지 못하게 막는다 — 빈 쪽으로 알고 그리면 PUT이 예전 획을 통째로 덮어쓴다(11-16 검토).
// 저장이 실패하면 쪽 위에 알리고 잠시 뒤 다시 보낸다.
import { getStroke } from "perfect-freehand";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { InkStroke } from "@/lib/types";

export type InkTool = "none" | "pen" | "highlighter" | "eraser" | "note";

let sawPen = false; // 이 탭에서 스타일러스를 본 적이 있다 → 손가락은 그리지 않는다
const SAVE_RETRY_MS = 5_000;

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
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [loadNonce, setLoadNonce] = useState(0);
  const penDown = useRef(false);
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
        api.getInk(sourceId, page).then((r) => {
          setStrokes(r.strokes);
          setLoadFailed(false);
        }, () => setLoadFailed(true));
      }
    }, { rootMargin: "600px 0px" });
    io.observe(el);
    return () => {
      ro.disconnect();
      io.disconnect();
    };
  }, [sourceId, page, loadNonce]);

  // 저장 — 실패하면 표시하고 SAVE_RETRY_MS 뒤 그때의 최신 획으로 다시
  const latest = useRef<InkStroke[] | null>(null);
  const putNow = useCallback((next: InkStroke[]) => {
    latest.current = next;
    if (save.current) clearTimeout(save.current);
    save.current = setTimeout(function attempt() {
      const body = latest.current ?? [];
      api.putInk(sourceId, page, body).then(() => setSaveFailed(false), () => {
        setSaveFailed(true);
        save.current = setTimeout(attempt, SAVE_RETRY_MS);
      });
    }, 600);
  }, [sourceId, page]);

  // Apple Pencil·스타일러스 획은 스크롤로 넘기지 않는다. 손가락만 pan-y로 스크롤 — touch-action은 펜에도 적용돼
  // 펜을 한 번 쓴 뒤(pan-y) 세로 획이 스크롤로 끊겼다(11-16 검토). touchType은 iOS Safari, penDown은 그 밖의 브라우저.
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const stop = (e: TouchEvent) => {
      const stylus = Array.from(e.touches).some((x) => (x as Touch & { touchType?: string }).touchType === "stylus");
      if ((stylus || penDown.current) && e.cancelable) e.preventDefault();
    };
    el.addEventListener("touchstart", stop, { passive: false });
    el.addEventListener("touchmove", stop, { passive: false });
    return () => {
      el.removeEventListener("touchstart", stop);
      el.removeEventListener("touchmove", stop);
    };
  }, []);

  const commit = (next: InkStroke[]) => {
    history.current.push(strokes ?? []);
    setStrokes(next);
    onEdited(page);
    putNow(next);
  };

  // 되돌리기 — 부모가 이 쪽을 가리키면 한 단계
  const lastUndo = useRef(0);
  useEffect(() => {
    if (!undoSignal || undoSignal.page !== page || undoSignal.n === lastUndo.current) return;
    lastUndo.current = undoSignal.n;
    const prev = history.current.pop();
    if (prev) {
      setStrokes(prev);
      putNow(prev);
    }
  }, [undoSignal, page, putNow]);

  const pos = (e: React.PointerEvent) => {
    const r = host.current!.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, e.pointerType === "pen" ? e.pressure || 0.5 : 0.5] as [number, number, number];
  };
  const drawing = tool === "pen" || tool === "highlighter";
  // 펜 옆 단추(S Pen·Surface 펜 = buttons 2)나 지우개 끝(buttons 32)을 누른 채면 고른 도구와 상관없이 지우개 — 갤럭시 탭에서 흔히 쓰는 방식(2026-11-17)
  const penErase = (e: React.PointerEvent) => e.pointerType === "pen" && (e.buttons & (2 | 32)) !== 0;
  const eraseAt = (e: React.PointerEvent) => {
    const [x, y] = pos(e);
    const kept = (strokes ?? []).filter((s) => !near(s, x, y, 0.012));
    if (kept.length !== (strokes ?? []).length) commit(kept);
  };
  const onDown = (e: React.PointerEvent) => {
    if (e.pointerType === "pen") {
      sawPen = true;
      penDown.current = true;
    }
    if (e.pointerType === "touch" && sawPen) return; // 손가락 = 스크롤
    if (strokes === null) { // 아직 못 불러온 쪽 — 그리면 예전 획을 덮어쓴다
      if (loadFailed) setLoadNonce((n) => n + 1);
      return;
    }
    const erasing = tool === "eraser" || penErase(e);
    if (tool === "note" && !erasing) {
      const [x, y] = pos(e);
      onPlaceNote(page, x, y);
      return;
    }
    if (!drawing && !erasing) return;
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    if (erasing) return eraseAt(e);
    setLive({ tool: tool as "pen" | "highlighter", color, size: tool === "highlighter" ? 5 : 3, points: [pos(e)] });
  };
  const onMove = (e: React.PointerEvent) => {
    if (e.pointerType === "touch" && sawPen) return;
    if ((tool === "eraser" && e.buttons) || penErase(e)) {
      if (live) setLive(null);   // 그리다가 옆 단추를 누르면 그 획은 버리고 지운다
      return eraseAt(e);
    }
    if (!live) return;
    setLive({ ...live, points: [...live.points, pos(e)] });
  };
  const onUp = () => {
    penDown.current = false;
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
      onContextMenu={(e) => active && e.preventDefault()}   // 펜 옆 단추가 길게 누르기 메뉴를 띄우지 않게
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
      {(loadFailed || saveFailed) && (
        <button type="button" className="ink-status" role="status" disabled={!loadFailed}
          onClick={() => setLoadNonce((n) => n + 1)}>
          {loadFailed ? t("필기를 불러오지 못했어요 — 눌러서 다시") : t("필기 저장 실패 — 다시 보내는 중")}
        </button>
      )}
    </div>
  );
}

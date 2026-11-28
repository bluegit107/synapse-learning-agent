"use client";

// 로비의 노트북 거리(2026-11-28 — 옛 '학습 기지' 도트 마스코트를 대체). 흰 빈 땅에 노트북마다 가게 하나가 서고,
// 공부한 만큼 거리가 채워진다: 자료가 많을수록 층이 높고, 익숙한 카드 비율만큼 창에 불이 켜진다.
// 실제로 도는 일만 움직임으로: 처리 중 자료가 있으면 굴뚝 연기, 녹음 중이면 간판 옆 빨간 불, 복습할 카드가 있으면 우체통 깃발.
// 가게를 누르면 그 노트북으로, 빈 땅(+)을 누르면 새 노트북. 탭이 숨으면 멈추고, 움직임 줄이기면 정지 그림만.
import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { tk, useT } from "@/i18n";
import { notebookTint } from "@/lib/notebook-state";

export type TownLot = {
  id: string;
  name: string;
  docs: number;
  processing: number;
  recording: boolean;
  familiar: number;   // 0~1 — 익숙한 카드 / 전체 카드(측정)
  due: number;        // 지금 복습할 카드
};

// 가게 이름 꼬리 — 노트북 이름으로 고정(같은 노트북은 늘 같은 가게)
const SHOPS = [tk("베이커리"), tk("카페"), tk("서점"), tk("연구소"), tk("공방"), tk("도서관")];
const H = 184;
const GROUND = H - 34;      // 인도 윗선
const MIN_W = 92;
const MAX_W = 132;
const GAP = 22;

function hash(s: string): number {
  let h = 0;
  for (const ch of s) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h;
}

// 캔버스 색 섞기 — color-mix를 캔버스가 못 읽는 브라우저가 있어 직접 섞는다(#rrggbb·rgb() 둘 다)
function rgb(c: string): [number, number, number] {
  const h = c.trim();
  if (h.startsWith("#")) {
    const v = h.length === 4 ? h.slice(1).split("").map((ch) => ch + ch).join("") : h.slice(1, 7);
    return [0, 2, 4].map((i) => parseInt(v.slice(i, i + 2), 16)) as [number, number, number];
  }
  const m = h.match(/\d+(\.\d+)?/g);
  return m && m.length >= 3 ? [Number(m[0]), Number(m[1]), Number(m[2])] : [255, 255, 255];
}
function mix(a: string, b: string, pctA: number): string {
  const [r1, g1, b1] = rgb(a);
  const [r2, g2, b2] = rgb(b);
  const k = pctA / 100;
  return `rgb(${Math.round(r1 * k + r2 * (1 - k))} ${Math.round(g1 * k + g2 * (1 - k))} ${Math.round(b1 * k + b2 * (1 - k))})`;
}

type Box = { x: number; y: number; w: number; h: number; id: string | null };   // id null = 빈 땅

export function NotebookTown({ lots, onNew }: { lots: TownLot[]; onNew: () => void }) {
  const t = useT();
  const router = useRouter();
  const ref = useRef<HTMLCanvasElement>(null);
  const data = useRef({ lots, shops: SHOPS.map((s) => t(s)) });
  const boxes = useRef<Box[]>([]);
  const hover = useRef<string | null | undefined>(undefined);   // undefined = 아무것도 아님, null = 빈 땅
  useEffect(() => {
    data.current = { lots, shops: SHOPS.map((s) => t(s)) };
  }, [lots, t]);

  useEffect(() => {
    const c = ref.current;
    const x = c?.getContext("2d");
    if (!c || !x) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let W = 0;
    const fit = () => {
      const dpr = window.devicePixelRatio || 1;
      W = c.clientWidth;
      c.width = Math.floor(W * dpr);
      c.height = Math.floor(H * dpr);
      x.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(c);
    const walkers = Array.from({ length: 4 }, (_, i) => ({ x: 40 + i * 170, v: (i % 2 ? -1 : 1) * (0.25 + i * 0.05), tone: i }));
    let colors = { ink: "#1F1F1F", muted: "#5E5E5E", line: "#E3E3E3", ground: "#F0F2F5", surface: "#FFFFFF", accent: "#B4322C", dark: false };
    const readColors = () => {
      const cs = getComputedStyle(document.documentElement);
      const v = (n: string, d: string) => cs.getPropertyValue(n).trim() || d;
      colors = {
        ink: v("--syn-text", colors.ink), muted: v("--syn-text-muted", colors.muted), line: v("--syn-border", colors.line),
        ground: v("--syn-well", colors.ground), surface: v("--syn-surface", colors.surface), accent: v("--syn-action", colors.accent),
        dark: document.documentElement.dataset.theme === "dark",
      };
    };
    readColors();
    const font = getComputedStyle(document.body).fontFamily;
    let f = 0;
    let raf = 0;

    const roundRect = (rx: number, ry: number, rw: number, rh: number, r: number) => {
      x.beginPath();
      x.roundRect(rx, ry, rw, rh, r);
    };
    const tree = (tx: number) => {
      x.fillStyle = colors.dark ? "#3D5A47" : "#CFE6D6";
      x.beginPath();
      x.arc(tx, GROUND - 22, 11, 0, Math.PI * 2);
      x.fill();
      x.fillStyle = colors.dark ? "#5C4A3A" : "#B89C82";
      x.fillRect(tx - 1.5, GROUND - 13, 3, 13);
    };

    const building = (l: TownLot, bx: number, w: number, lift: number) => {
      const tint = notebookTint(l.name);
      const h0 = hash(l.name);
      const floors = Math.min(5, 1 + Math.ceil(l.docs / 2));
      const bh = 44 + floors * 15;   // 1층(간판·문·차양) 44px 위로 층마다 15px
      const top = GROUND - bh - lift;
      const kind = (h0 >>> 5) % 3;   // 0 차양 가게 · 1 박공지붕 · 2 빌딩(가게 이름과 다른 비트로 — 같이 바뀌지 않게)
      // 몸통 — 노트북 색을 옅게
      x.fillStyle = mix(tint, colors.surface, colors.dark ? 38 : 16);
      roundRect(bx, top, w, bh, 4);
      x.fill();
      x.strokeStyle = mix(tint, colors.surface, 45);
      x.lineWidth = 1;
      x.stroke();
      // 지붕
      x.fillStyle = tint;
      if (kind === 1) {
        x.beginPath();
        x.moveTo(bx - 4, top + 2);
        x.lineTo(bx + w / 2, top - 18);
        x.lineTo(bx + w + 4, top + 2);
        x.closePath();
        x.fill();
      } else if (kind === 2) {
        x.fillRect(bx + w / 2 - 1, top - 14, 2, 14);
        x.beginPath();
        x.arc(bx + w / 2, top - 15, 2.5, 0, Math.PI * 2);
        x.fill();
      }
      // 굴뚝·연기(처리 중)
      if (l.processing > 0) {
        const cx = bx + w - 18;
        x.fillStyle = mix(tint, colors.ink, 70);
        x.fillRect(cx, top - (kind === 1 ? 12 : 10), 8, 12);
        for (let k = 0; k < 3; k++) {
          const p = reduce ? k * 0.33 : ((f / 90 + k / 3) % 1);
          x.fillStyle = colors.dark ? `rgba(200,200,200,${0.5 * (1 - p)})` : `rgba(140,140,140,${0.45 * (1 - p)})`;
          x.beginPath();
          x.arc(cx + 4 + Math.sin(p * 6 + k) * 4, top - 14 - p * 30, 3 + p * 5, 0, Math.PI * 2);
          x.fill();
        }
      }
      // 창 — 익숙한 비율만큼 불이 켜진다(위층부터 차례로가 아니라 고르게 흩어서)
      const cols = w > 110 ? 3 : 2;
      const total = floors * cols;
      const lit = Math.round(total * Math.max(0, Math.min(1, l.familiar)));
      const order = Array.from({ length: total }, (_, i) => i).sort((a, b) => ((a * 7 + h0) % 11) - ((b * 7 + h0) % 11));
      const on = new Set(order.slice(0, lit));
      const ww = 12;
      const gapX = (w - cols * ww) / (cols + 1);
      for (let fl = 0; fl < floors; fl++) {
        for (let k = 0; k < cols; k++) {
          const i = fl * cols + k;
          x.fillStyle = on.has(i) ? (colors.dark ? "#E8C766" : "#FFD978") : (colors.dark ? "#2E3236" : "#E6ECF2");
          roundRect(bx + gapX + k * (ww + gapX), top + 8 + fl * 15, ww, 10, 2);
          x.fill();
        }
      }
      // 1층: 차양·간판·문
      const groundTop = GROUND - 30 - lift;
      if (kind === 0) {
        for (let s = 0; s < 6; s++) {
          x.fillStyle = s % 2 ? colors.surface : tint;
          x.fillRect(bx + (w / 6) * s, groundTop - 8, w / 6 + 0.5, 7);
        }
      }
      x.fillStyle = tint;
      x.fillRect(bx + w / 2 - 8, GROUND - 18 - lift, 16, 18);
      // 간판
      const label = `${l.name} ${data.current.shops[(h0 >>> 11) % data.current.shops.length]}`;
      x.font = `600 11px ${font}`;
      let text = label;
      while (x.measureText(text).width > w - 10 && text.length > 2) text = `${text.slice(0, -2)}…`;
      const tw = x.measureText(text).width + 10;
      x.fillStyle = colors.surface;
      roundRect(bx + (w - tw) / 2, groundTop - 1, tw, 15, 3);
      x.fill();
      x.strokeStyle = tint;
      x.stroke();
      x.fillStyle = colors.ink;
      x.fillText(text, bx + (w - tw) / 2 + 5, groundTop + 10);
      // 녹음 중 — 간판 옆 빨간 불
      if (l.recording && (reduce || (f >> 5) % 2 === 0)) {
        x.fillStyle = "#E53935";
        x.beginPath();
        x.arc(bx + (w + tw) / 2 + 6, groundTop + 6, 3.5, 0, Math.PI * 2);
        x.fill();
      }
      // 우체통 — 복습할 카드가 있으면 깃발을 올린다
      const mx = bx + w + 4;
      x.fillStyle = colors.dark ? "#5F6368" : "#9AA0A6";
      x.fillRect(mx + 2, GROUND - 12, 2, 12);
      x.fillStyle = colors.dark ? "#80868B" : "#5F6368";
      roundRect(mx - 2, GROUND - 20, 10, 8, 2);
      x.fill();
      if (l.due > 0) {
        x.fillStyle = "#E53935";
        x.fillRect(mx + 8, GROUND - 26, 2, 8);
        x.fillRect(mx + 8, GROUND - 26, 6, 4);
      }
    };

    const draw = () => {
      if (f % 60 === 0) readColors();
      const { lots: ls } = data.current;
      x.clearRect(0, 0, W, H);
      // 땅 — 인도와 길
      x.fillStyle = colors.ground;
      x.fillRect(0, GROUND, W, H - GROUND);
      x.strokeStyle = colors.line;
      x.lineWidth = 1;
      x.beginPath();
      x.moveTo(0, GROUND + 0.5);
      x.lineTo(W, GROUND + 0.5);
      x.stroke();
      x.setLineDash([10, 10]);
      x.beginPath();
      x.moveTo(0, H - 12.5);
      x.lineTo(W, H - 12.5);
      x.stroke();
      x.setLineDash([]);

      const w = Math.max(MIN_W, Math.min(MAX_W, (W - GAP * 2) / Math.max(ls.length + 1, 4) - GAP));
      const fits = Math.max(1, Math.floor((W - GAP) / (w + GAP)));
      const shown = ls.slice(0, Math.max(0, fits - 1));
      const lots = shown.length + 1;   // 마지막 한 칸은 빈 땅(+)
      const startX = (W - lots * w - (lots - 1) * GAP) / 2;
      const bxs: Box[] = [];
      shown.forEach((l, i) => {
        const bx = startX + i * (w + GAP);
        if (i > 0 && hash(l.name) % 2 === 0) tree(bx - GAP / 2);
        const lift = hover.current === l.id ? 2 : 0;
        building(l, bx, w, lift);
        bxs.push({ x: bx, y: 0, w, h: GROUND, id: l.id });
      });
      // 빈 땅 — 새 노트북
      const ex = startX + shown.length * (w + GAP);
      x.strokeStyle = hover.current === null ? colors.accent : colors.line;
      x.setLineDash([5, 5]);
      roundRect(ex, GROUND - 54, w, 50, 6);
      x.stroke();
      x.setLineDash([]);
      x.fillStyle = hover.current === null ? colors.accent : colors.muted;
      x.font = `500 12px ${font}`;
      const more = ls.length - shown.length;
      const plus = more > 0 ? `+${more}` : "+";
      x.fillText(plus, ex + w / 2 - x.measureText(plus).width / 2, GROUND - 25);
      bxs.push({ x: ex, y: GROUND - 54, w, h: 54, id: null });
      boxes.current = bxs;

      // 지나가는 사람들
      walkers.forEach((p) => {
        if (!reduce) {
          p.x += p.v;
          if (p.x < -10) p.x = W + 10;
          if (p.x > W + 10) p.x = -10;
        }
        const y = GROUND + 10;
        const step = reduce ? 0 : Math.sin((f + p.tone * 13) / 6) * 1.5;
        x.fillStyle = colors.dark ? ["#9AA0A6", "#C58AF9", "#81C995", "#FDD663"][p.tone] : ["#5F6368", "#8E63CE", "#3E9A5B", "#D4A017"][p.tone];
        x.beginPath();
        x.arc(p.x, y - 9, 3, 0, Math.PI * 2);
        x.fill();
        x.fillRect(p.x - 2.5, y - 6, 5, 7);
        x.fillRect(p.x - 2 + step, y + 1, 1.5, 4);
        x.fillRect(p.x + 0.5 - step, y + 1, 1.5, 4);
      });
      f++;
    };
    let last = 0;
    const loop = (now: number) => {
      // 30fps면 충분 — 로비에 늘 떠 있으니 배터리를 아낀다
      if (!document.hidden && now - last > 32) {
        draw();
        last = now;
      }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, []);

  const hit = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - r.left;
    const py = e.clientY - r.top;
    return boxes.current.find((b) => px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h);
  };
  return (
    <canvas ref={ref} aria-hidden className="block w-full" style={{ height: H }}
      onMouseMove={(e) => {
        const b = hit(e);
        hover.current = b ? b.id : undefined;
        e.currentTarget.style.cursor = b ? "pointer" : "default";
        e.currentTarget.title = b ? (b.id ? (data.current.lots.find((l) => l.id === b.id)?.name ?? "") : t("새 노트북 만들기")) : "";
      }}
      onMouseLeave={() => (hover.current = undefined)}
      onClick={(e) => {
        const b = hit(e);
        if (!b) return;
        if (b.id) router.push(`/n/${b.id}`);
        else onNew();
      }} />
  );
}

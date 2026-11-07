"use client";

// 로비의 학습 기지 — 작은 픽셀 마스코트들이 돌아다니고, 실제로 도는 일(처리 중 문서·녹음)만큼 책상에 앉아 일한다.
// 지금 캐릭터는 임시 도트(우리 디자인으로 바꿀 예정). 엔진 없이 Canvas 2D — pixel-agents(MIT)처럼 일의 상태를 움직임에 잇는다.
// 탭이 숨으면 멈추고, 움직임 줄이기 설정이면 서 있기만 한다.
import { useEffect, useRef } from "react";

const S = 4; // 도트 한 칸 = 4px
const PAL = ["#7F77DD", "#1D9E75", "#D85A30", "#D4537E", "#378ADD", "#BA7517"];
const SPRITE = ["..XXXX..", ".XXXXXX.", "XXOXXOXX", "XXXXXXXX", ".XXXXXX.", "..X..X.."];

type Mascot = { x: number; y: number; tx: number; ty: number; col: string; desk: number | null; phase: number };

export function StudyBase({ desks, working }: { desks: string[]; working: number }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const state = useRef<{ desks: string[]; working: number }>({ desks, working });
  useEffect(() => {
    state.current = { desks, working };
  }, [desks, working]);

  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    const x = c.getContext("2d");
    if (!x) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let W = 0;
    let H = 0;
    const fit = () => {
      const dpr = window.devicePixelRatio || 1;
      c.width = Math.floor(c.clientWidth * dpr);
      c.height = Math.floor(c.clientHeight * dpr);
      x.setTransform(dpr, 0, 0, dpr, 0, 0);
      x.imageSmoothingEnabled = false;
      W = Math.floor(c.clientWidth / S);
      H = Math.floor(c.clientHeight / S);
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(c);
    const ms: Mascot[] = PAL.map((col, i) => ({
      x: 10 + i * 18, y: H - 14 - (i % 2) * 5, tx: 10 + Math.random() * (W - 20), ty: H * 0.55 + Math.random() * H * 0.3,
      col, desk: null, phase: Math.random() * 60,
    }));
    const px = (a: number, b: number, w: number, h: number, f: string) => {
      x.fillStyle = f;
      x.fillRect(a * S, b * S, w * S, h * S);
    };
    const deskPos = (i: number, n: number) => ({ x: Math.round(((i + 1) * W) / (n + 1)) - 7, y: Math.round(H * 0.28) });
    let f = 0;
    let raf = 0;
    const draw = () => {
      const { desks: names, working: busy } = state.current;
      const dark = document.documentElement.dataset.theme === "dark";
      x.clearRect(0, 0, c.width, c.height);
      for (let i = 0; i < W; i++)
        for (let j = 0; j < H; j++) px(i, j, 1, 1, (i + j) % 2 ? (dark ? "#2a2826" : "#F4F2EE") : (dark ? "#262422" : "#EFEDE8"));
      px(0, 0, W, 5, dark ? "#34312d" : "#E3E0DA");
      const shown = names.slice(0, 4);
      shown.forEach((n, i) => {
        const d = deskPos(i, shown.length);
        px(d.x, d.y, 14, 4, dark ? "#5F5E5A" : "#B4B2A9");
        px(d.x + 3, d.y - 3, 6, 3, "#444441");
        px(d.x + 4, d.y - 2, 4, 1, (f >> 3) % 2 && i < busy ? "#9FE1CB" : "#5DCAA5");
        x.font = `11px ${getComputedStyle(document.body).fontFamily}`;
        x.fillStyle = dark ? "#B5B0A8" : "#5F5E5A";
        x.fillText(n.length > 8 ? `${n.slice(0, 8)}…` : n, d.x * S, (d.y + 7) * S);
      });
      ms.forEach((m, i) => {
        m.desk = i < Math.min(busy, shown.length) ? i : null;
        if (m.desk !== null) {
          const d = deskPos(m.desk, shown.length);
          m.tx = d.x + 5;
          m.ty = d.y + 5;
        }
        const dx = m.tx - m.x;
        const dy = m.ty - m.y;
        const dist = Math.hypot(dx, dy);
        if (!reduce) {
          if (dist > 0.6) {
            m.x += (dx / dist) * 0.3;
            m.y += (dy / dist) * 0.3;
          } else if (m.desk === null && Math.random() < 0.015) {
            m.tx = 6 + Math.random() * (W - 12);
            m.ty = H * 0.5 + Math.random() * (H * 0.4);
          }
        }
        const bob = dist > 0.6 && !reduce ? (((f + m.phase) >> 2) % 2) * 0.5 : 0;
        SPRITE.forEach((row, j) =>
          [...row].forEach((ch, k) => {
            if (ch !== ".") px(Math.round(m.x) + k / 2, Math.round(m.y) + j / 2 - bob, 0.5, 0.5, ch === "O" ? "#FFFFFF" : m.col);
          }),
        );
        if (m.desk !== null && dist <= 0.6 && ((f + m.phase) >> 4) % 3 === 0) {
          x.fillStyle = dark ? "#45413C" : "#FFFFFF";
          x.fillRect(m.x * S - 4, m.y * S - 20, 30, 13);
          x.fillStyle = dark ? "#ECE9E3" : "#444441";
          x.font = "10px sans-serif";
          x.fillText("···", m.x * S + 5, m.y * S - 10);
        }
      });
      f++;
    };
    const loop = () => {
      if (!document.hidden) draw();
      raf = requestAnimationFrame(loop);
    };
    loop();
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, []);

  return <canvas ref={ref} aria-hidden className="block h-44 w-full [image-rendering:pixelated]" />;
}

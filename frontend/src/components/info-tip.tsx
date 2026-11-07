"use client";

// ⓘ 정보 단추 — 기능 설명·범례처럼 "알면 좋은" 문구는 화면에 늘어놓지 않고 여기에 넣는다(2026-10-07 사용자 피드백).
// 올리거나(hover)·초점을 두거나·누르면 말풍선이 뜬다. 말풍선은 body에 띄워(portal) 스크롤 칸·overflow에 잘리지 않고,
// 화면 가장자리에서는 안쪽으로 밀린다. 열고 닫힐 때 같은 애니메이션(usePresence).
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { usePresence } from "@/lib/presence";

const GAP = 8;
const EDGE = 12;
const WIDTH = 280;

export function InfoTip({ children, label, size = 15 }: { children: ReactNode; label?: string; size?: number }) {
  const t = useT();
  const id = useId();
  const btn = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false); // 눌러서 연 것은 마우스가 떠나도 남는다
  const [pos, setPos] = useState<{ top: number; left: number; above: boolean } | null>(null);
  const pop = usePresence(open, 140);
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const place = useCallback(() => {
    const r = btn.current?.getBoundingClientRect();
    if (!r) return;
    const width = Math.min(WIDTH, window.innerWidth - EDGE * 2);
    const left = Math.min(Math.max(EDGE, r.left + r.width / 2 - width / 2), window.innerWidth - EDGE - width);
    const above = r.bottom + 160 > window.innerHeight && r.top > 180;
    setPos({ top: above ? r.top - GAP : r.bottom + GAP, left, above });
  }, []);

  useLayoutEffect(() => {
    if (open) place();
  }, [open, place]);

  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent && e.key !== "Escape") return;
      if (e instanceof PointerEvent && btn.current?.contains(e.target as Node)) return;
      setOpen(false);
      setPinned(false);
    };
    const reflow = () => place();
    window.addEventListener("keydown", close);
    window.addEventListener("pointerdown", close);
    window.addEventListener("resize", reflow);
    window.addEventListener("scroll", reflow, true);
    return () => {
      window.removeEventListener("keydown", close);
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("resize", reflow);
      window.removeEventListener("scroll", reflow, true);
    };
  }, [open, place]);

  const hover = (on: boolean) => {
    if (hoverTimer.current) clearTimeout(hoverTimer.current);
    if (pinned) return;
    hoverTimer.current = setTimeout(() => setOpen(on), on ? 120 : 80);
  };

  return (
    <>
      <button
        ref={btn}
        type="button"
        className={`info-tip${open ? " on" : ""}`}
        aria-label={label ?? t("도움말")}
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        onClick={() => {
          setPinned(!pinned || !open);
          setOpen(!(pinned && open));
        }}
        onMouseEnter={() => hover(true)}
        onMouseLeave={() => hover(false)}
        onFocus={() => setOpen(true)}
        onBlur={() => !pinned && setOpen(false)}
      >
        <Icon name="info" size={size} />
      </button>
      {pop.mounted &&
        pos &&
        createPortal(
          <div
            id={id}
            role="tooltip"
            className={`info-pop${pos.above ? " above" : ""}${pop.closing ? " is-closing" : ""}`}
            style={{ top: pos.top, left: pos.left, width: Math.min(WIDTH, window.innerWidth - EDGE * 2) }}
          >
            {children}
          </div>,
          document.body,
        )}
    </>
  );
}

"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { usePresence } from "@/lib/presence";

// 뉴모픽 드롭다운. 기본 <select>는 펼친 목록을 운영체제가 그려서 디자인이 적용되지 않는다 —
// 브라우저마다 같은 모양이 나오도록 버튼 + 목록(listbox)으로 직접 그린다.
// 접근성: WAI-ARIA "select-only combobox" 패턴 — ↑↓ 이동, Home/End, Enter/Space 선택, Esc 닫기, 글자 입력으로 찾기.

export interface SelectOption {
  value: string;
  label: string;
}

interface Props {
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  ariaLabel: string;
  className?: string;
}

export function Select({ value, options, onChange, ariaLabel, className }: Props) {
  const [open, setOpen] = useState(false);
  const list = usePresence(open, 160); // 닫힐 때도 접히며 사라진다
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const id = useId();
  const selectedIndex = Math.max(0, options.findIndex((o) => o.value === value));
  const current = options[selectedIndex];

  // 바깥을 누르면 닫는다
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", onDown);
    return () => window.removeEventListener("pointerdown", onDown);
  }, [open]);

  // 열릴 때 선택된 항목이 보이게
  useEffect(() => {
    if (open) listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [open, active]);

  function openList() {
    setActive(selectedIndex);
    setOpen(true);
  }

  function choose(i: number) {
    const o = options[i];
    if (o) onChange(o.value);
    setOpen(false);
  }

  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    const last = options.length - 1;
    const move = (i: number) => {
      e.preventDefault();
      if (!open) openList();
      setActive(Math.min(last, Math.max(0, i)));
    };
    switch (e.key) {
      case "ArrowDown": return move(open ? active + 1 : selectedIndex);
      case "ArrowUp": return move(open ? active - 1 : selectedIndex);
      case "Home": return move(0);
      case "End": return move(last);
      case "Escape": if (open) { e.preventDefault(); setOpen(false); } return;
      case "Tab": setOpen(false); return;
      case "Enter":
      case " ":
        e.preventDefault();
        if (open) choose(active);
        else openList();
        return;
    }
    if (e.key.length === 1 && !e.metaKey && !e.ctrlKey) {   // 글자 입력으로 찾기(0.6초 안의 연속 입력은 이어 붙인다)
      const now = Date.now();
      typed.current = { text: (now - typed.current.at < 600 ? typed.current.text : "") + e.key.toLowerCase(), at: now };
      const hit = options.findIndex((o) => o.label.toLowerCase().startsWith(typed.current.text));
      if (hit >= 0) move(hit);
    }
  }

  return (
    <div className={`syn-select${open ? " open" : ""}${className ? ` ${className}` : ""}`} ref={rootRef}>
      <button
        type="button"
        role="combobox"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-activedescendant={open ? `${id}-opt-${active}` : undefined}
        className="syn-select-button"
        onClick={() => (open ? setOpen(false) : openList())}
        onKeyDown={onKeyDown}
      >
        <span className="syn-select-value">{current?.label ?? ""}</span>
        <span className="syn-select-chevron" aria-hidden />
      </button>
      {list.mounted && (
        <ul className={`syn-select-list${list.closing ? " is-closing" : ""}`} role="listbox" id={`${id}-list`} aria-label={ariaLabel} ref={listRef}>
          {options.map((o, i) => (
            <li
              key={o.value}
              id={`${id}-opt-${i}`}
              data-index={i}
              role="option"
              aria-selected={o.value === value}
              className={i === active ? "active" : undefined}
              onPointerEnter={() => setActive(i)}
              onClick={() => choose(i)}
            >
              {o.label}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

"use client";

// 화면 밝기(2026-10-25) — 자동(시스템) · 밝게 · 어둡게. 고른 값은 이 브라우저에만 기억한다(localStorage).
// <html data-theme="dark">가 다크 토큰(styles/brand.css·tokens.css)을 켠다. 첫 그림 전에 app/layout.tsx의 THEME_BOOT가 같은 일을 한다.
import { useEffect, useState, useSyncExternalStore } from "react";

export type ThemePref = "system" | "light" | "dark";
export const THEME_KEY = "synapse.theme";

/** 첫 그림 전에 실행되는 한 줄 — 깜빡임 없이 다크를 켠다(app/layout.tsx <head>) */
export const THEME_BOOT = `try{var p=localStorage.getItem("${THEME_KEY}");var d=p==="dark"||((!p||p==="system")&&matchMedia("(prefers-color-scheme: dark)").matches);if(d)document.documentElement.dataset.theme="dark"}catch(e){}`;

function readPref(): ThemePref {
  try {
    const p = localStorage.getItem(THEME_KEY);
    if (p === "light" || p === "dark" || p === "system") return p;
  } catch {
    // 저장소가 막혀 있으면 시스템을 따른다
  }
  return "system";
}

function apply(pref: ThemePref) {
  const dark = pref === "dark" || (pref === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  if (dark) document.documentElement.dataset.theme = "dark";
  else delete document.documentElement.dataset.theme;
}

// 화면 어디서 바꿔도(위 막대 토글·설정 화면) 같은 값을 보도록 모듈 하나가 값을 들고 구독자에게 알린다
const listeners = new Set<() => void>();
let current: ThemePref | null = null;

function subscribe(fn: () => void) {
  listeners.add(fn);
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  const onSystem = () => { if (snapshot() === "system") apply("system"); };
  mq.addEventListener("change", onSystem);
  // 다른 탭에서 바꾼 것도 따라간다
  const onStorage = (e: StorageEvent) => {
    if (e.key !== THEME_KEY) return;
    current = readPref();
    apply(current);
    fn();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(fn);
    mq.removeEventListener("change", onSystem);
    window.removeEventListener("storage", onStorage);
  };
}

function snapshot(): ThemePref {
  if (current === null) current = readPref();
  return current;
}

export function setThemePref(p: ThemePref) {
  current = p;
  apply(p);
  try {
    localStorage.setItem(THEME_KEY, p);
  } catch {
    // 기억하지 못해도 지금 화면은 바뀐다
  }
  listeners.forEach((fn) => fn());
}

export function useTheme(): [ThemePref, (p: ThemePref) => void] {
  const pref = useSyncExternalStore(subscribe, snapshot, () => "system" as ThemePref);
  return [pref, setThemePref];
}

/** 지금 실제로 어두운지(자동이면 시스템 설정을 따른 결과) — 위 막대 토글 아이콘용 */
export function useIsDark(): boolean {
  const [pref] = useTheme();
  const [systemDark, setSystemDark] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    setSystemDark(mq.matches);
    const on = () => setSystemDark(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return pref === "dark" || (pref === "system" && systemDark);
}

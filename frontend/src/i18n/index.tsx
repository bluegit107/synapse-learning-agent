"use client";

// 화면 언어. 한국어 원문이 곧 키다: t("할 일") → ko면 그대로, en이면 사전(i18n/en/*)의 번역.
// 사전에 없으면 한국어로 보인다(빈 칸이 되지 않는다) — 개발 중엔 콘솔에 한 번 알린다. `npm run i18n:check`가 빠진 키를 찾는다.
// 규칙: t()의 첫 인자는 큰따옴표 문자열 그대로(템플릿·변수 금지 — 검사 스크립트가 읽어야 한다). 바뀌는 값은 {이름}으로:
//   t("{n}장 완료", { n: 3 })
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { EN } from "./en";

export type Locale = "ko" | "en";
export type Vars = Record<string, string | number>;
const KEY = "synapse.locale";

const warned = new Set<string>();

// 같은 한국어가 영어에서는 자리마다 다를 때 키 뒤에 "@@맥락"을 붙인다 — 한국어 화면에는 앞부분만 보인다.
//   t("할 일@@status") → ko "할 일" · en "To do"   (탭 이름 "할 일"은 그대로 "Tasks")
export function translate(locale: Locale, src: string, vars?: Vars): string {
  const at = src.indexOf("@@");
  let out = at === -1 ? src : src.slice(0, at);
  if (locale === "en") {
    const hit = EN[src] ?? (at === -1 ? undefined : EN[src.slice(0, at)]);
    if (hit !== undefined) out = hit;
    else if (process.env.NODE_ENV === "development" && !warned.has(src)) {
      warned.add(src);
      console.warn(`[i18n] en 번역 없음: ${JSON.stringify(src)}`);
    }
  }
  if (vars) out = out.replace(/\{(\w+)\}/g, (all, k: string) => (k in vars ? String(vars[k]) : all));
  return out;
}

export type T = (src: string, vars?: Vars) => string;

// 번역 키 표시(아무것도 하지 않는다): 모듈 맨 위 상수(상태 이름표 등)에 한국어를 둘 때 감싼다 — 그리기 직전에 t(상수)로 번역한다.
// 검사 스크립트가 tk("…")도 키로 센다.  예) const LABEL = { weak: tk("취약") };  …  t(LABEL[s])
export const tk = (src: string) => src;

interface I18nState {
  locale: Locale;
  setLocale: (l: Locale) => void;
  t: T;
}

const Ctx = createContext<I18nState>({ locale: "ko", setLocale: () => {}, t: (s, v) => translate("ko", s, v) });

function initialLocale(): Locale {
  try {
    const saved = localStorage.getItem(KEY);
    if (saved === "ko" || saved === "en") return saved;
  } catch {
    // 저장소가 막혀 있으면 브라우저 언어로
  }
  return navigator.language?.toLowerCase().startsWith("ko") ? "ko" : "en";
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const [locale, setLocaleState] = useState<Locale>("ko");

  // 로그인 전: 이 브라우저에 저장한 값 → 브라우저 언어. 로그인 뒤: 계정에 저장한 값(기기를 바꿔도 따라간다)
  useEffect(() => {
    setLocaleState(initialLocale());
  }, []);
  useEffect(() => {
    if (user?.locale) setLocaleState(user.locale);
  }, [user?.locale]);
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  const setLocale = useCallback(
    (l: Locale) => {
      setLocaleState(l);
      try {
        localStorage.setItem(KEY, l);
      } catch {
        // 무시
      }
      if (user) void api.updateSettings({ locale: l }).catch(() => {});
    },
    [user],
  );

  const t = useCallback<T>((src, vars) => translate(locale, src, vars), [locale]);
  const value = useMemo(() => ({ locale, setLocale, t }), [locale, setLocale, t]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useI18n = () => useContext(Ctx);
export const useT = () => useContext(Ctx).t;

"use client";

import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useT } from "@/i18n";
import { api } from "./api";
import { needsAccess, useAuth } from "./auth-context";
import { mapHref } from "./reader-link";
import type { SourceDocumentOut } from "./types";

// 처리 완료 알림("완료 시 토스트 + 배지"). 처리 중인 문서가 있을 때만 목록을 5초마다 본다 —
// 상태가 처리 중 → 완료·확인 대기·실패로 바뀌면 어느 화면에 있든 토스트를 띄운다.
const ACTIVE = new Set(["pending", "indexing"]);
const POLL_MS = 5000;

// 문구는 그릴 때 만든다 — 토스트가 떠 있는 동안 화면 언어를 바꿔도 따라간다
interface Toast {
  id: string;
  kind: "ready" | "awaiting_confirmation" | "failed";
  name: string;
  href: string;
  docId?: string;
  nb?: string | null;      // 그 자료의 노트북 — 이미 그 노트북에 있으면 페이지를 옮기지 않고 탭만 연다
  open?: "learn" | "doc";
}

interface ProcessingState {
  processing: number; // 처리 중 문서 수 — 내비 배지
  refresh: () => void; // 업로드 직후처럼 "지금 다시 보라"
}

const Ctx = createContext<ProcessingState>({ processing: 0, refresh: () => {} });

export function ProcessingProvider({ children }: { children: ReactNode }) {
  const t = useT();
  const { user } = useAuth();
  const [processing, setProcessing] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const last = useRef<Map<string, string> | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const checkRef = useRef<() => void>(() => {});

  const check = useCallback(async () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    let docs: SourceDocumentOut[];
    try {
      docs = await api.listDocuments();
    } catch {
      return;
    }
    const prev = last.current;
    const next = new Map(docs.map((d) => [d.id, d.status]));
    if (prev) {
      const fresh: Toast[] = [];
      for (const d of docs) {
        const before = prev.get(d.id);
        if (!before || !ACTIVE.has(before) || ACTIVE.has(d.status)) continue;
        const name = d.filename.replace(/\.[^.]+$/, "");
        // 노트북에 든 자료면 노트북으로(학습 지도 · 자료 처리 탭), 노트북 밖 자료만 옛 화면으로(2026-11-01)
        const nb = d.collection_id;
        const to = (open: "learn" | "doc", legacy: string) => (nb ? { href: `/n/${nb}?doc=${d.id}&open=${open}`, nb, open } : { href: legacy });
        if (d.status === "ready") fresh.push({ id: d.id + d.status, kind: "ready", name, docId: d.id, ...to("learn", mapHref(d.id)) }); // 첫 결과 = 이 문서의 학습 지도
        else if (d.status === "awaiting_confirmation")
          fresh.push({ id: d.id + d.status, kind: "awaiting_confirmation", name, docId: d.id, ...to("doc", `/documents/${d.id}`) });
        else if (d.status === "failed") fresh.push({ id: d.id + d.status, kind: "failed", name, docId: d.id, ...to("doc", `/documents/${d.id}`) });
      }
      if (fresh.length) setToasts((all) => [...all, ...fresh].slice(-3));
    }
    last.current = next;
    const active = docs.filter((d) => ACTIVE.has(d.status)).length;
    setProcessing(active);
    if (active > 0) timer.current = setTimeout(() => checkRef.current(), POLL_MS);
  }, []);

  useEffect(() => {
    checkRef.current = check;
  }, [check]);

  useEffect(() => {
    // 이용 코드가 없는 계정은 문서 목록을 부를 수 없다(403) — 로그인 전과 같이 조용히 둔다
    if (!user || needsAccess(user)) {
      last.current = null;
      setProcessing(0);
      return;
    }
    check();
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [user, check]);

  // 토스트는 8초 뒤 사라진다
  useEffect(() => {
    if (!toasts.length) return;
    const timeout = setTimeout(() => setToasts((all) => all.slice(1)), 8000);
    return () => clearTimeout(timeout);
  }, [toasts]);

  return (
    <Ctx.Provider value={{ processing, refresh: check }}>
      {children}
      {toasts.length > 0 && (
        <div className="toast-stack" role="status" aria-live="polite">
          {toasts.map((toast) => (
            <div key={toast.id} className="toast">
              <span>
                {toast.kind === "ready"
                  ? t("‘{name}’ 처리가 끝났습니다", { name: toast.name })
                  : toast.kind === "awaiting_confirmation"
                    ? t("‘{name}’ 목차 확인 완료 — 예상 비용을 보고 계속하세요", { name: toast.name })
                    : t("‘{name}’ 처리에 실패했습니다", { name: toast.name })}
              </span>
              <Link href={toast.href} onClick={(e) => {
                setToasts((all) => all.filter((x) => x.id !== toast.id));
                if (toast.nb && window.location.pathname === `/n/${toast.nb}`) {
                  e.preventDefault();
                  window.dispatchEvent(new CustomEvent("synapse:nb-open", { detail: { notebookId: toast.nb, docId: toast.docId, open: toast.open } }));
                }
              }}>
                {toast.kind === "ready" ? t("학습 지도 보기") : toast.kind === "awaiting_confirmation" ? t("확인하기") : t("이유 보기")}
              </Link>
              <button type="button" aria-label={t("닫기")} onClick={() => setToasts((all) => all.filter((x) => x.id !== toast.id))}>
                ×
              </button>
            </div>
          ))}
        </div>
      )}
    </Ctx.Provider>
  );
}

export const useProcessing = () => useContext(Ctx);

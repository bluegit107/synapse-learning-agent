"use client";

// 원문·개념을 열고 카드 복습을 시작하는 길 하나(2026-11-17). 노트북이 NotebookNavProvider로 자기 탭 여는 함수를 주고,
// 노트북 밖(옛 화면)에서는 /open(그 자료의 노트북으로)·/review로 간다. 화면마다 따로 주소를 만들던 것이 옛 화면으로 새던 원인이었다.
import { useRouter } from "next/navigation";
import { createContext, useContext, useMemo, type ReactNode } from "react";
import { conceptHref, readerHref } from "./reader-link";
import { stashSession } from "./review-session";

export type NotebookNav = {
  openSource: (sourceId: string, page: number | null) => void;
  openConcept: (entityId: string) => void;
  startCards: (cardIds: string[], label: string) => void;
};

const Ctx = createContext<NotebookNav | null>(null);

export function NotebookNavProvider({ value, children }: { value: NotebookNav; children: ReactNode }) {
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useNotebookNav(): NotebookNav {
  const inNotebook = useContext(Ctx);
  const router = useRouter();
  return useMemo(() => inNotebook ?? {
    openSource: (sourceId, page) => router.push(readerHref(sourceId, page)),
    openConcept: (entityId) => router.push(conceptHref(entityId)),
    startCards: (cardIds, label) => {
      stashSession({ source: "scoped", label, card_ids: cardIds });
      router.push("/review");
    },
  }, [inNotebook, router]);
}

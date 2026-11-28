"use client";

// /open — 노트북 밖에서 온 원문·지도·개념 링크를 그 자료가 든 노트북으로 옮긴다(2026-11-17, lib/reader-link).
//   ?doc=…&page=…  원문 쪽 · ?doc=…&view=map 학습 지도 · ?atom=… 원자문서의 원문 쪽 · ?node=… 개념이 나온 자료의 관계망
// 노트북 밖 자료(미분류)면 로비로 — 옛 서재·원자문서 화면으로는 보내지 않는다.
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useT } from "@/i18n";
import { api } from "@/lib/api";

type Target = { doc: string; page: number | null; view: "reader" | "map" | "graph" };

async function resolve(q: URLSearchParams): Promise<Target | null> {
  const page = Number(q.get("page")) || null;
  const doc = q.get("doc");
  if (doc) return { doc, page, view: q.get("view") === "map" ? "map" : "reader" };
  const atom = q.get("atom");
  if (atom) {
    const a = await api.getAtomic(atom);
    return a.source_id ? { doc: a.source_id, page: a.page ?? null, view: "reader" } : null;
  }
  const node = q.get("node");
  if (node) {
    const first = (await api.graphNode(node)).atomics[0];
    return first ? { doc: first.source_id, page: null, view: "graph" } : null;
  }
  return null;
}

export default function OpenPage() {
  const t = useT();
  const router = useRouter();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    (async () => {
      const target = await resolve(new URLSearchParams(window.location.search));
      const notebook = target ? (await api.listDocuments()).find((d) => d.id === target.doc)?.collection_id : null;
      if (!target || !notebook) return router.replace("/");
      const q = new URLSearchParams({ doc: target.doc });
      if (target.view === "reader" && target.page) q.set("page", String(target.page));
      if (target.view !== "reader") q.set("open", target.view);
      router.replace(`/n/${notebook}?${q}`);
    })().catch(() => setFailed(true));
  }, [router]);
  return <p className="hint" style={{ padding: 24 }}>{failed ? t("열지 못했어요.") : t("여는 중…")}</p>;
}

"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { DocumentView } from "@/components/documents/document-view";
import { RequireAuth } from "@/components/require-auth";
import { useT } from "@/i18n";

// 옛 주소 — 본문은 부품(components/documents/document-view)으로 옮겼다. 노트북 안에서는 '자료' 탭으로 연다.
export default function DocumentPage() {
  const params = useParams<{ id: string }>();
  const t = useT();
  return (
    <RequireAuth>
      <p>
        <Link href="/library">{t("← 문서 목록")}</Link>
      </p>
      <DocumentView sourceId={params.id} />
    </RequireAuth>
  );
}

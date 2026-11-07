"use client";

import Link from "next/link";
import { useT } from "@/i18n";

// 없는 주소 — 지워진 문서·잘못 복사한 링크 등
export default function NotFound() {
  const t = useT();
  // 루트에 있어 옛 화면 틀(app/(legacy)/layout)을 받지 못한다 — 같은 본문 틀만 직접 두른다
  return (
    <main className="page">
    <div className="auth-card">
      <span className="auth-mark" aria-hidden />
      <h1>{t("페이지를 찾을 수 없습니다")}</h1>
      <p className="hint">{t("주소가 바뀌었거나 삭제된 항목일 수 있습니다.")}</p>
      <div className="btn-row" style={{ marginTop: 20 }}>
        <Link className="btn" href="/">
          {t("홈으로")}
        </Link>
      </div>
    </div>
    </main>
  );
}

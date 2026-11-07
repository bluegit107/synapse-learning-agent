"use client"; // 에러 경계는 클라이언트 컴포넌트여야 한다

import Link from "next/link";
import { useEffect } from "react";
import { useT } from "@/i18n";

// 예상하지 못한 렌더링 오류 — 흰 화면 대신 다시 시도·홈으로 가는 길을 준다. 상단 바(레이아웃)는 그대로 남는다.
export default function Error({ error, retry }: { error: Error & { digest?: string }; retry: () => void }) {
  const t = useT();
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="auth-card" role="alert">
      <span className="auth-mark" aria-hidden />
      <h1>{t("문제가 생겼습니다")}</h1>
      <p className="hint">{t("화면을 그리다 오류가 났습니다. 저장된 문서·카드·복습 기록에는 영향이 없습니다.")}</p>
      <div className="btn-row" style={{ marginTop: 20 }}>
        <button type="button" className="btn" onClick={() => retry()}>
          {t("다시 시도")}
        </button>
        <Link className="btn-secondary" href="/">
          {t("홈으로")}
        </Link>
      </div>
    </div>
  );
}

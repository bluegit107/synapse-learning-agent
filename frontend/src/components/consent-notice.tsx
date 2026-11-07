"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { useT } from "@/i18n";

// — 외부 AI 전송 동의가 없으면 업로드 처리·카드 생성·질문하기를 막고 이유를 알린다. 열람·복습은 그대로.
export function useConsented(): boolean {
  const { consent } = useAuth();
  return consent?.granted === true;
}

// action은 한국어 원문 키("…을 시작할")로 받는다 — 여기서 t()로 옮긴다(부르는 쪽은 tk()로 감싼다)
export function ConsentNotice({ action }: { action: string }) {
  const t = useT();
  const { consent } = useAuth();
  const pathname = usePathname();
  if (consent?.granted) return null;
  const renewed = consent?.version != null && consent.version !== consent.required_version;
  return (
    <div className="consent-notice" role="status">
      <p>
        {renewed
          ? t("AI 처리 안내가 바뀌어 다시 동의가 필요합니다. {action} 이미 만든 문서·카드의 열람과 복습은 동의 없이도 됩니다.", { action: t(action) })
          : t("AI 처리에 동의해야 {action} 수 있습니다. 이미 만든 문서·카드의 열람과 복습은 동의 없이도 됩니다.", { action: t(action) })}
      </p>
      <Link className="btn" href={`/consent?next=${encodeURIComponent(pathname)}`}>
        {t("내용 보고 동의하기")}
      </Link>
    </div>
  );
}

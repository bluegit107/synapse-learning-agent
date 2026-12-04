"use client";

// 일정은 일정 탭으로 옮겼다(2026-11-30, 그 전엔 로비 아래) — 예전 주소는 일정 탭으로
import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function Tasks() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/schedule");
  }, [router]);
  return null;
}

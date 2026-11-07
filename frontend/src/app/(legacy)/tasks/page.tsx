"use client";

// 일정은 로비로 옮겼다(2026-10-31) — 예전 주소는 로비의 일정 칸으로
import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function Tasks() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/#schedule");
  }, [router]);
  return null;
}

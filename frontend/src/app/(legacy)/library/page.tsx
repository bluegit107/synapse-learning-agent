"use client";

import { RequireAuth } from "@/components/require-auth";
import { Workspace } from "@/components/workspace/workspace";

// 첫 화면 = 노트북(자료 | 개념 지도 + 질문 | 스튜디오). 이전의 문서 목록은 왼쪽 '자료' 칸으로 옮겼다(2026-09-30).
export default function HomePage() {
  return (
    <RequireAuth>
      <Workspace />
    </RequireAuth>
  );
}

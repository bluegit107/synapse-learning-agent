"use client";

import { useParams } from "next/navigation";
import { Notebook } from "@/components/app/notebook";

// 노트북 — 과목 하나. 자료·녹음·필기·채팅·스튜디오·복습이 이 안에 모인다.
export default function NotebookPage() {
  const { id } = useParams<{ id: string }>();
  return <Notebook key={id} id={id} />;
}

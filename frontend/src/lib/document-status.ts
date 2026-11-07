// 문서 처리 상태 표시. 계산이 아니라 백엔드가 준 진행 값을 문장으로 옮기기만 한다.
import { tk, type T } from "@/i18n";
import type { SourceDocumentOut } from "./types";

export const STATUS_LABEL: Record<string, string> = {
  pending: tk("구조 확인 중"),
  awaiting_confirmation: tk("확인 대기"),  // warning=cost_cap_reached면 처리 중 상한 도달로 멈춘 상태
  indexing: tk("처리 중"),
  ready: tk("완료"),
  failed: tk("실패"),
  cancelled: tk("취소됨"),
};

// 처리 단계 — "분석 중" 하나로 수십 분을 보여주던 것을 세 단계로 나눈다
export const STAGE_LABEL: Record<string, string> = {
  structure: tk("구조 확인됨"),
  concepts: tk("핵심 개념 추출 중"),
  relations: tk("관계·카드 생성 중"),
  done: tk("완료"),
};

// 개념 추출 앞에서 그림·수식·깨진 쪽을 이미지로 다시 읽는 동안(문서 처리 v2 ①)
const PAGES_LABEL = tk("쪽 이미지로 읽는 중");

// 끝난 단계는 '…중'이 아니라 한 일로 적는다(디자인 검토 2026-10-14 — 완료된 문서에 '추출 중 ✓'가 남아 있었다)
export const STAGE_DONE_LABEL: Record<string, string> = {
  structure: tk("구조 확인됨"),
  concepts: tk("핵심 개념 추출"),
  relations: tk("관계·카드 생성"),
  done: tk("완료"),
};

// 라벨은 한국어 원문 키 — 화면에 그릴 때 t(STATUS_LABEL[s])로 옮긴다
export function statusText(d: SourceDocumentOut, t: T): string {
  if (d.status !== "indexing") return STATUS_LABEL[d.status] ? t(STATUS_LABEL[d.status]) : d.status;
  const p = d.progress;
  const stage = t(STAGE_LABEL[p.stage ?? ""] ?? tk("처리 중"));
  if (p.stage === "concepts" && p.pages_total && (p.pages_done ?? 0) < p.pages_total && !p.chunks_done)
    return `${t(PAGES_LABEL)} (${p.pages_done ?? 0}/${p.pages_total})`;
  if (p.stage === "concepts" && p.chunks_total) return `${stage} (${p.chunks_done}/${p.chunks_total})`;
  if (p.stage === "relations") {
    const total = p.relation_batches_total + p.cards_total;
    const done = p.relation_batches_done + p.cards_done;
    return total ? `${stage} (${done}/${total})` : stage;
  }
  return stage;
}


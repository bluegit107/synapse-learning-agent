// 코호트·고립 세션을 /review로 넘기는 통로. 세션 카드 순서(취약한 것부터)는 백엔드가 정한다 —
// 이전에는 세션을 만들어 놓고 /review가 일반 due 큐를 다시 불러와 세션이 버려졌다.
// sessionStorage는 탭 단위라 다른 탭의 복습과 섞이지 않는다. 막혀 있으면 일반 due 큐로 폴백.
import { api } from "./api";
import type { ReviewSessionOut, ScopedSessionIn } from "./types";

const KEY = "synapse.reviewSession";

export interface PendingSession {
  source: ReviewSessionOut["source"];
  label: string;
  card_ids: string[];
  returnTo?: string; // 끝나면 돌아갈 곳(노트북 등) — 복습은 집중 화면으로 열렸다가 온 곳으로 돌아간다(2026-11-01)
}

export function stashSession(s: PendingSession) {
  try {
    const here = window.location.pathname === "/review" ? undefined : window.location.pathname + window.location.search;
    sessionStorage.setItem(KEY, JSON.stringify({ returnTo: here, ...s }));
  } catch {
    // 저장 불가 — /review가 일반 큐로 동작한다
  }
}

// 읽기와 지우기를 분리한다. 읽으면서 지우면(이전 takeSession) 효과가 두 번 도는 경우(React StrictMode 개발 모드,
// 재마운트)에 두 번째 실행이 세션을 못 찾아 일반 due 큐를 불러오고 세션을 덮어썼다(2026-09-26 핵심 루프 점검에서 재현:
// 노드군 복습 44장 → 화면은 due 50장). 카드를 화면에 올린 뒤에 clearSession으로 지운다.
export function peekSession(): PendingSession | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as PendingSession) : null;
  } catch {
    return null;
  }
}

export function clearSession() {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // 저장소 접근 불가 — 지울 것도 없다
  }
}

/** 범위 퀴즈(개념·문서·단원·묶음)를 만들어 연다(노트북 안이면 노트북 탭, 밖이면 /review — useNotebookNav.startCards).
 *  카드가 없으면 false(호출한 화면이 알린다) */
export async function openScopedQuiz(body: ScopedSessionIn, label: string, start: (ids: string[], label: string) => void): Promise<boolean> {
  const s = await api.scopedSession(body);
  if (s.card_ids.length === 0) return false;
  start(s.card_ids, label);
  return true;
}

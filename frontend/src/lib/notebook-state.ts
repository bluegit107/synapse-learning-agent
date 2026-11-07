// 노트북 화면이 남기는 '이어서 하기' 자리 — 브라우저마다. 로비가 읽어 같은 노트북·자료·쪽으로 돌려보낸다.
export interface ContinuePoint {
  notebookId: string;
  notebookName: string;
  docId: string | null;
  docName: string | null;
  page: number | null;
  at: number; // ms
}

const KEY = "synapse.continue";

export function saveContinue(p: ContinuePoint): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(p));
  } catch {
    // 저장소가 막혀도 동작은 그대로
  }
}

export function readContinue(): ContinuePoint | null {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? "null");
    return v && typeof v.notebookId === "string" ? v : null;
  } catch {
    return null;
  }
}

// 노트북 머리 색 — 이름에서 결정적으로(한 노트북은 늘 같은 색). 상태색과 겹치지 않는 차분한 계열
const TINTS = ["#534AB7", "#0F6E56", "#993C1D", "#993556", "#185FA5", "#854F0B", "#3B6D11", "#5F5E5A"];

export function notebookTint(name: string): string {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return TINTS[h % TINTS.length];
}

// 로비 도우미가 개념 질문을 노트북으로 넘길 때 — 질문을 주소에 싣지 않고 이 탭 저장소로 한 번만 건넨다
const ASK_KEY = "synapse.nb.ask";

export function handAsk(notebookId: string, question: string): void {
  try {
    sessionStorage.setItem(ASK_KEY, JSON.stringify({ notebookId, question, at: Date.now() }));
  } catch {
    // 저장소가 막히면 노트북만 연다
  }
}

export function takeAsk(notebookId: string): string | null {
  try {
    const v = JSON.parse(sessionStorage.getItem(ASK_KEY) ?? "null");
    sessionStorage.removeItem(ASK_KEY);
    return v && v.notebookId === notebookId && Date.now() - v.at < 60_000 && typeof v.question === "string" ? v.question : null;
  } catch {
    return null;
  }
}

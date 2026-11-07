// 학습 도우미 진행 이벤트(SSE) → 화면 상태. 순수 함수라 node --test로 검사한다(tests/assistant-stream.test.ts).
// 이벤트 순서와 내용은 "2026-10-14 추가(계획)". claim은 서버가 인용 검증을 통과한 문장만 보낸다 —
// 여기서는 받은 것을 쌓기만 한다. 마지막 done의 응답이 최종 상태이고, 그 전까지는 partialResponse로 화면을 그린다.
import type { AssistantClaimOut, AssistantResponse, AssistantStepOut, PlanSuggestion, QASourceOut, SupplementOut, WebSourceOut } from "./types";

// i18n:check가 키를 찾도록 tk 모양으로 표시만 한다(번역은 화면에서 t()로) — "@/i18n"은 .tsx라 node 테스트가 못 읽는다
const tk = (s: string) => s;

export type StreamEvent = { event: string; data: Record<string, unknown> };

export type ProgressItem = {
  id: string;
  kind: "think" | "tool" | "compose" | "verify";
  active: string; // 진행 중 문구(키)
  done: string; // 끝난 뒤 문구(키)
  status: "active" | "ok" | "fail";
  detail?: string; // 도구 결과 요약(서버 문장 — 번역하지 않는다)
  ms?: number;
};

export type LiveRun = {
  runId: string | null;
  items: ProgressItem[];
  trace: AssistantStepOut[];
  claims: AssistantClaimOut[];
  sources: QASourceOut[];
  proposals: PlanSuggestion[];
  supplement: SupplementOut[]; // 자료 밖 보충(일반 설명·웹) — 문서 근거 문장 뒤에 따로
  webSources: WebSourceOut[];
  partial: boolean; // 작성이 중단·상한 뒤 부분 답으로 시작됐다
  stopReason: string | null; // compose 이벤트가 알려 준 수집 종료 이유
  final: AssistantResponse | null;
  error: string | null;
};

export const TOOL_PROGRESS: Record<string, [string, string]> = {
  search_documents: [tk("자료 검색 중…"), tk("자료 검색")],
  get_concept: [tk("개념 확인 중…"), tk("개념 확인")],
  get_learning_map: [tk("학습 지도 확인 중…"), tk("학습 지도")],
  get_review_status: [tk("복습 기록 확인 중…"), tk("복습 현황")],
  get_schedule: [tk("일정 확인 중…"), tk("일정 확인")],
  list_notebooks: [tk("노트북 현황 확인 중…"), tk("노트북 현황")],
  get_course_info: [tk("수업 정보 확인 중…"), tk("수업 정보")],
  suggest_notebook: [tk("노트북 고르는 중…"), tk("노트북으로 넘기기")],
  get_quiz_results: [tk("퀴즈 기록 확인 중…"), tk("퀴즈 기록")],
  search_lecture: [tk("수업 녹음에서 찾는 중…"), tk("수업 녹음")],
  propose_task: [tk("할 일 제안 중…"), tk("할 일 제안")],
  web_search: [tk("웹에서 찾는 중…"), tk("웹 검색")],
};

const PARTIAL_COMPOSE: Record<string, string> = {
  cancelled: tk("중단 — 지금까지 찾은 근거로 정리하는 중…"),
  deadline: tk("시간 상한 — 지금까지 찾은 근거로 정리하는 중…"),
  budget: tk("호출 상한 — 지금까지 찾은 근거로 정리하는 중…"),
};

export function initialRun(): LiveRun {
  return { runId: null, items: [], trace: [], claims: [], sources: [], proposals: [], supplement: [], webSources: [], partial: false, stopReason: null, final: null, error: null };
}

// 진행 중(active) 항목을 끝냄으로 바꾼다 — 새 단계가 시작되면 앞 단계는 끝난 것이다.
// '고르는 중' 줄은 끝난 뒤 남길 내용이 없다(도구를 안 고르고 끝낸 마지막 걸음) — 지운다
function settle(items: ProgressItem[]): ProgressItem[] {
  return items.filter((it) => !(it.kind === "think" && it.status === "active")).map((it) => (it.status === "active" ? { ...it, status: "ok" } : it));
}

export function applyEvent(run: LiveRun, e: StreamEvent): LiveRun {
  const d = e.data;
  switch (e.event) {
    case "start":
      return { ...run, runId: String(d.run_id ?? "") || null };
    case "step": {
      if (d.phase === "thinking") {
        const item: ProgressItem = { id: `think-${d.step}`, kind: "think", active: tk("무엇을 확인할지 고르는 중…"), done: "", status: "active" };
        return { ...run, items: [...settle(run.items), item] };
      }
      // 고른 뒤에는 '고르는 중' 줄을 지운다 — 도구 줄이 그 자리를 채운다
      return { ...run, items: run.items.filter((it) => it.id !== `think-${d.step}`) };
    }
    case "tool_start": {
      const tool = String(d.tool);
      const [active, done] = TOOL_PROGRESS[tool] ?? [tool, tool];
      const item: ProgressItem = { id: `tool-${d.step}-${run.items.length}-${tool}`, kind: "tool", active, done, status: "active" };
      return { ...run, items: [...run.items, item] };
    }
    case "tool_end": {
      const step = d as unknown as AssistantStepOut;
      // 같은 도구의 마지막 진행 중 줄을 닫는다(한 걸음에 같은 도구를 두 번 부를 수 있다)
      const idx = run.items.map((it) => it.kind === "tool" && it.status === "active" && it.id.endsWith(`-${step.tool}`)).lastIndexOf(true);
      const items = run.items.slice();
      if (idx >= 0) items[idx] = { ...items[idx], status: step.ok ? "ok" : "fail", detail: step.summary, ms: step.latency_ms };
      return { ...run, items, trace: [...run.trace, step] };
    }
    case "proposal":
      return { ...run, proposals: [...run.proposals, d as unknown as PlanSuggestion] };
    case "compose": {
      const reason = String(d.stop_reason ?? "");
      const partial = Boolean(d.partial);
      const active = partial ? (PARTIAL_COMPOSE[reason] ?? tk("답 작성 중…")) : tk("답 작성 중…");
      const item: ProgressItem = { id: "compose", kind: "compose", active, done: tk("답 작성"), status: "active" };
      return { ...run, partial, stopReason: reason || null, items: [...settle(run.items), item] };
    }
    case "verify": {
      const item: ProgressItem = { id: "verify", kind: "verify", active: tk("출처 검증 중…"), done: tk("출처 검증"), status: "active" };
      return { ...run, items: [...settle(run.items), item] };
    }
    case "claim": {
      const claim = d.claim as AssistantClaimOut;
      const known = new Set(run.sources.map((s) => s.id));
      const fresh = ((d.sources as QASourceOut[]) ?? []).filter((s) => !known.has(s.id));
      return { ...run, claims: [...run.claims, claim], sources: [...run.sources, ...fresh] };
    }
    case "supplement": {
      const known = new Set(run.webSources.map((w) => w.ref));
      const fresh = ((d.sources as WebSourceOut[]) ?? []).filter((w) => !known.has(w.ref));
      return { ...run, supplement: [...run.supplement, d.supplement as SupplementOut], webSources: [...run.webSources, ...fresh] };
    }
    case "done":
      return { ...run, items: settle(run.items), final: d as unknown as AssistantResponse };
    case "error":
      return { ...run, items: settle(run.items), error: String(d.message ?? "") || "error" };
    default:
      return run;
  }
}

// 아직 done이 오지 않았을 때(진행 중, 또는 연결이 끊겨 중단된 경우) 화면이 그릴 응답
export function partialResponse(run: LiveRun, stopReason: string): AssistantResponse {
  return {
    answer: run.claims.map((c) => c.text).join(" "),
    grounded: run.claims.length > 0,
    rejected_count: 0,
    claims: run.claims,
    sources: run.sources,
    trace: run.trace,
    steps: run.trace.reduce((m, s) => Math.max(m, s.step), 0),
    stop_reason: stopReason,
    proposals: run.proposals,
    run_id: run.runId,
    supplement: run.supplement,
    web_sources: run.webSources,
  };
}

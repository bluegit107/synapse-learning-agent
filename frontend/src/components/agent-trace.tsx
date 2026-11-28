"use client";

import Link from "next/link";
import { tk, useT } from "@/i18n";
import type { AssistantResponse } from "@/lib/types";

// "에이전트가 한 일" — 학습 도우미가 고른 도구와 결과를 걸음 순서대로. 접어서 두고, 펼치면 실패한 호출과
// 모델이 그걸 보고 고친 과정까지 그대로 보인다. 답 문장의 T번호는 여기 #trace-T1로 이어진다.
export const TOOL_LABEL: Record<string, string> = {
  search_documents: tk("자료 검색"),
  get_concept: tk("개념 확인"),
  get_learning_map: tk("학습 지도"),
  get_review_status: tk("복습 현황"),
  get_schedule: tk("일정 확인"),
  list_notebooks: tk("노트북 현황"),
  get_course_info: tk("수업 정보"),
  suggest_notebook: tk("노트북으로 넘기기"),
  get_quiz_results: tk("퀴즈 기록"),
  search_lecture: tk("수업 녹음"),
  propose_task: tk("할 일 제안"),
  web_search: tk("웹 검색"),
};

const STOP_LABEL: Record<string, string> = {
  max_steps: tk("걸음 상한에 닿아 멈췄습니다"),
  error: tk("모델 호출이 실패해 멈췄습니다"),
  fallback: tk("이 모델은 도구를 고를 수 없어 질문으로 한 번 검색했습니다"),
  cancelled: tk("중단 요청으로 수집을 멈추고 모은 근거로 정리했습니다"),
  deadline: tk("시간 상한에 닿아 수집을 멈추고 모은 근거로 정리했습니다"),
  budget: tk("호출 수 상한에 닿아 수집을 멈추고 모은 근거로 정리했습니다"),
};

// runLink: 답 아래에서 실행 기록 상세(/runs)로 — 로비·노트북 채팅(옛 질문칸은 자기 링크를 따로 둔다)
export function AgentTrace({ result, runLink }: { result: AssistantResponse; runLink?: boolean }) {
  const t = useT();
  if (!result.trace.length) return null;
  const failed = result.trace.filter((s) => !s.ok).length;
  return (
    <details className="agent-trace">
      <summary>
        {t("에이전트가 한 일")}
        <span className="hint">
          {" · "}
          {t("도구 {n}회 · {s}걸음", { n: result.trace.length, s: result.steps })}
          {failed > 0 && ` · ${t("실패 {n}", { n: failed })}`}
        </span>
      </summary>
      <ol>
        {result.trace.map((s, i) => (
          <li key={i} id={s.ref.startsWith("T") ? `trace-${s.ref}` : undefined} className={s.ok ? "" : "failed"}>
            <span className="agent-trace-step">{s.step}</span>
            <div>
              <div>
                <strong>{t(TOOL_LABEL[s.tool] ?? s.tool)}</strong>{" "}
                <code>{formatArgs(s.arguments)}</code>
                {s.ref && <span className="qa-ref static tool">{s.ref}</span>}
              </div>
              <div className="hint">
                {s.ok ? "" : "✗ "}
                {s.summary}
                <span className="agent-trace-ms"> {s.latency_ms}ms</span>
              </div>
            </div>
          </li>
        ))}
      </ol>
      {STOP_LABEL[result.stop_reason] && <p className="hint">{t(STOP_LABEL[result.stop_reason])}</p>}
      {runLink && result.run_id && <Link className="ask-run-link" href={`/runs?run=${result.run_id}`}>{t("실행 기록 열기")}</Link>}
    </details>
  );
}

export function formatArgs(args: Record<string, unknown>): string {
  const parts = Object.entries(args).map(([k, v]) => `${k}=${typeof v === "string" ? `"${v}"` : JSON.stringify(v)}`);
  return `(${parts.join(", ")})`;
}

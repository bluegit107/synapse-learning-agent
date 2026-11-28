"use client";

import { Icon } from "@/components/icon";
import Link from "next/link";
import { useCallback, useEffect, useReducer, useRef, useState, type FormEvent } from "react";
import { AgentProposals } from "@/components/agent-proposals";
import { AgentTrace } from "@/components/agent-trace";
import { useConsented } from "@/components/consent-notice";
import { OutsideAnswer } from "@/components/outside-answer";
import { LightModelNote, useLimitErrorText } from "@/components/app/usage-bar";
import { QAAnswer } from "@/components/qa-answer";
import { tk, useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { applyEvent, initialRun, partialResponse, type LiveRun, type StreamEvent } from "@/lib/assistant-stream";
import { usePresence } from "@/lib/presence";
import type { AssistantResponse, AssistantRunSummary, AssistantSession } from "@/lib/types";

// 그래프 가운데 아래의 질문칸(질문하기 탭을 옮겼다, 2026-09-30). 답은 질문칸 위에 떠오르는 판에 — 그래프를 가리지 않게
// 접고 닫을 수 있다. 근거의 "그래프에서 보기"는 바로 옆 그래프에서 그 개념을 고른다.
// 2026-10-12: 고정 QA 대신 학습 도우미 에이전트 — 자료·개념·학습 지도·복습·일정 도구를 골라 근거를 모은다.
// 2026-10-14: 빈 질문칸에 능력·한계 안내와 예시 질문, "근거 없음"과 "오류"를 나눠 보이고 오류는 다시 시도.
// 원문 보기로 가도 이 칸은 남는다(답을 접어 둘 뿐) — 예전엔 p.N을 누르면 답이 사라졌다.
// 2026-10-14: 스트리밍 — 에이전트가 지금 하는 일(고르는 중 → 도구 → 답 작성 → 출처 검증)을 실시간으로, 검증을 통과한
// 문장만 하나씩 보인다(토큰 스트리밍은 하지 않는다). 중단 버튼은 서버에 중단을 알리고 스트림을 계속 읽어, 그때까지 모은 근거로
// 정리한 부분 답을 받는다. 스트림이 안 되는 환경이면 예전처럼 한 번에 받는다.
// 2026-10-14(B1): 질문은 질문 세션(대화)으로 묶여 저장된다. "이전 질문"에서 저장된 답을 다시 연다(LLM 호출 없음 — 시연 중
// 네트워크가 끊겨도 직전 답을 보여 줄 수 있다). "새 대화"는 세션을 새로 시작한다. 답 아래 "실행 기록 열기"는 /runs 상세로.

type RunAction = { type: "reset" } | { type: "event"; e: StreamEvent };
function runReducer(run: LiveRun, a: RunAction): LiveRun {
  return a.type === "reset" ? initialRun() : applyEvent(run, a.e);
}

const STOP_NOTE: Record<string, string> = {
  cancelled: tk("중단됨 — 여기까지 확인한 내용입니다"),
  deadline: tk("시간 상한에 닿아 여기까지 확인한 내용으로 답했습니다"),
  budget: tk("호출 상한에 닿아 여기까지 확인한 내용으로 답했습니다"),
  error: tk("연결이 끊겨 여기까지 받은 내용입니다"),
};

const EXAMPLES = [
  tk("이 자료의 핵심 개념과 서로의 관계를 알려줘"),
  tk("오늘 복습할 카드는 몇 장이야?"),
  tk("광합성의 명반응은 어떻게 진행돼?"),
];
export function AskDock({
  autoFocus, onPickEntity, onOpenSource,
}: {
  autoFocus?: boolean;
  onPickEntity: (id: string) => void;
  onOpenSource?: (sourceId: string, page: number, anchor?: string | null, pageEnd?: number | null) => void;
}) {
  const t = useT();
  const limitText = useLimitErrorText();
  const consented = useConsented();
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const [result, setResult] = useState<AssistantResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(true);
  const [focused, setFocused] = useState(false);
  const [run, dispatch] = useReducer(runReducer, undefined, initialRun);
  const [stopping, setStopping] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const runIdRef = useRef<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [reopened, setReopened] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  useEffect(() => () => abortRef.current?.abort(), []); // 화면을 떠나면 스트림도 끊는다(서버는 끊김을 중단으로 본다)

  useEffect(() => {
    if (autoFocus) inputRef.current?.focus();
  }, [autoFocus]);

  async function ask(q: string) {
    if (!q || busy) return;
    setBusy(true);
    setError(null);
    setAsked(q);
    setResult(null);
    setOpen(true);
    setStopping(false);
    setReopened(false);
    setHistoryOpen(false);
    dispatch({ type: "reset" });
    runIdRef.current = null;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let latest = initialRun(); // 이 함수 안에서 쓸 최신 상태(리듀서와 같은 계산)
    try {
      await api.assistantStream(
        q,
        (e) => {
          latest = applyEvent(latest, e);
          if (e.event === "start") {
            runIdRef.current = latest.runId;
            if (typeof e.data.session_id === "string") setSessionId(e.data.session_id);
          }
          dispatch({ type: "event", e });
        },
        ctrl.signal,
        sessionId,
      );
      if (latest.final) {
        setResult(latest.final);
        if (latest.final.session_id) setSessionId(latest.final.session_id);
      }
      else if (latest.error) setResult({ ...partialResponse(latest, "error"), grounded: false, answer: "" });
      else throw new Error("stream ended without done");
      setQuestion("");
    } catch (err) {
      if (ctrl.signal.aborted) {
        // 중단 요청이 서버에 닿지 않아 연결을 끊은 경우 — 받은 데까지를 부분 답으로
        setResult(partialResponse(latest, "cancelled"));
      } else if (!latest.runId && (!(err instanceof ApiError) || [0, 404, 405].includes(err.status) || err.status >= 500)) {
        // 스트림을 시작조차 못 했다(프록시·브라우저 문제, 스트림이 없는 예전 백엔드) — 예전 방식으로 한 번에 받는다.
        // 403(동의 없음)·429 같은 거절은 다시 보내도 같으니 그대로 알린다
        try {
          const r = await api.assistant(q, sessionId);
          setResult(r);
          if (r.session_id) setSessionId(r.session_id);
          setQuestion("");
        } catch (err2) {
          setError(failMessage(err2));
        }
      } else if (latest.claims.length) {
        setResult(partialResponse(latest, "error"));
      } else {
        setError(failMessage(err));
      }
    } finally {
      abortRef.current = null;
      setBusy(false);
      setStopping(false);
    }
  }

  function failMessage(err: unknown): string {
    if (err instanceof ApiError && err.status === 503) return err.message;
    return limitText(err) ?? t("답을 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
  }

  async function stop() {
    if (!busy) return;
    if (stopping || !runIdRef.current) {
      abortRef.current?.abort(); // 두 번째 누름·아직 시작 전 → 바로 끊는다
      return;
    }
    setStopping(true);
    try {
      await api.cancelAssistantRun(runIdRef.current);
    } catch {
      abortRef.current?.abort();
    }
  }

  // 저장된 실행을 다시 연다 — 그때 화면에 보낸 응답을 그대로(모델을 다시 부르지 않는다)
  async function reopen(runId: string) {
    if (busy) return;
    try {
      const d = await api.assistantRun(runId);
      abortRef.current?.abort();
      dispatch({ type: "reset" });
      setError(null);
      setAsked(d.question);
      setResult(
        d.response ?? {
          answer: d.answer ?? "", grounded: d.grounded, rejected_count: d.rejected, claims: [], sources: [], trace: [],
          steps: d.steps, stop_reason: d.stop_reason, proposals: [], run_id: d.id, session_id: d.session_id,
        },
      );
      setSessionId(d.session_id);
      setReopened(true);
      setOpen(true);
      setHistoryOpen(false);
    } catch {
      setError(t("저장된 답을 열지 못했습니다."));
    }
  }

  function newConversation() {
    if (busy) return;
    setSessionId(null);
    setAsked(null);
    setResult(null);
    setError(null);
    setReopened(false);
    setHistoryOpen(false);
    inputRef.current?.focus();
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void ask(question.trim());
  }

  // 원문으로 갈 때 답은 접어 둔다(질문 줄만 남음) — 원문을 가리지 않고, 펼치면 그대로 있다
  const openSource = onOpenSource
    ? (sourceId: string, page: number, anchor?: string | null, pageEnd?: number | null) => {
        setOpen(false);
        onOpenSource(sourceId, page, anchor, pageEnd);
      }
    : undefined;

  const failed = !!result && !result.grounded && result.stop_reason === "error";
  const retry = asked && !busy && (failed || !!error) ? (
    <button type="button" className="btn-ghost" onClick={() => void ask(asked)}>
      <Icon name="repeat" size={14} /> {t("다시 시도")}
    </button>
  ) : null;
  const showGuide = consented && focused && asked === null && !question.trim() && !historyOpen;
  const guide = usePresence(showGuide, 160);

  const shown = result ?? (busy && (run.claims.length || run.supplement.length) ? partialResponse(run, "done") : null);
  const showCard = asked !== null && !!(busy || result || error);
  const card = usePresence(showCard, 200);
  return (
    <div className="nb-ask">
      {card.mounted && (
        <div className={`nb-answer${open ? "" : " folded"}${card.closing ? " is-closing" : ""}`} role="region" aria-label={t("답변")}>
          <div className="nb-answer-head">
            <button type="button" className="nb-answer-q" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
              <span className="hint">{t("질문")}</span> {asked}
            </button>
            <button type="button" className="btn-ghost" aria-label={t("답변 닫기")} onClick={() => { abortRef.current?.abort(); setAsked(null); setResult(null); setError(null); }}>
              <Icon name="x" />
            </button>
          </div>
          {open && (
            <div className="nb-answer-body">
              {busy && <AskProgress run={run} stopping={stopping} />}
              {result && STOP_NOTE[result.stop_reason] && (result.stop_reason !== "error" || result.grounded) && (
                <p className="ask-stop-note" role="status">
                  <Icon name={result.stop_reason === "cancelled" ? "stop" : result.stop_reason === "error" ? "alert" : "clock"} size={14} />{" "}
                  {t(STOP_NOTE[result.stop_reason])}
                </p>
              )}
              {error && (
                <div className="ask-failed" role="alert">
                  <p className="error-text">{error}</p>
                  {retry}
                </div>
              )}
              {/* 스트리밍 중 문장과 최종 답을 같은 자리의 같은 컴포넌트로 — 이미 보인 문장은 다시 떠오르지 않는다 */}
              {shown?.grounded && <QAAnswer result={shown} onPickEntity={onPickEntity} onOpenSource={openSource} />}
              {/* 자료에 없으면 기권 대신 그렇게 밝히고 자료 밖 보충을 따로 — 문서 근거와 섞지 않는다 */}
              {shown && !shown.grounded && !!shown.supplement?.length && (
                <p className="qa-outside-note">
                  <Icon name="info" size={14} /> {t("자료에는 이 내용이 없습니다.")}
                </p>
              )}
              <LightModelNote result={shown} />
              {shown && <OutsideAnswer supplement={shown.supplement ?? []} webSources={shown.web_sources ?? []} />}
              {busy && run.proposals.length > 0 && <AgentProposals items={run.proposals} compact />}
              {result &&
                !result.grounded &&
                !result.supplement?.length &&
                (failed ? (
                  <div className="ask-failed" role="alert">
                    <p>{t("모델이나 연결 문제로 답을 끝내지 못했습니다. 자료가 없다는 뜻은 아닙니다.")}</p>
                    {retry}
                  </div>
                ) : result.stop_reason === "cancelled" && !result.proposals?.length ? (
                  <p className="hint">{t("근거를 찾기 전에 중단했습니다. 다시 질문하면 처음부터 확인합니다.")}</p>
                ) : result.proposals?.length ? (
                  <p className="hint">{t("자료에서 근거를 찾은 답 문장은 없습니다. 아래 제안을 확인하세요.")}</p>
                ) : (
                  <div className="grounded-none">
                    <p>{result.answer}</p>
                    <p className="hint">{t("이 질문에 답할 자료가 아직 없습니다. Synapse는 근거 없는 답을 만들지 않습니다.")}</p>
                  </div>
                ))}
              {result && <AgentProposals items={result.proposals ?? []} compact />}
              {result && <AgentTrace result={result} />}
              {result?.run_id && (
                <div className="ask-run-foot">
                  {reopened && <span className="hint">{t("저장된 기록 — 모델을 다시 부르지 않았습니다")}</span>}
                  <Link className="ask-run-link" href={`/runs?run=${result.run_id}`}>
                    <Icon name="timeline" size={13} /> {t("실행 기록 열기")}
                  </Link>
                </div>
              )}
            </div>
          )}
        </div>
      )}
      {guide.mounted && (
        <div className={`nb-answer ask-guide${guide.closing ? " is-closing" : ""}`} role="note" aria-label={t("학습 도우미 안내")}>
          <div className="ask-guide-cols">
            <div>
              <h3>{t("할 수 있는 것")}</h3>
              <ul>
                <li>{t("올린 자료 내용에 답하고, 문장마다 원문 쪽을 달아 줍니다")}</li>
                <li>{t("복습할 카드·학습 지도·일정 같은 학습 기록을 확인합니다")}</li>
                <li>{t("할 일을 제안합니다 — 추가는 직접 누릅니다")}</li>
                <li>{t("자료에 없는 내용은 그렇게 밝히고, 일반 설명이나 웹 검색으로 따로 보충합니다")}</li>
              </ul>
            </div>
            <div>
              <h3>{t("할 수 없는 것")}</h3>
              <ul>
                <li>{t("그림·스캔 이미지 속 내용 읽기")}</li>
                <li>{t("할 일을 직접 만들거나 지우기")}</li>
              </ul>
            </div>
          </div>
          <h3>{t("예시 질문")}</h3>
          <div className="ask-examples">
            {EXAMPLES.map((q, i) => (
              <button
                key={q}
                type="button"
                className="chip"
                // 입력칸 포커스를 잃기 전에 채운다(안내가 닫히기 전에)
                onMouseDown={(e) => {
                  e.preventDefault();
                  setQuestion(t(q));
                }}
              >
                {t(q)}
                {i === EXAMPLES.length - 1 && <span className="hint"> · {t("자료에 없는 질문")}</span>}
              </button>
            ))}
          </div>
        </div>
      )}
      <AskHistory
        open={historyOpen}
        sessionId={sessionId}
        onClose={() => setHistoryOpen(false)}
        onPick={(id) => void reopen(id)}
        onNew={newConversation}
      />
      <form className="nb-ask-bar" onSubmit={onSubmit}>
        {consented && (
          <button
            type="button"
            className={`btn-ghost nb-history-btn${historyOpen ? " on" : ""}`}
            onClick={() => setHistoryOpen((v) => !v)}
            aria-expanded={historyOpen}
            aria-label={t("이전 질문")}
            title={t("이전 질문")}
            disabled={busy}
          >
            <Icon name="clock" size={17} />
          </button>
        )}
        <input
          ref={inputRef}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          placeholder={consented ? t("자료에 대해 질문하기…") : t("질문하려면 AI 처리 동의가 필요합니다")}
          disabled={!consented}
          aria-label={t("질문")}
        />
        {consented && busy ? (
          <button
            type="button"
            className={`btn nb-send nb-stop${stopping ? " is-stopping" : ""}`}
            onClick={() => void stop()}
            aria-label={stopping ? t("바로 끊기") : t("중단")}
            title={stopping ? t("정리 중 — 한 번 더 누르면 바로 끊습니다") : t("중단 — 지금까지 찾은 근거로 정리합니다")}
          >
            <Icon name="stop" size={18} />
          </button>
        ) : consented ? (
          <button type="submit" className="btn nb-send" disabled={!question.trim()} aria-label={t("보내기")}>
            <Icon name="arrow-up" size={18} />
          </button>
        ) : (
          <Link className="btn nb-consent-btn" href="/consent?next=%2F%3Fask%3D1">
            {t("동의하기")}
          </Link>
        )}
      </form>
    </div>
  );
}

// 진행 줄 — 지금 하는 일은 숨쉬는 점, 끝난 일은 체크(실패는 ✗). 도구 줄은 결과 요약까지
function AskProgress({ run, stopping }: { run: LiveRun; stopping: boolean }) {
  const t = useT();
  const items = run.items.length ? run.items : [{ id: "wait", kind: "think" as const, active: tk("에이전트를 깨우는 중…"), done: "", status: "active" as const }];
  return (
    <ol className="ask-progress" aria-live="polite" aria-label={t("에이전트 진행 상황")}>
      {items.map((it) => (
        <li key={it.id} className={`ask-progress-item ${it.status}`}>
          <span className="ask-progress-mark" aria-hidden>
            {it.status === "ok" ? <Icon name="check" size={12} /> : it.status === "fail" ? <Icon name="x" size={12} /> : null}
          </span>
          <span className="ask-progress-label">{t(it.status === "active" ? it.active : it.done || it.active)}</span>
          {it.detail && <span className="hint ask-progress-detail">{it.detail}</span>}
        </li>
      ))}
      {stopping && !run.partial && (
        // 서버가 중단을 받아 부분 답 작성을 시작하면(compose partial) 그 줄이 대신한다
        <li className="ask-progress-item active stopping">
          <span className="ask-progress-mark" aria-hidden />
          <span className="ask-progress-label">{t("중단 요청 — 지금까지 찾은 근거로 정리합니다")}</span>
        </li>
      )}
    </ol>
  );
}

// 이전 질문(B1) — 최근 대화(세션)별로 질문을 묶어 보인다. 고르면 저장된 답을 다시 연다(LLM 호출 없음)
function AskHistory({
  open, sessionId, onClose, onPick, onNew,
}: {
  open: boolean;
  sessionId: string | null;
  onClose: () => void;
  onPick: (runId: string) => void;
  onNew: () => void;
}) {
  const t = useT();
  const presence = usePresence(open, 180);
  const [sessions, setSessions] = useState<AssistantSession[] | null>(null);
  const [runs, setRuns] = useState<AssistantRunSummary[]>([]);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    try {
      const [ss, page] = await Promise.all([api.assistantSessions(8), api.assistantRuns({ limit: 40 })]);
      setSessions(ss);
      setRuns(page.items);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!presence.mounted) return null;
  // 세션마다 그 세션의 질문을 오래된 것부터(대화 순서) — 목록 API는 최근 것부터 준다
  const groups = (sessions ?? []).map((s) => ({
    session: s,
    runs: runs.filter((r) => r.session_id === s.id).reverse(),
  })).filter((g) => g.runs.length > 0);
  return (
    <div className={`nb-answer ask-history${presence.closing ? " is-closing" : ""}`} role="dialog" aria-label={t("이전 질문")}>
      <div className="ask-history-head">
        <h3>{t("이전 질문")}</h3>
        <button type="button" className="btn-ghost ask-history-new" onClick={onNew}>
          <Icon name="plus" size={14} /> {t("새 대화")}
        </button>
        <Link className="btn-ghost ask-history-all" href="/runs">{t("실행 기록 전체")}</Link>
      </div>
      <div className="ask-history-body">
        {failed && <p className="error-text">{t("이전 질문을 불러오지 못했습니다.")}</p>}
        {!failed && sessions === null && <p className="hint">{t("불러오는 중…")}</p>}
        {!failed && sessions !== null && groups.length === 0 && <p className="hint">{t("아직 저장된 질문이 없습니다.")}</p>}
        {groups.map((g) => (
          <section key={g.session.id} className={`ask-history-session${g.session.id === sessionId ? " current" : ""}`}>
            {/* 질문이 하나뿐인 대화는 제목(=첫 질문)이 바로 아래 질문과 같아 두 번 보였다 — 여러 질문일 때만 제목(디자인 검토 2026-10-14) */}
            {(g.runs.length > 1 || g.session.id === sessionId) && (
              <p className="ask-history-title">
                {g.runs.length > 1 && g.session.title}
                {g.session.id === sessionId && <span className="hint">{g.runs.length > 1 ? " · " : ""}{t("지금 대화")}</span>}
              </p>
            )}
            <ul>
              {g.runs.map((r) => (
                <li key={r.id}>
                  <button type="button" onClick={() => onPick(r.id)}>
                    <span className={`ask-history-mark ${r.grounded ? "ok" : r.stop_reason === "error" ? "fail" : "abstain"}`} aria-hidden />
                    <span className="ask-history-q">{r.question}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

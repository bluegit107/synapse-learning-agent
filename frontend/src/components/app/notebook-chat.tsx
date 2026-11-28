"use client";

// 노트북 채팅 — 이 노트북 문서로만 찾는 학습 도우미(collection_id). Claude·NotebookLM식 대화 칸.
// 녹음 중이거나 방금 녹음이 있으면 '방금 말씀'을 붙여 물을 수 있다(최근 전사 조각을 질문에 함께 — 출처 구분은 다음 단계).
// 답은 검증을 통과한 문서 근거 블록 + 자료 밖 보충 블록 — 질문칸과 같은 부품을 쓴다.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { AgentProposals } from "@/components/agent-proposals";
import { AgentTrace } from "@/components/agent-trace";
import { ChatHistory, loadSession } from "@/components/app/chat-history";
import { LightModelNote, useLimitErrorText } from "@/components/app/usage-bar";
import { Icon } from "@/components/icon";
import { OutsideAnswer } from "@/components/outside-answer";
import { QAAnswer } from "@/components/qa-answer";
import { useT } from "@/i18n";
import { api, isConsentRequired } from "@/lib/api";
import { applyEvent, initialRun, partialResponse, type LiveRun } from "@/lib/assistant-stream";
import { cn } from "@/lib/cn";
import { formatClock, useRecorder } from "@/lib/recorder";
import type { TranscriptSegmentOut } from "@/lib/types";

// retry: 다시 보내면 달라질 수 있는 실패만(동의 없음·사용량 한도는 같은 답이라 숨김)
type Turn = { id: number; question: string; heard: string | null; run: LiveRun; busy: boolean; error: string | null; retry?: boolean };

const HEARD_SEGMENTS = 3;

export function NotebookChat({ notebookId, suggestions, onOpenSource, onOpenConcept, lastSegments, initialAsk }: {
  notebookId: string;
  onOpenConcept?: (entityId: string) => void; // '그래프에서 보기' — 옛 서재가 아니라 노트북 학습 지도로
  initialAsk?: string | null; // 로비 도우미가 넘긴 질문 — 열리자마자 한 번 묻는다
  suggestions: string[];
  onOpenSource: (sourceId: string, page: number) => void;
  lastSegments: TranscriptSegmentOut[]; // 이 노트북의 가장 최근 녹음 조각(녹음 중이면 실시간)
}) {
  const t = useT();
  const limitText = useLimitErrorText();
  const rec = useRecorder();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const [withHeard, setWithHeard] = useState(false);
  const [session, setSession] = useState<string | null>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const abort = useRef<AbortController | null>(null);
  const seq = useRef(0);
  useEffect(() => () => abort.current?.abort(), []);
  useEffect(() => {
    scroll.current?.scrollTo({ top: scroll.current.scrollHeight, behavior: "smooth" });
  }, [turns]);

  // 녹음·재생 중이면 그 녹음 조각만 — 첫 조각이 오기 전에 지난 녹음(다른 수업) 끝말을 '방금 말씀'으로 보이던 문제(11-16 재생 확인)
  const recording = rec.status !== "idle" && rec.collectionId === notebookId;
  const segs = (recording ? rec.segments : lastSegments).slice(-HEARD_SEGMENTS);

  const ask = async (text: string) => {
    const question = text.trim();
    if (!question || turns.some((x) => x.busy)) return; // 진행 중에 또 보내면 AbortController가 덮여 앞 질문을 못 끊는다
    const heard = withHeard && segs.length ? segs.map((s) => s.text).join(" ") : null;
    const full = heard ? `${question}\n\n[방금 강의 녹음] ${heard}`.slice(0, 1990) : question; // i18n-ignore — 모델에 보내는 표지
    const id = ++seq.current;
    setTurns((ts) => [...ts, { id, question, heard, run: initialRun(), busy: true, error: null }]);
    setQ("");
    abort.current = new AbortController();
    const update = (fn: (x: Turn) => Turn) => setTurns((ts) => ts.map((x) => (x.id === id ? fn(x) : x)));
    try {
      await api.assistantStream(full, (ev) => {
        update((x) => ({ ...x, run: applyEvent(x.run, ev) }));
        if (ev.event === "done" && typeof ev.data.session_id === "string") setSession(ev.data.session_id);
      }, abort.current.signal, session, notebookId);
    } catch (e) {
      if (abort.current?.signal.aborted) return; // 중지 두 번째 누름 — 받은 데까지가 부분 답
      const known = isConsentRequired(e) ? t("AI 처리 동의가 필요합니다") : limitText(e);
      update((x) => ({ ...x, error: known ?? t("답을 받지 못했어요."), retry: !known }));
    } finally {
      update((x) => ({ ...x, busy: false }));
    }
  };
  const askedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!initialAsk || askedRef.current === initialAsk) return;
    askedRef.current = initialAsk;
    void ask(initialAsk);
  }, [initialAsk]); // eslint-disable-line react-hooks/exhaustive-deps -- 넘겨받은 질문은 한 번만

  // 중지(옛 질문칸과 같은 방식) — 첫 누름은 서버에 중단 요청(찾은 근거로 정리해 답), 두 번째·시작 전이면 연결을 끊는다
  const busyTurn = turns.find((x) => x.busy);
  const [stopping, setStopping] = useState(false);
  const stop = async () => {
    if (!busyTurn) return;
    if (stopping || !busyTurn.run.runId) {
      abort.current?.abort();
      return;
    }
    setStopping(true);
    try {
      await api.cancelAssistantRun(busyTurn.run.runId);
    } catch {
      abort.current?.abort();
    }
  };
  useEffect(() => {
    if (!busyTurn) setStopping(false);
  }, [busyTurn]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void ask(q);
  };

  // 지난 대화 다시 열기 — 저장된 응답 그대로(LLM 다시 안 부름), 이어서 물으면 같은 대화로 묶인다
  const openPast = async (sid: string) => {
    abort.current?.abort();
    const past = await loadSession(sid).catch(() => []);
    setTurns(past.map((p) => ({ id: ++seq.current, question: p.question, heard: null, run: { ...initialRun(), final: p.response }, busy: false, error: null })));
    setSession(sid);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-none items-center justify-end gap-1 px-2 pt-1">
        <ChatHistory scope="notebook" collectionId={notebookId} current={session} onPick={(sid) => void openPast(sid)}
          onNew={() => {
            setTurns([]);
            setSession(null);
          }} />
      </div>
      <div ref={scroll} className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
        {turns.length === 0 ? (
          <div className="flex h-full flex-col justify-end gap-2 pb-2">
            {suggestions.slice(0, 3).map((s) => (
              <button key={s} type="button" onClick={() => void ask(s)}
                className="self-start rounded-full border border-line bg-surface px-3 py-1.5 text-left text-meta text-ink-muted hover:border-line-strong hover:text-ink">
                {s}
              </button>
            ))}
          </div>
        ) : (
          turns.map((x) => <TurnView key={x.id} turn={x} onOpenSource={onOpenSource} onOpenConcept={onOpenConcept}
            onRetry={busyTurn ? undefined : () => void ask(x.question)} />)
        )}
      </div>
      {segs.length > 0 && (
        <button type="button" onClick={() => setWithHeard((v) => !v)} aria-pressed={withHeard}
          className={cn("mx-3 mb-2 flex items-start gap-2 rounded-lg border px-3 py-2 text-left text-meta transition-colors",
            withHeard ? "border-agent/40 bg-agent-soft text-agent" : "border-line bg-paper text-ink-muted hover:border-line-strong")}>
          <Icon name="mic" size={14} />
          <span className="min-w-0 flex-1">
            <span className="mr-1.5 font-semibold tabular-nums">{recording ? t("방금 말씀") : t("최근 녹음")} · {formatClock(segs[segs.length - 1].t_end_ms)}</span>
            <span className="line-clamp-2">{segs.map((s) => s.text).join(" ")}</span>
          </span>
          <Icon name={withHeard ? "check" : "plus"} size={14} />
        </button>
      )}
      <form onSubmit={submit} className="mx-3 mb-3 flex items-end gap-2 rounded-xl border border-line bg-surface px-3 py-2 focus-within:border-line-strong">
        <textarea value={q} onChange={(e) => setQ(e.target.value)} rows={1} placeholder={t("이 노트북에 묻기")}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void ask(q);
            }
          }}
          className="max-h-40 min-h-6 flex-1 resize-none border-0 bg-transparent py-1 text-ui text-ink outline-none [field-sizing:content]" />
        {busyTurn ? (
          <button type="button" onClick={() => void stop()} aria-label={t("중단")} title={t("중단")}
            className="grid size-8 place-items-center rounded-md border border-line bg-surface text-ink">
            <Icon name="stop" size={16} />
          </button>
        ) : (
          <button type="submit" disabled={!q.trim()} aria-label={t("보내기")}
            className="grid size-8 place-items-center rounded-md border-0 bg-accent text-on-accent disabled:opacity-40">
            <Icon name="arrow-up" size={16} />
          </button>
        )}
      </form>
    </div>
  );
}

function TurnView({ turn, onOpenSource, onOpenConcept, onRetry }: {
  turn: Turn; onOpenSource: (sourceId: string, page: number) => void; onOpenConcept?: (entityId: string) => void; onRetry?: () => void;
}) {
  const t = useT();
  const shown = turn.run.final ?? (turn.run.claims.length || turn.run.supplement.length ? partialResponse(turn.run, "done") : null);
  const active = turn.run.items.find((i) => i.status === "active");
  // 서버가 실행 중 오류(error 이벤트)를 보냈다 — 빈 답 대신 오류와 다시 시도(받은 근거 문장은 위 부분 답으로 남는다)
  const serverFailed = !turn.busy && !turn.error && !!turn.run.error && !turn.run.final;
  return (
    <div className="mb-5">
      <div className="ml-auto mb-2 w-fit max-w-[85%] rounded-2xl rounded-br-md bg-sunken px-3.5 py-2 text-ui text-ink">
        {turn.question}
        {turn.heard && (
          <div className="mt-1 flex items-center gap-1 text-micro text-agent"><Icon name="mic" size={11} /> {t("방금 말씀 포함")}</div>
        )}
      </div>
      <div className="nbk-answer">
        {turn.busy && active && (
          <p role="status" className="hint flex items-center gap-1.5"><span className="size-1.5 animate-pulse rounded-full bg-ink-muted" />{t(active.active)}</p>
        )}
        {(turn.error || serverFailed) && (
          <p className="error-text flex items-center gap-2">
            {turn.error ?? t("답을 받지 못했어요.")}
            {(turn.retry || serverFailed) && onRetry && (
              <button type="button" onClick={onRetry} aria-label={t("다시 시도")} title={t("다시 시도")} className="btn-ghost"><Icon name="repeat" size={14} /></button>
            )}
          </p>
        )}
        <LightModelNote result={shown} />
        {shown?.grounded && <QAAnswer result={shown} onOpenSource={(sid, page) => onOpenSource(sid, page)} onPickEntity={onOpenConcept} />}
        {shown && !shown.grounded && !!shown.supplement?.length && (
          <p className="qa-outside-note"><Icon name="info" size={14} /> {t("자료에는 이 내용이 없습니다.")}</p>
        )}
        {shown && <OutsideAnswer supplement={shown.supplement ?? []} webSources={shown.web_sources ?? []} />}
        {!turn.busy && shown && !shown.grounded && !shown.supplement?.length && <p className="hint">{shown.answer}</p>}
        <AgentProposals items={turn.run.final?.proposals ?? turn.run.proposals} compact />
        {!turn.busy && turn.run.final && <AgentTrace result={turn.run.final} runLink />}
      </div>
    </div>
  );
}

"use client";

// 카드 복습 세션 — Anki식. 노트북 탭(components/app/notebook.tsx)과 /review 화면이 같이 쓴다. 카드 2종:
//   - 카드형(recall/cloze): 질문 → [답 보기](Space) → 답 → 평가 4버튼
//   - 객관식(mcq): 질문 → 보기 4개 중 선택(1~4) → 정오 표시 + 답 → 평가 4버튼(오답이면 "다시" 추천)
// 평가 버튼에는 FSRS가 계산한 다음 간격을 표시한다(백엔드가 fsrs 라이브러리로 미리 계산).
// 근거·개념 링크는 useNotebookNav — 노트북 안이면 그 노트북의 탭으로, 밖이면 /open을 거쳐 노트북으로(옛 화면으로 나가지 않는다, 2026-11-17).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "@/components/icon";
import { MathText } from "@/components/math-text";
import { tk, useT } from "@/i18n";
import type { T } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { StateBadge } from "@/components/graph/node-inspector";
import { useNotebookNav } from "@/lib/notebook-nav";
import type { PendingSession } from "@/lib/review-session";
import type { CardDue, ConceptLearningOut, FeedbackReason } from "@/lib/types";

/** 세션에 넣을 카드 — 없으면(null) 지금 복습할 카드(FSRS 순서) */
export type CardSessionSpec = { card_ids: string[]; label: string; source: PendingSession["source"] } | null;

type Rating = 1 | 2 | 3 | 4;
const RATINGS: { value: Rating; label: string; key: string }[] = [
  { value: 1, label: tk("다시"), key: "again" },
  { value: 2, label: tk("어려움"), key: "hard" },
  { value: 3, label: tk("좋음"), key: "good" },
  { value: 4, label: tk("쉬움"), key: "easy" },
];

function formatInterval(sec: number | undefined, t: T): string {
  if (sec === undefined) return "";
  if (sec < 60) return t("<1분");
  if (sec < 3600) return t("{n}분", { n: Math.round(sec / 60) });
  if (sec < 86400) return t("{n}시간", { n: Math.round(sec / 3600) });
  if (sec < 86400 * 30) return t("{n}일", { n: Math.round(sec / 86400) });
  if (sec < 86400 * 365) return t("{n}개월", { n: Math.round(sec / 86400 / 30) });
  return t("{n}년", { n: (sec / 86400 / 365).toFixed(1) });
}

// 보기 순서는 카드 id로 결정적으로 섞는다 — 다시 렌더해도 순서가 바뀌지 않게.
// 오답이 정답과 같은 문장이면 둘 다 "정답"으로 표시되므로 중복을 없애고, 키보드(1~4)로 닿게 4개까지만.
function shuffledOptions(card: CardDue): string[] {
  const opts = [...new Set([card.answer, ...(card.distractors ?? [])])].slice(0, 4);
  let seed = [...card.id].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
  for (let i = opts.length - 1; i > 0; i--) {
    seed = (seed * 1103515245 + 12345) >>> 0;
    const j = seed % (i + 1);
    [opts[i], opts[j]] = [opts[j], opts[i]];
  }
  return opts;
}

/** active=false면 키보드(Space·1~4)를 듣지 않는다 — 노트북은 연 탭을 숨겨 둔 채 살려 둔다 */
export function CardSession({ spec, onExit, active = true }: { spec: CardSessionSpec; onExit: () => void; active?: boolean }) {
  const t = useT();
  const nav = useNotebookNav();
  const specRef = useRef(spec);   // 처음 받은 세션만 — 다시 그려져도 카드가 다시 섞이지 않게
  const [queue, setQueue] = useState<CardDue[] | null>(null);
  const [total, setTotal] = useState(0);
  const [session, setSession] = useState<Omit<NonNullable<CardSessionSpec>, "card_ids"> | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [picked, setPicked] = useState<number | null>(null);
  const [done, setDone] = useState(0);
  const [missed, setMissed] = useState<{ id: string; label: string }[]>([]);
  // 세션 완료 화면: 걸린 시간과, 세션이 건드린 개념의 전후 학습 상태
  const [elapsedMs, setElapsedMs] = useState(0);
  const [before, setBefore] = useState<ConceptLearningOut[] | null>(null);
  const [after, setAfter] = useState<ConceptLearningOut[] | null>(null);
  const startedAtRef = useRef(0);
  const sessionIdsRef = useRef<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 표시용 번역 — 켜 두면 카드가 바뀌어도 유지한다. 채점·검증은 항상 원문 기준이다
  const [showTranslation, setShowTranslation] = useState(false);
  // 렌더를 트리거할 필요가 없는 순수 측정값이라 ref로 둔다(질문 표시~평가 클릭 latency).
  const shownAtRef = useRef<number>(0);
  // 채점 요청 중복 방지. state(busy)는 키 반복 입력 사이에 아직 갱신 전일 수 있어 ref로 막는다.
  const inFlightRef = useRef(false);

  // 가장 마지막으로 시작한 load만 화면에 반영한다(효과가 두 번 돌 때 늦게 끝난 쪽이 덮어쓰지 않게)
  const loadSeqRef = useRef(0);

  // override = "약한 것만 다시"처럼 이 화면이 직접 고른 카드들
  const load = useCallback(async (override?: { ids: string[]; label: string }) => {
    setError(null);
    const seq = ++loadSeqRef.current;
    try {
      // 코호트·고립 세션에서 넘어왔으면 그 카드들을 세션 순서대로, 아니면 일반 due 큐(FSRS 순서)
      const pending = override ? { source: "scoped" as const, card_ids: override.ids, label: override.label } : specRef.current;
      const cards = pending ? await api.cardsBatch(pending.card_ids) : await api.dueCards(50);
      if (seq !== loadSeqRef.current) return;
      setSession(pending ? { source: pending.source, label: pending.label } : null);
      setQueue(cards);
      setTotal(cards.length);
      setDone(0);
      setMissed([]);
      setRevealed(false);
      setPicked(null);
      setBefore(null);
      setAfter(null);
      shownAtRef.current = Date.now();
      startedAtRef.current = Date.now();
      sessionIdsRef.current = cards.map((c) => c.id);
      // 세션 전 개념 상태 — 끝났을 때 비교한다. 실패해도 복습은 그대로 된다
      if (cards.length) api.cardConcepts(sessionIdsRef.current).then(setBefore, () => setBefore([]));
    } catch {
      // 오류는 키로 두고 그릴 때 번역한다 — load가 언어에 의존하면 언어를 바꿀 때 세션이 다시 시작된다
      setError(tk("카드를 불러오지 못했습니다."));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const current = queue?.[0];
  const isMcq = current?.card_type === "mcq" && (current.distractors?.length ?? 0) > 0;
  const options = useMemo(() => (current && isMcq ? shuffledOptions(current) : []), [current, isMcq]);
  const pickedCorrect = picked !== null && options[picked] === current?.answer;
  const suggested: Rating | null = isMcq && revealed ? (pickedCorrect ? 3 : 1) : null;
  // 객관식을 틀렸으면 "다시"로만 기록한다 — 틀린 답을 "좋음"으로 넘기면 FSRS가 아는 것으로 배워 학습 추적이 무너진다
  const forceAgain = isMcq && revealed && !pickedCorrect;

  const rate = useCallback(
    async (rating: Rating) => {
      if (!current || !queue || inFlightRef.current) return;
      inFlightRef.current = true;
      setBusy(true);
      setError(null);
      const latencyMs = Date.now() - shownAtRef.current;
      let requeued: CardDue | null = null;
      try {
        await api.reviewCard(current.id, rating, latencyMs);
        if (rating === 1) {
          // Anki처럼 "다시"는 이번 세션 안에서 다시 나온다 — 새 FSRS 상태의 간격으로 다시 받아 뒤에 붙인다.
          requeued = (await api.cardsBatch([current.id]))[0] ?? null;
        }
      } catch {
        setError(tk("채점을 저장하지 못했습니다. 다시 눌러 주세요."));
        return;
      } finally {
        inFlightRef.current = false;
        setBusy(false);
      }
      if (rating === 1) {
        const label = current.context ?? current.question;
        setMissed((m) => (m.some((x) => x.id === current.id) ? m : [...m, { id: current.id, label }]));
      } else {
        setDone((n) => n + 1);
      }
      const rest = [...queue.slice(1), ...(requeued ? [requeued] : [])];
      setQueue(rest);
      if (rest.length === 0) {
        // 마지막 카드 — 걸린 시간과 세션 후 개념 상태
        setElapsedMs(Date.now() - startedAtRef.current);
        api.cardConcepts(sessionIdsRef.current).then(setAfter, () => setAfter([]));
      }
      setRevealed(false);
      setPicked(null);
      shownAtRef.current = Date.now();
    },
    [current, queue],
  );

  const pick = useCallback(
    (i: number) => {
      if (revealed || i >= options.length) return;
      setPicked(i);
      setRevealed(true);
    },
    [revealed, options.length],
  );

  // 키보드: Space 답 보기 · 1~4 (객관식은 보기 선택, 답 공개 후엔 평가)
  // Ctrl/Cmd+숫자(브라우저 탭 전환)·키 반복·입력칸 포커스는 무시한다 — 누르고 있으면 보기 선택 직후 채점까지 되던 문제.
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (!current || e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.code === "Space" && !revealed && !isMcq) {
        e.preventDefault();
        setRevealed(true);
        return;
      }
      const n = Number(e.key);
      if (n >= 1 && n <= 4) {
        if (!revealed && isMcq) pick(n - 1);
        else if (revealed && !(forceAgain && n !== 1)) void rate(n as Rating);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, current, revealed, isMcq, pick, rate, forceAgain]);

  if (error && queue === null) {
    return (
      <div className="review-done">
        <p className="error-text">{t(error)}</p>
        <button className="btn-secondary" type="button" onClick={() => void load()}>{t("다시 시도")}</button>
      </div>
    );
  }
  if (queue === null) return <p className="hint">{t("불러오는 중...")}</p>;

  if (!current) {
    if (done === 0) {
      return (
        <div className="review-done">
          <p>{t("지금 복습할 카드가 없습니다.")}</p>
          <div className="btn-row">
            <button className="btn" type="button" onClick={onExit}>{t("닫기")}</button>
          </div>
        </div>
      );
    }
    return (
      <SessionSummary
        done={done}
        elapsedMs={elapsedMs}
        missed={missed}
        before={before}
        after={after}
        onRetryWeak={() => void load({ ids: missed.map((m) => m.id), label: tk("잘 안 된 카드 다시") })}
        onExit={onExit}
      />
    );
  }

  const position = done + 1;
  return (
    <div className="review">
      <div className="review-session-head">
        <button type="button" className="btn-ghost" onClick={onExit} aria-label={t("복습 끝내기")}>
          <Icon name="arrow-left" size={14} /> {t("복습")}
        </button>
        {session && (
          <p className="review-session-label">
            {session.source === "cohort" ? t("노드군 복습 · {label}", { label: t(session.label) }) : t(session.label)}
          </p>
        )}
      </div>
      <div className="review-top">
        <span className="hint">{Math.min(position, total)} / {total}</span>
        <div className="review-progress"><div style={{ width: `${(done / Math.max(total, 1)) * 100}%` }} /></div>
        <span className={`card-kind ${isMcq ? "mcq" : "recall"}`}>{isMcq ? t("객관식") : t("카드")}</span>
      </div>

      <div className="review-card">
        {isMcq && <p className="review-question"><MathText text={current.question} /></p>}
        {current.display_translation && (
          <div>
            <button type="button" className="btn btn-ghost" onClick={() => setShowTranslation((v) => !v)}>
              {showTranslation ? t("번역 숨기기") : t("번역 보기")}
            </button>
            {showTranslation && (
              <div className="translation">
                <p className="mt-label">{t("기계번역, 미검증 — 원문이 기준입니다")}</p>
                <p>{current.display_translation.question}</p>
                {revealed && <p>→ {current.display_translation.answer}</p>}
                {isMcq && current.display_translation.distractors && !revealed && (
                  <p className="hint">{t("보기 번역은 답을 확인한 뒤 원문 보기와 함께 비교하세요.")}</p>
                )}
              </div>
            )}
          </div>
        )}

        {isMcq ? (
          <ol className="mcq-options">
            {options.map((opt, i) => {
              const isAnswer = opt === current.answer;
              const cls = !revealed
                ? "mcq-option"
                : isAnswer
                  ? "mcq-option correct"
                  : i === picked
                    ? "mcq-option wrong"
                    : "mcq-option faded";
              return (
                <li key={i}>
                  <button type="button" className={cls} onClick={() => pick(i)} disabled={revealed}>
                    <span className="mcq-key">{i + 1}</span>
                    <MathText text={opt} />
                  </button>
                </li>
              );
            })}
          </ol>
        ) : (
          // 뒤집는 카드(11-30, NotebookLM 비교) — 앞면 질문, 누르거나 Space로 뒤집으면 답. 카드가 바뀌면 key로 새로 그려 앞면부터(다음 답이 비치지 않게)
          <button key={`flip-${current.id}`} type="button" onClick={() => setRevealed(true)} disabled={revealed} aria-label={revealed ? undefined : t("답 보기")}
            className="grid w-full cursor-pointer border-0 bg-transparent p-0 text-left [perspective:1400px] disabled:cursor-default">
            <span className={cn("grid [grid-area:1/1] transition-transform duration-500 ease-soft [transform-style:preserve-3d] motion-reduce:transition-none",
              revealed && "[transform:rotateY(180deg)]")}>
              <span className="flex min-h-48 flex-col items-center justify-center gap-4 rounded-xl bg-sunken px-6 py-8 text-center [grid-area:1/1] [backface-visibility:hidden]">
                <span className="review-question"><MathText text={current.question} /></span>
                <span className="text-micro text-ink-faint">{t("눌러서 뒤집기")} <kbd>Space</kbd></span>
              </span>
              <span className="flex min-h-48 flex-col items-center justify-center gap-3 rounded-xl bg-sunken px-6 py-8 text-center [grid-area:1/1] [backface-visibility:hidden] [transform:rotateY(180deg)]">
                <span className="text-micro text-ink-faint"><MathText text={current.question} /></span>
                <span className="text-[17px] leading-relaxed text-ink"><MathText text={current.answer} /></span>
              </span>
            </span>
          </button>
        )}

        {revealed && isMcq && (
          <p className={pickedCorrect ? "mcq-verdict ok" : "mcq-verdict ng"}>
            {pickedCorrect ? t("정답입니다.") : t("틀렸습니다. 정답을 확인하고 '다시'를 누르세요 — 이번 세션에서 다시 나옵니다.")}
          </p>
        )}

        {/* 원문 보기는 노트북 안에만 있다 — 노트북 밖 자료의 카드는 갈 곳이 없어 단추를 두지 않는다 */}
        {revealed && current.source_id && current.collection_id && (
          <button type="button" className="review-source" onClick={() => nav.openSource(current.source_id!, current.page)}>
            {current.page ? t("원문 p.{n} 보기 →", { n: current.page }) : t("원문 보기 →")}
          </button>
        )}
        {revealed && <CardFeedback key={current.id} card={current} />}
      </div>

      {revealed && (
        <div className="rating-row">
          {RATINGS.map((r) => (
            <button
              key={r.value}
              type="button"
              className={`rate rate-${r.key}${suggested === r.value ? " suggested" : ""}`}
              onClick={() => void rate(r.value)}
              disabled={busy || (forceAgain && r.value !== 1)}
            >
              <span className="rate-interval">{formatInterval(current.intervals?.[String(r.value)], t)}</span>
              <span className="rate-label">{t(r.label)}</span>
              <kbd>{r.value}</kbd>
            </button>
          ))}
        </div>
      )}

      {error && <p className="error-text" role="alert">{t(error)}</p>}
      {current.context && <p className="review-context"><Icon name="graph" size={13} /> {current.context}</p>}
    </div>
  );
}

const REASONS: [FeedbackReason, string][] = [
  ["too_easy", tk("너무 쉬움")],
  ["too_hard", tk("너무 어려움")],
  ["ambiguous", tk("모호함")],
  ["off_material", tk("자료 밖")],
];

/** 카드 👍/👎 — 한 번 누르면 끝, 👎이면 이유 하나. 다시 누르면 지운다. 문서별 품질 측정값으로 모인다 */
function CardFeedback({ card }: { card: CardDue }) {
  const t = useT();
  const [vote, setVote] = useState<"up" | "down" | null>(card.feedback ?? null);
  const [reason, setReason] = useState<FeedbackReason | null>(null);
  const send = (v: "up" | "down" | null, r: FeedbackReason | null = null) => {
    setVote(v);
    setReason(r);
    void api.cardFeedback(card.id, v, r).catch(() => undefined);
  };
  return (
    <div data-ui className="mt-3 flex flex-wrap items-center gap-1.5 text-meta text-ink-muted">
      {(["up", "down"] as const).map((v) => (
        <button key={v} type="button" aria-pressed={vote === v} title={v === "up" ? t("도움이 됐어요") : t("별로예요")}
          onClick={() => send(vote === v ? null : v)}
          className={cn("grid size-8 place-items-center rounded-md bg-sunken hover:bg-line", vote === v && "bg-ink text-surface hover:bg-ink")}>
          <Icon name={v === "up" ? "thumbs-up" : "thumbs-down"} size={15} />
        </button>
      ))}
      {vote === "down" && REASONS.map(([r, label]) => (
        <button key={r} type="button" aria-pressed={reason === r} onClick={() => send("down", reason === r ? null : r)}
          className={cn("h-7 rounded-full bg-sunken px-2.5 hover:bg-line", reason === r && "bg-ink text-surface hover:bg-ink")}>
          {t(label)}
        </button>
      ))}
    </div>
  );
}

function duration(ms: number, t: T): string {
  const sec = Math.max(1, Math.round(ms / 1000));
  return sec < 60 ? t("{s}초", { s: sec }) : t("{m}분 {s}초", { m: Math.floor(sec / 60), s: sec % 60 });
}


// 세션 완료 — 숫자만 나열하지 말고 다음 행동을 준다. 개념 변화는 백엔드가 준 전후 값을 나란히 놓기만 한다
function SessionSummary({
  done,
  elapsedMs,
  missed,
  before,
  after,
  onRetryWeak,
  onExit,
}: {
  done: number;
  elapsedMs: number;
  missed: { id: string; label: string }[];
  before: ConceptLearningOut[] | null;
  after: ConceptLearningOut[] | null;
  onRetryWeak: () => void;
  onExit: () => void;
}) {
  const t = useT();
  const nav = useNotebookNav();
  const prev = new Map((before ?? []).map((c) => [c.id, c]));
  const changes = (after ?? [])
    .map((a) => ({ a, b: prev.get(a.id) }))
    // 상태가 바뀐 개념만 — 예측 회상 확률(%)은 보이지 않는다(측정값만)
    .filter(({ a, b }) => b && a.state !== b.state)
    .map(({ a, b }) => ({ a, b: b! }))
    .slice(0, 6);
  // 그래프에서 볼 곳: 아직 가장 약한 개념(없으면 첫 개념)
  const focus = (after ?? []).find((c) => c.state === "weak") ?? (after ?? [])[0];
  return (
    <div className="review-done session-summary">
      <h2>
        {t("{n}장 완료", { n: done })} <span className="hint">· {duration(elapsedMs, t)}</span>
      </h2>
      {missed.length > 0 ? (
        <p>
          {t("잘 안 된 것 {n}장 — {list}", { n: missed.length, list: missed.slice(0, 4).map((m) => m.label).join(", ") })}
          {missed.length > 4 ? ` ${t("외")}` : ""}
        </p>
      ) : (
        <p className="hint">{t("모두 기억해냈습니다.")}</p>
      )}

      {after === null ? (
        <p className="hint">{t("개념별 변화를 계산하는 중...")}</p>
      ) : changes.length > 0 ? (
        <ul className="concept-changes" aria-label={t("개념별 변화")}>
          {changes.map(({ a, b }) => (
            <li key={a.id}>
              <button type="button" onClick={() => nav.openConcept(a.id)}>{a.name}</button>
              <StateBadge state={b.state} />
              <span aria-hidden>→</span>
              <StateBadge state={a.state} />
            </li>
          ))}
        </ul>
      ) : null}

      <div className="btn-row">
        {missed.length > 0 && (
          <button className="btn" type="button" onClick={onRetryWeak}>
            {t("약한 것만 다시")}
          </button>
        )}
        {focus && (
          <button type="button" className={missed.length > 0 ? "btn-secondary" : "btn"} onClick={() => nav.openConcept(focus.id)}>
            {t("관계망에서 보기")}
          </button>
        )}
        <button className="btn-ghost" type="button" onClick={onExit}>
          {t("완료")}
        </button>
      </div>
    </div>
  );
}


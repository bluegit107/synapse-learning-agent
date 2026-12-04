"use client";

// 스튜디오 퀴즈 풀기 — NotebookLM·Quizlet처럼 한 문제씩. 보기 + '모르겠음'(찍기가 기록을 흐리지 않게),
// 고르면 바로 정오·풀이·원문 쪽. 끝나면 점수와 다시 풀기 · 틀린 것만 · 약한 것 위주 새 퀴즈(틀린 문항은 다시 쓰고 모자란 만큼만 만든다).
import { useEffect, useMemo, useState } from "react";
import { Icon } from "@/components/icon";
import { MathText } from "@/components/math-text";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { QuizItemOut, QuizOut } from "@/lib/types";

const DONT_KNOW = -1;

export function QuizPlayer({ quizId, onOpenSource, onWeak, onDone }: {
  quizId: string;
  onOpenSource?: (sourceId: string, page: number | null) => void;
  onWeak?: () => void;
  onDone?: () => void; // 풀이를 저장했다(스튜디오 목록 점수를 다시)
}) {
  const t = useT();
  const [quiz, setQuiz] = useState<QuizOut | null>(null);
  const [only, setOnly] = useState<string[] | null>(null); // 틀린 것만 다시
  const [i, setI] = useState(0);
  const [picked, setPicked] = useState<Record<string, number>>({});
  const [hintOpen, setHintOpen] = useState<string | null>(null);   // 힌트를 연 문항(0041)
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    setQuiz(null);
    api.getQuiz(quizId).then(setQuiz, () => setQuiz(null));
    setOnly(null);
    setI(0);
    setPicked({});
    setSaved(false);
  }, [quizId]);

  const items: QuizItemOut[] = useMemo(
    () => (quiz ? (only ? quiz.items.filter((x) => only.includes(x.id)) : quiz.items) : []), [quiz, only]);
  const done = items.length > 0 && i >= items.length;
  const wrongIds = items.filter((x) => x.id in picked && picked[x.id] !== x.answer_index).map((x) => x.id);
  const correct = items.filter((x) => picked[x.id] === x.answer_index).length;

  useEffect(() => {
    if (!done || saved || !quiz) return;
    setSaved(true);
    void api.submitQuiz(quiz.id, items.filter((x) => x.id in picked).map((x) => ({ item_id: x.id, choice: picked[x.id] })))
      .then(() => onDone?.(), () => undefined);
  }, [done, saved, quiz, items, picked, onDone]);

  const restart = (ids: string[] | null) => {
    setOnly(ids);
    setI(0);
    setPicked({});
    setSaved(false);
  };

  if (!quiz) return <div className="p-8 text-meta text-ink-faint">…</div>;

  if (done) {
    return (
      <div data-ui className="mx-auto max-w-reading px-6 py-10">
        <div className="mb-1 flex items-center gap-2 text-meta text-ink-muted"><Icon name="checklist" size={14} /> {quiz.title}</div>
        <div className="mb-6 font-serif text-display tabular-nums">{correct} / {items.length}</div>
        <ul className="mb-8 flex flex-col gap-1.5">
          {items.map((x, k) => {
            const ok = picked[x.id] === x.answer_index;
            return (
              <li key={x.id} className="flex items-start gap-2 text-meta">
                <span className={cn("mt-0.5 grid size-4 flex-none place-items-center rounded-full", ok ? "bg-state-familiar text-on-accent" : "bg-state-weak text-on-accent")}>
                  <Icon name={ok ? "check" : "x"} size={10} />
                </span>
                <span className="min-w-0 flex-1 text-ink">{k + 1}. {x.question}</span>
              </li>
            );
          })}
        </ul>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => restart(null)} className="flex items-center gap-1.5 rounded-md bg-sunken px-3 py-2 text-ui hover:bg-line">
            <Icon name="repeat" size={14} /> {t("다시 풀기")}
          </button>
          {wrongIds.length > 0 && (
            <button type="button" onClick={() => restart(wrongIds)} className="flex items-center gap-1.5 rounded-md bg-sunken px-3 py-2 text-ui hover:bg-line">
              <Icon name="x" size={14} /> {t("틀린 것만 ({n})", { n: wrongIds.length })}
            </button>
          )}
          {wrongIds.length > 0 && onWeak && (
            <button type="button" onClick={onWeak} className="flex items-center gap-1.5 rounded-md bg-accent px-3 py-2 text-ui text-on-accent">
              <Icon name="sparkle" size={14} /> {t("약한 것 위주 새 퀴즈")}
            </button>
          )}
        </div>
      </div>
    );
  }

  const x = items[i];
  const answered = x.id in picked;
  const choose = (c: number) => {
    if (!answered) setPicked((p) => ({ ...p, [x.id]: c }));
  };
  return (
    <div data-ui className="mx-auto flex max-w-reading flex-col px-6 py-8">
      <div className="mb-3 flex items-center gap-3 text-meta text-ink-muted">
        <span className="truncate">{quiz.title}</span>
        <span className="ml-auto tabular-nums">{i + 1} / {items.length}</span>
      </div>
      <div className="mb-6 h-1 overflow-hidden rounded-full bg-sunken">
        <div className="h-full bg-accent transition-[width] duration-(--dur-slow)" style={{ width: `${(i / items.length) * 100}%` }} />
      </div>
      <h2 className="mb-3 text-heading leading-snug text-ink"><MathText text={x.question} /></h2>
      {x.hint && !answered && (
        hintOpen === x.id ? (
          <p className="mb-4 rounded-xl bg-sunken px-4 py-2.5 text-meta text-ink-muted"><Icon name="lightbulb" size={13} /> <MathText text={x.hint} /></p>
        ) : (
          <button type="button" onClick={() => setHintOpen(x.id)} className="mb-4 flex w-fit items-center gap-1.5 rounded-full bg-sunken px-3 py-1 text-meta text-ink-muted hover:bg-line hover:text-ink">
            <Icon name="lightbulb" size={13} /> {t("힌트")}
          </button>
        )
      )}
      <div className="flex flex-col gap-2">
        {x.choices.map((c, k) => {
          const isAnswer = k === x.answer_index;
          const isPicked = picked[x.id] === k;
          return (
            <button key={k} type="button" onClick={() => choose(k)} disabled={answered}
              className={cn("flex items-center gap-3 rounded-xl border px-4 py-3 text-left text-body transition-colors",
                !answered && "border-line bg-surface hover:border-line-strong hover:bg-paper",
                answered && isAnswer && "border-state-familiar bg-state-familiar/10",
                answered && isPicked && !isAnswer && "border-state-weak bg-state-weak/10",
                answered && !isAnswer && !isPicked && "border-line opacity-60")}>
              <span className="grid size-6 flex-none place-items-center rounded-full bg-sunken text-[11px] leading-none font-semibold text-ink-muted">
                {String.fromCharCode(65 + k)}
              </span>
              <span className="min-w-0 flex-1">
                <MathText text={c} />
                {/* 답한 뒤에는 보기마다 왜 맞고 왜 틀린지(0041) — 예전 문항은 정답 풀이만 */}
                {answered && x.rationales?.[k] && (isAnswer || isPicked) && (
                  <span className="mt-1 block text-meta text-ink-muted"><MathText text={x.rationales[k]} /></span>
                )}
              </span>
            </button>
          );
        })}
        <button type="button" onClick={() => choose(DONT_KNOW)} disabled={answered}
          className={cn("rounded-xl border border-dashed px-4 py-2.5 text-left text-meta",
            answered && picked[x.id] === DONT_KNOW ? "border-state-weak text-state-weak" : "border-line text-ink-muted hover:bg-sunken",
            answered && picked[x.id] !== DONT_KNOW && "opacity-60")}>
          {t("모르겠음")}
        </button>
      </div>
      {answered && (
        <div className="mt-5 rounded-xl bg-sunken px-4 py-3 text-meta text-ink">
          <p className="whitespace-pre-wrap"><MathText text={x.explanation} /></p>
          {x.rationales && x.rationales.length === x.choices.length && (
            <details className="mt-2 text-ink-muted">
              <summary className="cursor-pointer select-none hover:text-ink">{t("다른 보기 해설")}</summary>
              <ul className="mt-1.5 space-y-1">
                {x.choices.map((c, k) => k !== x.answer_index && k !== picked[x.id] && (
                  <li key={k}><span className="font-semibold">{String.fromCharCode(65 + k)}.</span> <MathText text={x.rationales![k]} /></li>
                ))}
              </ul>
            </details>
          )}
          {onOpenSource && (
            <button type="button" onClick={() => onOpenSource(x.source_id, x.page)} className="mt-2 flex items-center gap-1 text-ink-muted hover:text-ink">
              <Icon name="file" size={13} /> {x.page ? t("원문 p.{n}", { n: x.page }) : t("원문")}
            </button>
          )}
        </div>
      )}
      <div className="mt-6 flex justify-end">
        <button type="button" onClick={() => setI((k) => k + 1)} disabled={!answered}
          className="flex items-center gap-1.5 rounded-md bg-accent px-4 py-2 text-ui text-on-accent disabled:opacity-40">
          {i + 1 === items.length ? t("결과") : t("다음")} <Icon name="arrow-right" size={14} />
        </button>
      </div>
    </div>
  );
}

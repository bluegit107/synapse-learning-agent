"use client";

// 모의고사 풀기(P0-3) — 시험지처럼 한 화면에 모든 문항(인쇄 가능), 시간 제한이 있으면 남은 시간. 제출 → 채점:
// 객관식·단답(표기 일치)은 바로, 서술형은 채점 기준을 체크해 스스로, 단답이 다르면 정답을 보고 '맞게 봄'을 고를 수 있다.
// 저장하면 점수와 틀린 문항, 그 개념의 카드 복습으로.
import { useEffect, useMemo, useState } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { useNotebookNav } from "@/lib/notebook-nav";
import { openScopedQuiz } from "@/lib/review-session";
import type { MockExamItemOut, MockExamOut, MockKind } from "@/lib/types";

const KIND_LABEL: Record<MockKind, string> = { mcq: tk("객관식"), short: tk("단답형"), essay: tk("서술형") };
const DIFF_LABEL = { easy: tk("쉬움"), medium: tk("보통"), hard: tk("어려움") } as const;

// 서버(core/mock_exam.short_correct)와 같은 규칙 — 띄어쓰기·문장부호·대소문자를 빼고 비교
const norm = (s: string) => s.replace(/[\s\-_.,·'"()[\]{}]+/g, "").toLowerCase();
const shortOk = (it: MockExamItemOut, text: string) => !!norm(text) && [it.answer, ...it.accept].some((a) => a.trim() && norm(a) === norm(text));

type Phase = "solve" | "grade" | "done";

export function MockExamPlayer({ examId, onOpenSource, onDone }: {
  examId: string;
  onOpenSource?: (sourceId: string, page: number | null) => void;
  onDone?: () => void;
}) {
  const t = useT();
  const nav = useNotebookNav();
  const [exam, setExam] = useState<MockExamOut | null>(null);
  const [phase, setPhase] = useState<Phase>("solve");
  const [choice, setChoice] = useState<Record<string, number>>({});
  const [text, setText] = useState<Record<string, string>>({});
  const [checks, setChecks] = useState<Record<string, boolean[]>>({});   // 서술형 채점 기준
  const [selfOk, setSelfOk] = useState<Record<string, boolean>>({});     // 단답 불일치 — 맞게 봄
  const [result, setResult] = useState<{ score: number; total: number } | null>(null);
  const [left, setLeft] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setExam(null);
    setPhase("solve");
    setChoice({});
    setText({});
    setChecks({});
    setSelfOk({});
    setResult(null);
    api.getMockExam(examId).then((e) => {
      setExam(e);
      setLeft(e.time_limit_min ? e.time_limit_min * 60 : null);
    }, () => setExam(null));
  }, [examId]);

  useEffect(() => {
    if (phase !== "solve" || left === null) return;
    if (left <= 0) {
      setPhase("grade");
      return;
    }
    const id = setTimeout(() => setLeft((x) => (x === null ? x : x - 1)), 1000);
    return () => clearTimeout(id);
  }, [phase, left]);

  const items = useMemo(() => exam?.items ?? [], [exam]);
  const scoreOf = (it: MockExamItemOut): number => {
    if (it.kind === "mcq") return choice[it.id] === it.answer_index ? 1 : 0;
    if (it.kind === "short") return shortOk(it, text[it.id] ?? "") || selfOk[it.id] ? 1 : 0;
    const c = checks[it.id] ?? [];
    return it.rubric.length ? c.filter(Boolean).length / it.rubric.length : 0;
  };

  if (!exam) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;

  const save = async () => {
    setNotice(null);
    try {
      const r = await api.submitMockExam(exam.id, items.map((it) => ({
        item_id: it.id,
        choice: it.kind === "mcq" ? (choice[it.id] ?? -1) : null,
        text: it.kind === "mcq" ? null : (text[it.id] ?? ""),
        self_score: it.kind === "mcq" ? null : scoreOf(it),
      })));
      setResult({ score: r.score, total: r.total });
      setPhase("done");
      onDone?.();
    } catch {
      setNotice(t("저장하지 못했어요."));
    }
  };
  const wrong = items.filter((it) => scoreOf(it) < 1);
  const review = async () => {
    const ids = [...new Set(wrong.flatMap((it) => it.entity_ids))];
    if (!ids.length || !(await openScopedQuiz({ entity_ids: ids, limit: 40 }, t("모의고사 틀린 개념"), nav.startCards)))
      setNotice(t("이 범위에는 아직 카드가 없습니다."));
  };
  const s = exam.style;
  const mm = left !== null ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : null;

  return (
    <div className="mock-exam mx-auto max-w-reading px-6 py-8">
      <header data-ui className="mb-6 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="min-w-0 flex-1 font-serif text-title">{exam.title}</h2>
        {phase === "solve" && mm && <span className={cn("text-ui font-semibold tabular-nums", (left ?? 0) < 300 && "text-state-weak")}>{mm}</span>}
        <button type="button" onClick={() => window.print()} aria-label={t("인쇄")} title={t("인쇄")}
          className="mock-noprint grid size-8 place-items-center rounded-md border border-line hover:bg-sunken"><Icon name="file" size={15} /></button>
        <p className="w-full text-meta text-ink-muted">
          {t("문항 {n}", { n: items.length })} · {t(KIND_LABEL.mcq)} {s.mcq}% · {t(KIND_LABEL.short)} {s.short}% · {t(KIND_LABEL.essay)} {s.essay}% · {t(DIFF_LABEL[s.difficulty])}
          {exam.from_past && ` · ${t("족보 반영")}`}
          {(s.tips.length > 0 || exam.hint) && (
            <InfoTip label={t("출제 경향")}>
              {exam.hint && <p>{exam.hint}</p>}
              {s.tips.map((x) => <p key={x}>· {x}</p>)}
            </InfoTip>
          )}
        </p>
      </header>

      {phase === "done" && result && (
        <section data-ui className="mock-noprint mb-6 flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface p-4">
          <span className="text-heading font-semibold tabular-nums">{Math.round(result.score * 10) / 10} / {result.total}</span>
          {wrong.length > 0 && (
            <button type="button" onClick={() => void review()} className="ml-auto rounded-md bg-accent px-3 py-1.5 text-meta text-on-accent">
              {t("틀린 개념 카드 복습")}
            </button>
          )}
        </section>
      )}
      {notice && <p className="error-text mb-4" role="alert">{notice}</p>}

      <ol className="flex flex-col gap-6">
        {items.map((it, i) => {
          const grading = phase !== "solve";
          const got = scoreOf(it);
          return (
            <li key={it.id} className={cn("rounded-xl border border-line bg-surface p-4", grading && (got >= 1 ? "border-state-mastered/50" : got > 0 ? "border-state-due/50" : "border-state-weak/50"))}>
              <div className="mb-2 flex items-start gap-2">
                <span className="text-ui font-semibold tabular-nums">{i + 1}.</span>
                <p className="min-w-0 flex-1 whitespace-pre-wrap text-body">{it.question}</p>
                <span className="text-micro text-ink-faint">{t(KIND_LABEL[it.kind])}</span>
              </div>
              {it.kind === "mcq" && (
                <div className="flex flex-col gap-1.5 pl-6">
                  {it.choices.map((c, k) => (
                    <label key={k} className={cn("flex items-start gap-2 rounded-md px-2 py-1 text-body",
                      grading && k === it.answer_index && "bg-state-mastered/10", grading && choice[it.id] === k && k !== it.answer_index && "bg-state-weak/10")}>
                      <input type="radio" name={it.id} disabled={grading} checked={choice[it.id] === k} onChange={() => setChoice((x) => ({ ...x, [it.id]: k }))} />
                      <span>{["①", "②", "③", "④"][k]} {c}</span>
                    </label>
                  ))}
                </div>
              )}
              {it.kind === "short" && (
                <input value={text[it.id] ?? ""} disabled={grading} onChange={(e) => setText((x) => ({ ...x, [it.id]: e.target.value }))}
                  className="ml-6 w-[calc(100%-1.5rem)] rounded-md border border-line bg-paper px-3 py-2 text-body outline-none focus:border-line-strong" />
              )}
              {it.kind === "essay" && (
                <textarea value={text[it.id] ?? ""} disabled={grading} rows={5} onChange={(e) => setText((x) => ({ ...x, [it.id]: e.target.value }))}
                  className="ml-6 w-[calc(100%-1.5rem)] resize-y rounded-md border border-line bg-paper px-3 py-2 text-body outline-none focus:border-line-strong" />
              )}
              {grading && (
                <div data-ui className="mt-3 ml-6 flex flex-col gap-2 border-t border-line pt-3 text-meta">
                  {it.kind !== "mcq" && <p><span className="font-semibold">{t("정답")}</span> {it.answer}</p>}
                  {it.kind === "short" && !shortOk(it, text[it.id] ?? "") && (
                    <label className="flex items-center gap-2">
                      <input type="checkbox" disabled={phase === "done"} checked={!!selfOk[it.id]} onChange={(e) => setSelfOk((x) => ({ ...x, [it.id]: e.target.checked }))} />
                      {t("맞게 봄")}
                    </label>
                  )}
                  {it.kind === "essay" && it.rubric.map((r, k) => (
                    <label key={k} className="flex items-start gap-2">
                      <input type="checkbox" disabled={phase === "done"} checked={!!checks[it.id]?.[k]}
                        onChange={(e) => setChecks((x) => {
                          const c = [...(x[it.id] ?? it.rubric.map(() => false))];
                          c[k] = e.target.checked;
                          return { ...x, [it.id]: c };
                        })} />
                      <span>{r}</span>
                    </label>
                  ))}
                  <p className="text-ink-muted">{it.explanation}</p>
                  {it.source_id && it.page && onOpenSource && (
                    <button type="button" onClick={() => onOpenSource(it.source_id!, it.page)} className="w-fit text-ink-muted underline">p.{it.page}</button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>

      <div data-ui className="mock-noprint mt-6 flex justify-end">
        {phase === "solve" && <button type="button" onClick={() => setPhase("grade")} className="rounded-md bg-accent px-4 py-2 text-ui text-on-accent">{t("제출")}</button>}
        {phase === "grade" && <button type="button" onClick={() => void save()} className="rounded-md bg-accent px-4 py-2 text-ui text-on-accent">{t("채점 저장")}</button>}
      </div>
    </div>
  );
}

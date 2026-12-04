"use client";

// 스튜디오 — NotebookLM의 Studio 칸을 따른다: 만들 수 있는 결과물 타일 + 만든 것 목록. 결과물은 가운데 칸에서 연다.
// 모든 생성물은 누르면 만든다: 타일 → 옵션·예상 사용량(통합 AI 사용량 막대) → 만들기. 미리 만들어 두지 않는다.
// 모두 실제로 돈다(11-28 -7, mock 없음): 퀴즈(풀이 먼저 확정한 객관식), 플래시카드(노트북 범위 FSRS 세션), 마인드맵(개념 지도 탭),
// 모의고사(족보·출제 경향 메모는 선택), 학습 가이드·브리핑·인포그래픽·오디오 개요·영상 개요(서버 생성 + 인용 검증, 소리는 브라우저 음성 합성).
import { useEffect, useState } from "react";
import { MockExamPlayer } from "@/components/app/mock-exam-player";
import { QuizPlayer } from "@/components/app/quiz-player";
import { StudioDocView } from "@/components/app/studio-doc-view";
import { LimitNotice, UsageBar, useUsageLimits } from "@/components/app/usage-bar";
import { Icon, type IconName } from "@/components/icon";
import { tk, useT } from "@/i18n";
import { api, ApiError, isConsentRequired } from "@/lib/api";
import { cn } from "@/lib/cn";
import { useNotebookNav } from "@/lib/notebook-nav";
import { openScopedQuiz } from "@/lib/review-session";
import type { MockExamOut, QuizOut, StudioDocKind, StudioDocOut } from "@/lib/types";

export type StudioKind = StudioDocKind | "mindmap" | "quiz" | "flashcards" | "mock";

export interface StudioOutput {
  id: string;
  kind: StudioKind;
  title: string;
  at: number;
  quizId?: string; // 서버 퀴즈(kind = quiz)
  examId?: string; // 서버 모의고사(kind = mock)
  docId?: string; // 서버 스튜디오 결과물(가이드·브리핑·인포그래픽·오디오·영상)
  score?: string; // 마지막 풀이 "3/5"
}

export function quizOutput(q: QuizOut): StudioOutput {
  return { id: q.id, kind: "quiz", title: q.title, at: Date.parse(q.created_at), quizId: q.id,
    score: q.last_total ? `${q.last_correct}/${q.last_total}` : undefined };
}

export function mockOutput(e: MockExamOut): StudioOutput {
  return { id: e.id, kind: "mock", title: e.title, at: Date.parse(e.created_at), examId: e.id,
    score: e.last_score !== null ? `${Math.round(e.last_score * 10) / 10}/${e.n}` : undefined };
}

export function docOutput(d: StudioDocOut): StudioOutput {
  return { id: d.id, kind: d.kind, title: d.title, at: Date.parse(d.created_at), docId: d.id };
}
const DOC_KINDS: StudioKind[] = ["guide", "briefing", "infographic", "slides", "audio", "video"];

const TILES: { kind: StudioKind; icon: IconName; label: string }[] = [
  { kind: "guide", icon: "book", label: tk("학습 가이드") },
  { kind: "briefing", icon: "note", label: tk("브리핑") },
  { kind: "infographic", icon: "image", label: tk("인포그래픽") },
  { kind: "slides", icon: "board", label: tk("슬라이드") },
  { kind: "audio", icon: "headphones", label: tk("오디오 개요") },
  { kind: "video", icon: "video", label: tk("영상 개요") },
  { kind: "mindmap", icon: "graph", label: tk("마인드맵") },
  { kind: "flashcards", icon: "cards", label: tk("플래시카드") },
  { kind: "quiz", icon: "checklist", label: tk("퀴즈") },
  { kind: "mock", icon: "pencil", label: tk("모의고사") },
];

export const STUDIO_LABEL: Record<StudioKind, string> = Object.fromEntries(TILES.map((x) => [x.kind, x.label])) as Record<StudioKind, string>;
export const STUDIO_ICON: Record<StudioKind, IconName> = Object.fromEntries(TILES.map((x) => [x.kind, x.icon])) as Record<StudioKind, IconName>;

const QUIZ_SIZES = [5, 10, 20];
const MOCK_SIZES = [10, 15, 20];
const MOCK_TIMES: [number, string][] = [[0, tk("시간 제한 없음")], [50, "50′"], [75, "75′"], [100, "100′"]];
const NO_AI: StudioKind[] = ["mindmap", "flashcards"]; // 만들어 둔 것을 여는 것 — 사용량 없음

export function Studio({ notebookId, onOpen, onMindmap, refreshKey = 0 }: {
  notebookId: string;
  onOpen: (o: StudioOutput) => void;
  onMindmap: () => void;
  refreshKey?: unknown; // 바뀌면 퀴즈 목록·사용량을 다시(풀고 돌아왔을 때)
}) {
  const t = useT();
  const nav = useNotebookNav();
  const [busy, setBusy] = useState<StudioKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [picking, setPicking] = useState<StudioKind | null>(null);
  const [n, setN] = useState(10);
  const [focus, setFocus] = useState<"all" | "weak">("all");
  const [quizzes, setQuizzes] = useState<StudioOutput[]>([]);
  const [exams, setExams] = useState<StudioOutput[]>([]);
  const [docs, setDocs] = useState<StudioOutput[]>([]);
  const [mockN, setMockN] = useState(15);
  const [mockTime, setMockTime] = useState(0);
  const [hint, setHint] = useState("");
  const [past, setPast] = useState<File | null>(null);
  const [tick, setTick] = useState(0);
  const limits = useUsageLimits(`${tick}:${String(refreshKey)}`);
  useEffect(() => {
    api.listQuizzes(notebookId).then((qs) => setQuizzes(qs.map(quizOutput)), () => setQuizzes([]));
    api.listMockExams(notebookId).then((es) => setExams(es.map(mockOutput)), () => setExams([]));
    api.listStudioDocs(notebookId).then((ds) => setDocs(ds.map(docOutput)), () => setDocs([]));
  }, [notebookId, tick, refreshKey]);
  const hasWrong = quizzes.some((q) => q.score && q.score.split("/")[0] !== q.score.split("/")[1]);

  // Anki 덱(.apkg) — 노트북 카드 전부, 근거 쪽은 뒷면에(11-30, NotebookLM 비교)
  const exportAnki = async () => {
    setNotice(null);
    try {
      const bytes = await api.cardsAnki(notebookId);
      const url = URL.createObjectURL(new Blob([bytes], { type: "application/apkg" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = "synapse-flashcards.apkg";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setNotice(t("내려받지 못했습니다."));
    }
  };

  const make = async (kind: StudioKind) => {
    setNotice(null);
    setPicking(null);
    if (kind === "mindmap") return onMindmap();
    if (kind === "flashcards") {
      const ok = await openScopedQuiz({ collection_id: notebookId }, t(STUDIO_LABEL[kind]), nav.startCards);
      if (!ok) setNotice(t("플래시카드 0장"));
      return;
    }
    setBusy(kind);
    try {
      if (kind === "quiz") {
        const q = await api.createQuiz({ collection_id: notebookId, n, focus });
        setTick((x) => x + 1);
        onOpen(quizOutput(q));
        return;
      }
      if (kind === "mock") {
        const e = await api.createMockExam({ collection_id: notebookId, n: mockN, hint, time_limit_min: mockTime || null, file: past });
        setTick((x) => x + 1);
        setPast(null);
        onOpen(mockOutput(e));
        return;
      }
      if (DOC_KINDS.includes(kind)) {
        const d = await api.createStudioDoc(notebookId, kind as StudioDocKind);
        setTick((x) => x + 1);
        onOpen(docOutput(d));
      }
    } catch (e) {
      if (isConsentRequired(e)) setNotice(t("AI 처리 동의가 필요합니다"));
      else if (e instanceof ApiError && e.status === 429) setNotice(t("사용량 한도"));
      else if (e instanceof ApiError && e.status === 409) setNotice(t("처리된 자료 없음"));
      else if (e instanceof ApiError && e.status === 422 && kind === "mock") setNotice(e.message);
      else setNotice(t("만들지 못했어요"));
    } finally {
      setBusy(null);
    }
  };

  const est = picking === "quiz" && limits ? Math.max(0.1, (limits.unit_pct.quiz_item ?? 0) * n) : null;
  const list = [...quizzes, ...exams, ...docs].sort((a, b) => b.at - a.at);

  return (
    <div data-ui className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-4">
      <UsageBar limits={limits} className="mb-4" />
      <div className="grid grid-cols-2 gap-2">
        {TILES.map((x) => (
          <button key={x.kind} type="button" disabled={busy !== null}
            onClick={() => (NO_AI.includes(x.kind) ? void make(x.kind) : setPicking((p) => (p === x.kind ? null : x.kind)))}
            className={cn("flex items-center gap-2 rounded-xl border bg-surface px-3 py-3 text-left text-meta text-ink hover:border-line-strong hover:bg-paper disabled:opacity-60",
              picking === x.kind ? "border-line-strong" : "border-line")}>
            <span className="grid size-7 place-items-center rounded-md bg-sunken text-ink-muted">
              <Icon name={busy === x.kind ? "clock" : x.icon} size={15} className={busy === x.kind ? "animate-pulse" : undefined} />
            </span>
            <span className="min-w-0 flex-1 truncate">{t(x.label)}</span>
          </button>
        ))}
      </div>
      <button type="button" onClick={() => void exportAnki()} disabled={busy !== null}
        className="mt-2 flex items-center gap-1.5 self-end rounded-md px-2 py-1 text-micro text-ink-muted hover:bg-sunken hover:text-ink">
        <Icon name="upload" size={12} className="rotate-180" /> {t("플래시카드 Anki로 내려받기")}
      </button>
      {picking && (
        <div className="mt-3 rounded-xl bg-paper p-3">
          <div className="mb-2 flex items-center gap-2 text-meta font-semibold">
            <Icon name={STUDIO_ICON[picking]} size={14} /> {t(STUDIO_LABEL[picking])}
          </div>
          {picking === "quiz" && (
            <div className="mb-3 flex flex-col gap-2">
              <Segmented value={n} options={QUIZ_SIZES.map((v) => [v, t("{n}문항", { n: v })])} onChange={setN} />
              <Segmented value={focus} onChange={setFocus}
                options={[["all", t("전체")], ...(hasWrong ? [["weak", t("틀린 것 위주")] as ["weak", string]] : [])]} />
            </div>
          )}
          {picking === "mock" && (
            <div className="mb-3 flex flex-col gap-2">
              <Segmented value={mockN} options={MOCK_SIZES.map((v) => [v, t("{n}문항", { n: v })])} onChange={setMockN} />
              <Segmented value={mockTime} options={MOCK_TIMES.map(([v, l]) => [v, t(l)])} onChange={setMockTime} />
              <textarea value={hint} onChange={(e) => setHint(e.target.value.slice(0, 1000))} rows={3}
                placeholder={t("출제 경향(선택) — 예: 서술형 3문제, 계산 위주, 증명은 안 나옴")}
                className="resize-y rounded-lg bg-surface px-2.5 py-2 text-meta outline-none focus-visible:ring-2 focus-visible:ring-focus" />
              <label className="flex cursor-pointer items-center gap-2 rounded-md border border-dashed border-line px-2.5 py-2 text-meta text-ink-muted hover:border-line-strong">
                <Icon name="upload" size={14} />
                <span className="min-w-0 flex-1 truncate">{past ? past.name : t("족보 파일(선택)")}</span>
                {past && <button type="button" onClick={(e) => { e.preventDefault(); setPast(null); }} aria-label={t("빼기")}><Icon name="x" size={12} /></button>}
                <input type="file" hidden accept=".pdf,.docx,.txt,.md" onChange={(e) => setPast(e.target.files?.[0] ?? null)} />
              </label>
            </div>
          )}
          <LimitNotice limits={limits} className="mb-2" />
          <div className="flex items-center gap-2">
            <span className="text-micro text-ink-faint tabular-nums" title={t("5시간 사용량 중 예상")}>
              {est !== null ? `≈ ${est < 1 ? est.toFixed(1) : Math.round(est)}%` : ""}
            </span>
            <button type="button" onClick={() => setPicking(null)} className="ml-auto rounded-md px-3 py-1.5 text-meta text-ink-muted hover:bg-sunken">{t("취소")}</button>
            <button type="button" onClick={() => void make(picking)} disabled={!!limits?.blocked}
              className="rounded-md bg-accent px-3 py-1.5 text-meta text-on-accent disabled:opacity-40">{t("만들기")}</button>
          </div>
        </div>
      )}
      {notice && (
        <p className="mt-3 text-meta text-ink-muted">
          {notice}
          {notice === t("AI 처리 동의가 필요합니다") && <a href="/consent" className="ml-2 underline">{t("동의 화면")}</a>}
        </p>
      )}
      {list.length > 0 && (
        <div className="mt-5">
          <div className="mb-2 text-micro font-semibold text-ink-faint">{t("만든 것")}</div>
          <ul className="flex flex-col gap-1">
            {list.map((o) => (
              <li key={o.id}>
                <button type="button" onClick={() => onOpen(o)} className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-meta hover:bg-sunken">
                  <Icon name={STUDIO_ICON[o.kind]} size={14} />
                  <span className="min-w-0 flex-1 truncate">{o.title}</span>
                  {o.score && <span className="text-micro text-ink-muted tabular-nums">{o.score}</span>}
                  <span className="text-micro text-ink-faint">{new Date(o.at).toLocaleDateString()}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function Segmented<V extends string | number>({ value, options, onChange }: {
  value: V; options: [V, string][]; onChange: (v: V) => void;
}) {
  return (
    <div className="flex rounded-md bg-sunken p-0.5">
      {options.map(([v, label]) => (
        <button key={String(v)} type="button" onClick={() => onChange(v)}
          className={cn("flex-1 rounded-[5px] px-2 py-1 text-meta", value === v ? "bg-surface text-ink shadow-[0_1px_2px_rgb(0_0_0/0.08)]" : "text-ink-muted")}>
          {label}
        </button>
      ))}
    </div>
  );
}

// 가운데 칸의 결과물 보기 — 종류마다 자기 화면
export function StudioView({ output, onOpenSource, onWeak, onDone }: {
  output: StudioOutput;
  onOpenSource?: (sourceId: string, page: number | null) => void;
  onWeak?: () => void;
  onDone?: () => void;
}) {
  if (output.examId) return <MockExamPlayer examId={output.examId} onOpenSource={onOpenSource} onDone={onDone} />;
  if (output.quizId) return <QuizPlayer quizId={output.quizId} onOpenSource={onOpenSource} onWeak={onWeak} onDone={onDone} />;
  if (output.docId) return <StudioDocView docId={output.docId} onOpenSource={onOpenSource} />;
  return null;
}

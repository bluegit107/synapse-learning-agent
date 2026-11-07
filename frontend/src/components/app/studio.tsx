"use client";

// 스튜디오 — NotebookLM의 Studio 칸을 따른다: 만들 수 있는 결과물 타일 + 만든 것 목록. 결과물은 가운데 칸에서 연다.
// 모든 생성물은 누르면 만든다: 타일 → 옵션·예상 사용량(통합 AI 사용량 막대) → 만들기. 미리 만들어 두지 않는다.
// 지금 진짜로 도는 것: 퀴즈(서버 생성 — 풀이 먼저 확정한 객관식, 틀린 것은 다시 써서 비용 0), 플래시카드(노트북 범위 FSRS 세션),
// 마인드맵(노트북 개념 지도 탭). 학습 가이드·브리핑·오디오·영상 개요는 화면 배치용 mock — 실제 생성은.
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { QuizPlayer } from "@/components/app/quiz-player";
import { LimitNotice, UsageBar, useUsageLimits } from "@/components/app/usage-bar";
import { Icon, type IconName } from "@/components/icon";
import { tk, useT } from "@/i18n";
import { api, ApiError, isConsentRequired } from "@/lib/api";
import { cn } from "@/lib/cn";
import { openScopedQuiz } from "@/lib/review-session";
import type { QuizOut, SourceDocumentOut } from "@/lib/types";

export type StudioKind = "guide" | "briefing" | "audio" | "video" | "mindmap" | "quiz" | "flashcards";

export interface StudioOutput {
  id: string;
  kind: StudioKind;
  title: string;
  at: number;
  body: string[]; // 단락(mock)
  quizId?: string; // 서버 퀴즈(kind = quiz)
  score?: string; // 마지막 풀이 "3/5"
}

export function quizOutput(q: QuizOut): StudioOutput {
  return { id: q.id, kind: "quiz", title: q.title, at: Date.parse(q.created_at), body: [], quizId: q.id,
    score: q.last_total ? `${q.last_correct}/${q.last_total}` : undefined };
}

const TILES: { kind: StudioKind; icon: IconName; label: string }[] = [
  { kind: "guide", icon: "book", label: tk("학습 가이드") },
  { kind: "briefing", icon: "note", label: tk("브리핑") },
  { kind: "audio", icon: "headphones", label: tk("오디오 개요") },
  { kind: "video", icon: "video", label: tk("영상 개요") },
  { kind: "mindmap", icon: "graph", label: tk("마인드맵") },
  { kind: "flashcards", icon: "cards", label: tk("플래시카드") },
  { kind: "quiz", icon: "checklist", label: tk("퀴즈") },
];

export const STUDIO_LABEL: Record<StudioKind, string> = Object.fromEntries(TILES.map((x) => [x.kind, x.label])) as Record<StudioKind, string>;
export const STUDIO_ICON: Record<StudioKind, IconName> = Object.fromEntries(TILES.map((x) => [x.kind, x.icon])) as Record<StudioKind, IconName>;

const key = (nb: string) => `synapse.studio.${nb}`;

function mockBody(kind: StudioKind, docs: SourceDocumentOut[]): string[] {
  const names = docs.map((d) => d.filename.replace(/\.[^.]+$/, ""));
  const goals = [...new Set(docs.flatMap((d) => d.doc_profile?.goals ?? []))].slice(0, 5);
  const terms = [...new Set(docs.flatMap((d) => d.doc_profile?.glossary?.map((g) => g.term) ?? []))].slice(0, 8);
  const list = (xs: string[]) => xs.map((x) => `· ${x}`).join("\n");
  switch (kind) {
    case "guide":
      return [`자료 ${names.length}개`, list(names), goals.length ? `목표\n${list(goals)}` : "", terms.length ? `핵심 용어\n${list(terms)}` : ""].filter(Boolean); // i18n-ignore — mock 생성 내용(모델 출력 자리)
    case "briefing":
      return [`${names[0] ?? "자료"} 외 ${Math.max(0, names.length - 1)}개 자료의 요점`, terms.length ? list(terms) : list(names)]; // i18n-ignore — mock 생성 내용(모델 출력 자리)
    case "audio":
      return ["진행자 A: 오늘은 이 노트북의 자료를 함께 훑어볼게요.", `진행자 B: 먼저 ${names[0] ?? "첫 자료"}부터 볼까요?`, // i18n-ignore — mock 생성 내용(모델 출력 자리)
        terms.length ? `진행자 A: 핵심 용어는 ${terms.slice(0, 3).join(", ")}예요.` : "진행자 A: 핵심 개념을 차례로 짚어 볼게요."]; // i18n-ignore — mock 생성 내용(모델 출력 자리)
    case "video":
      return names.slice(0, 5).map((n, i) => `슬라이드 ${i + 1} — ${n}`); // i18n-ignore — mock 생성 내용(모델 출력 자리)
    default:
      return [];
  }
}

function newOutput(kind: StudioKind, title: string, body: string[]): StudioOutput {
  const at = Date.now();
  return { id: `${kind}-${at}`, kind, title, at, body };
}

const QUIZ_SIZES = [5, 10, 20];
const NO_AI: StudioKind[] = ["mindmap", "flashcards"]; // 만들어 둔 것을 여는 것 — 사용량 없음

export function Studio({ notebookId, docs, outputs, setOutputs, onOpen, onMindmap, refreshKey = 0 }: {
  notebookId: string;
  docs: SourceDocumentOut[];
  outputs: StudioOutput[];
  setOutputs: (fn: (o: StudioOutput[]) => StudioOutput[]) => void;
  onOpen: (o: StudioOutput) => void;
  onMindmap: () => void;
  refreshKey?: unknown; // 바뀌면 퀴즈 목록·사용량을 다시(풀고 돌아왔을 때)
}) {
  const t = useT();
  const router = useRouter();
  const [busy, setBusy] = useState<StudioKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [picking, setPicking] = useState<StudioKind | null>(null);
  const [n, setN] = useState(10);
  const [focus, setFocus] = useState<"all" | "weak">("all");
  const [quizzes, setQuizzes] = useState<StudioOutput[]>([]);
  const [tick, setTick] = useState(0);
  const limits = useUsageLimits(`${tick}:${String(refreshKey)}`);
  useEffect(() => {
    api.listQuizzes(notebookId).then((qs) => setQuizzes(qs.map(quizOutput)), () => setQuizzes([]));
  }, [notebookId, tick, refreshKey]);
  const hasWrong = quizzes.some((q) => q.score && q.score.split("/")[0] !== q.score.split("/")[1]);

  const make = async (kind: StudioKind) => {
    setNotice(null);
    setPicking(null);
    if (kind === "mindmap") return onMindmap();
    if (kind === "flashcards") {
      const ok = await openScopedQuiz({ collection_id: notebookId }, t(STUDIO_LABEL[kind]), router.push);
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
      await new Promise((r) => setTimeout(r, 900)); // mock 생성 — 진행 표시 자리
      const o = newOutput(kind, t(STUDIO_LABEL[kind]), mockBody(kind, docs));
      setOutputs((xs) => [o, ...xs]);
      onOpen(o);
    } catch (e) {
      if (isConsentRequired(e)) setNotice(t("AI 처리 동의가 필요합니다"));
      else if (e instanceof ApiError && e.status === 429) setNotice(t("사용량 한도"));
      else if (e instanceof ApiError && e.status === 409) setNotice(t("처리된 자료 없음"));
      else setNotice(t("만들지 못했어요"));
    } finally {
      setBusy(null);
    }
  };

  const est = picking === "quiz" && limits ? Math.max(0.1, (limits.unit_pct.quiz_item ?? 0) * n) : null;
  const list = [...quizzes, ...outputs.filter((o) => !o.quizId)].sort((a, b) => b.at - a.at);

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
      {picking && (
        <div className="mt-3 rounded-xl border border-line bg-paper p-3">
          <div className="mb-2 flex items-center gap-2 text-meta font-semibold">
            <Icon name={STUDIO_ICON[picking]} size={14} /> {t(STUDIO_LABEL[picking])}
            {picking !== "quiz" && <span className="rounded-sm bg-sunken px-1.5 text-micro font-normal text-ink-muted">mock</span>}
          </div>
          {picking === "quiz" && (
            <div className="mb-3 flex flex-col gap-2">
              <Segmented value={n} options={QUIZ_SIZES.map((v) => [v, t("{n}문항", { n: v })])} onChange={setN} />
              <Segmented value={focus} onChange={setFocus}
                options={[["all", t("전체")], ...(hasWrong ? [["weak", t("틀린 것 위주")] as ["weak", string]] : [])]} />
            </div>
          )}
          {picking === "quiz" && <LimitNotice limits={limits} className="mb-2" />}
          <div className="flex items-center gap-2">
            <span className="text-micro text-ink-faint tabular-nums" title={t("5시간 사용량 중 예상")}>
              {est !== null ? `≈ ${est < 1 ? est.toFixed(1) : Math.round(est)}%` : ""}
            </span>
            <button type="button" onClick={() => setPicking(null)} className="ml-auto rounded-md px-3 py-1.5 text-meta text-ink-muted hover:bg-sunken">{t("취소")}</button>
            <button type="button" onClick={() => void make(picking)} disabled={!!limits?.blocked && picking === "quiz"}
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

export function useStudioOutputs(notebookId: string): [StudioOutput[], (fn: (o: StudioOutput[]) => StudioOutput[]) => void] {
  const [outputs, setRaw] = useState<StudioOutput[]>([]);
  useEffect(() => {
    try {
      setRaw(JSON.parse(localStorage.getItem(key(notebookId)) ?? "[]"));
    } catch {
      setRaw([]);
    }
  }, [notebookId]);
  const set = (fn: (o: StudioOutput[]) => StudioOutput[]) =>
    setRaw((xs) => {
      const next = fn(xs).slice(0, 30);
      try {
        localStorage.setItem(key(notebookId), JSON.stringify(next));
      } catch {
        // 무시
      }
      return next;
    });
  return [outputs, set];
}

// 가운데 칸의 결과물 보기 — 오디오는 재생 막대 자리 + 대본, 영상은 슬라이드 목록(mock) // i18n-ignore — mock 생성 내용(모델 출력 자리)
export function StudioView({ output, onOpenSource, onWeak, onDone }: {
  output: StudioOutput;
  onOpenSource?: (sourceId: string, page: number | null) => void;
  onWeak?: () => void;
  onDone?: () => void;
}) {
  const t = useT();
  if (output.quizId) return <QuizPlayer quizId={output.quizId} onOpenSource={onOpenSource} onWeak={onWeak} onDone={onDone} />;
  return (
    <div data-ui className="mx-auto max-w-reading px-6 py-8">
      <div className="mb-1 flex items-center gap-2 text-meta text-ink-muted">
        <Icon name={STUDIO_ICON[output.kind]} size={14} /> {t(STUDIO_LABEL[output.kind])}
        <span className="rounded-sm bg-sunken px-1.5 text-micro">mock</span>
      </div>
      <h2 className="mb-6 font-serif text-title">{output.title}</h2>
      {output.kind === "audio" && (
        <div className="mb-6 flex items-center gap-3 rounded-xl border border-line bg-surface px-4 py-3">
          <span className="grid size-9 place-items-center rounded-full bg-accent text-on-accent"><Icon name="play" size={16} /></span>
          <div className="h-1.5 flex-1 rounded-full bg-sunken" />
          <span className="text-meta text-ink-muted tabular-nums">0:00 / 12:30</span>
        </div>
      )}
      {output.kind === "video" ? (
        <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(180px,1fr))]">
          {output.body.map((b) => (
            <div key={b} className="flex aspect-video items-end rounded-lg border border-line bg-paper p-3 text-meta">{b}</div>
          ))}
        </div>
      ) : (
        output.body.map((p, i) => <p key={i} className="mb-4 whitespace-pre-wrap text-body text-ink">{p}</p>)
      )}
    </div>
  );
}

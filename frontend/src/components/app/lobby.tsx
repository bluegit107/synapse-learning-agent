"use client";

// 로비 — 로그인 뒤 첫 화면. 위에서부터: 학습 기지(마스코트) · 메인 도우미 입력 · 이어서 하기/오늘 복습 · 노트북 · 일정(할 일 화면을 끼운 것 — 기본 '주').
// 문장형 안내는 두지 않는다 — 짧은 자리표시와 ⓘ만(사용자 피드백 2026-10-31). 숫자는 측정값만(카드 수·복습 수·일정).
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState, type FormEvent } from "react";
import { AgentProposals } from "@/components/agent-proposals";
import { AppBar } from "@/components/app/app-bar";
import { ChatHistory, loadSession } from "@/components/app/chat-history";
import { LooseDocs } from "@/components/app/loose-docs";
import { StudyBase } from "@/components/app/study-base";
import { TasksPage } from "@/components/tasks/tasks-page";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { OutsideAnswer } from "@/components/outside-answer";
import { QAAnswer } from "@/components/qa-answer";
import { useT } from "@/i18n";
import { api, isConsentRequired } from "@/lib/api";
import { applyEvent, initialRun, partialResponse, type LiveRun, type StreamEvent } from "@/lib/assistant-stream";
import { cn } from "@/lib/cn";
import { handAsk, notebookTint, readContinue, type ContinuePoint } from "@/lib/notebook-state";
import { useProcessing } from "@/lib/processing";
import { useRecorder } from "@/lib/recorder";
import type { CardBucketsOut, CollectionOut, SourceDocumentOut } from "@/lib/types";

type NotebookStat = { cards: CardBucketsOut | null; docs: number; processing: number };

export function Lobby() {
  const t = useT();
  const router = useRouter();
  const { processing } = useProcessing();
  const rec = useRecorder();
  const [cols, setCols] = useState<CollectionOut[] | null>(null);
  const [docs, setDocs] = useState<SourceDocumentOut[]>([]);
  const [stats, setStats] = useState<Record<string, NotebookStat>>({});
  const [due, setDue] = useState<number | null>(null);
  const [cont, setCont] = useState<ContinuePoint | null>(null);

  const load = useCallback(() => {
    api.listCollections().then(setCols, () => setCols([]));
    api.listDocuments().then(setDocs, () => setDocs([]));
    api.dueCards(500).then((c) => setDue(c.length), () => setDue(null));
  }, []);
  useEffect(() => {
    load();
    setCont(readContinue());
    // 예전 일정 주소(/tasks)에서 넘어오면 일정 칸으로 — 내용이 그려진 뒤에
    if (window.location.hash === "#schedule") setTimeout(() => document.getElementById("schedule")?.scrollIntoView({ behavior: "smooth" }), 600);
  }, [load]);

  useEffect(() => {
    if (!cols) return;
    for (const c of cols) {
      api.reviewStats({ collection: c.id }).then(
        (s) => setStats((m) => ({ ...m, [c.id]: { ...(m[c.id] ?? { docs: 0, processing: 0 }), cards: s.cards } })),
        () => undefined,
      );
    }
  }, [cols]);

  const perNotebook = useMemo(() => {
    const out: Record<string, { docs: number; processing: number }> = {};
    for (const d of docs) {
      if (!d.collection_id) continue;
      const o = (out[d.collection_id] ??= { docs: 0, processing: 0 });
      o.docs += 1;
      if (d.status === "indexing" || d.status === "pending") o.processing += 1;
    }
    return out;
  }, [docs]);
  const loose = docs.filter((d) => !d.collection_id).length;
  const [looseOpen, setLooseOpen] = useState(false);

  const create = async (name: string) => {
    const c = await api.createCollection(name);
    router.push(`/n/${c.id}`);
  };

  return (
    <>
      <AppBar />
      <main className="mx-auto max-w-page px-4 pt-5 pb-24 sm:px-6">
        <section data-ui className="overflow-hidden rounded-[14px] border border-line bg-surface">
          <StudyBase desks={(cols ?? []).map((c) => c.name)} working={processing + (rec.status === "recording" ? 1 : 0)} />
        </section>

        <MainAgent />

        <div className={cn("mt-4 grid gap-3", !!cols?.length && "md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]")}>
          {!!cols?.length && <ContinueCard point={cont} cols={cols} />}
          <section data-ui className="flex items-center gap-4 rounded-[14px] border border-line bg-surface p-4">
            <span className="grid size-10 place-items-center rounded-md bg-sunken text-state-due"><Icon name="repeat" size={20} /></span>
            <div className="min-w-0 flex-1">
              <div className="text-meta text-ink-muted">{t("오늘 복습")}</div>
              <div className="text-heading font-semibold tabular-nums">{due === null ? "–" : t("{n}장", { n: due })}</div>
            </div>
            <Link href="/review" className="rounded-md border border-line px-3 py-1.5 text-ui hover:bg-sunken">{t("시작")}</Link>
          </section>
        </div>

        <div data-ui className="mt-8 mb-3 flex items-center justify-between">
          <h2 className="text-ui font-semibold text-ink-muted">{t("노트북")}</h2>
        </div>
        <div data-ui className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
          {(cols ?? []).map((c) => (
            <NotebookCard key={c.id} col={c} stat={stats[c.id]?.cards ?? null} docs={perNotebook[c.id]?.docs ?? 0}
              processing={perNotebook[c.id]?.processing ?? 0} recording={rec.status !== "idle" && rec.collectionId === c.id}
              onChanged={load} />
          ))}
          <NewNotebook onCreate={create} />
          {loose > 0 && (
            <button type="button" onClick={() => setLooseOpen(true)}
              className="flex min-h-32 flex-col justify-between rounded-[14px] border border-dashed border-line p-4 text-left text-ink-muted hover:bg-sunken">
              <Icon name="inbox" size={18} />
              <span className="text-ui">{t("노트북 밖 자료 {n}", { n: loose })}</span>
            </button>
          )}
        </div>

        {looseOpen && loose > 0 && (
          <LooseDocs docs={docs.filter((d) => !d.collection_id)} notebooks={cols ?? []} onClose={() => setLooseOpen(false)} onChanged={load} />
        )}
        <section id="schedule" className="mt-8 scroll-mt-20">
          <h2 data-ui className="mb-3 text-ui font-semibold text-ink-muted">{t("일정")}</h2>
          <TasksPage embedded />
        </section>
      </main>
    </>
  );
}

function ContinueCard({ point, cols }: { point: ContinuePoint | null; cols: CollectionOut[] | null }) {
  const t = useT();
  const nb = point && cols?.find((c) => c.id === point.notebookId);
  const fallback = !nb && cols?.length ? cols[0] : null;
  const href = nb && point
    ? `/n/${nb.id}${point.docId ? `?doc=${point.docId}${point.page ? `&page=${point.page}` : ""}` : ""}`
    : fallback ? `/n/${fallback.id}` : null;
  return (
    <section data-ui className="flex items-center gap-4 rounded-[14px] border border-line bg-surface p-4">
      <span className="grid size-10 place-items-center rounded-md text-on-accent" style={{ background: notebookTint(nb?.name ?? fallback?.name ?? "·") }}>
        <Icon name="play" size={18} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-meta text-ink-muted">{t("이어서 하기")}</div>
        {nb && point ? (
          <div className="truncate text-ui font-semibold">
            {nb.name}
            {point.docName && <span className="font-normal text-ink-muted"> · {point.docName.replace(/\.[^.]+$/, "")}{point.page ? ` p.${point.page}` : ""}</span>}
          </div>
        ) : (
          <div className="truncate text-ui font-semibold">{fallback?.name ?? "–"}</div>
        )}
      </div>
      {href && <Link href={href} className="rounded-md bg-accent px-3 py-1.5 text-ui text-on-accent no-underline hover:bg-accent-hover">{t("열기")}</Link>}
    </section>
  );
}

function NotebookCard({ col, stat, docs, processing, recording, onChanged }: {
  col: CollectionOut; stat: CardBucketsOut | null; docs: number; processing: number; recording: boolean; onChanged: () => void;
}) {
  const t = useT();
  const [menu, setMenu] = useState(false);
  const [editing, setEditing] = useState(false);   // 이름 바꾸기 — 브라우저 대화창 대신 카드 안에서
  const [name, setName] = useState(col.name);
  const [confirming, setConfirming] = useState(false);
  const pct = stat && stat.total ? Math.round((stat.mature / stat.total) * 100) : null;
  const rename = async (e: FormEvent) => {
    e.preventDefault();
    setEditing(false);
    const v = name.trim();
    if (v && v !== col.name) {
      await api.updateCollection(col.id, { name: v });
      onChanged();
    }
  };
  const remove = async () => {
    setMenu(false);
    setConfirming(false);
    await api.deleteCollection(col.id);
    onChanged();
  };
  return (
    <div className="group relative flex min-h-32 flex-col rounded-[14px] border border-line bg-surface p-4 transition-shadow hover:shadow-[0_2px_12px_rgb(0_0_0/0.06)]">
      <Link href={`/n/${col.id}`} className="absolute inset-0 rounded-[14px]" aria-label={col.name} />
      <div className="flex items-center gap-2">
        <span className="grid size-8 place-items-center rounded-md font-serif text-ui font-semibold text-on-accent" style={{ background: notebookTint(col.name) }}>
          {col.name.slice(0, 1)}
        </span>
        {editing ? (
          <form onSubmit={rename} className="relative z-10 min-w-0 flex-1">
            <input value={name} onChange={(e) => setName(e.target.value)} autoFocus aria-label={t("노트북 이름")}
              onBlur={(e) => void rename(e as unknown as FormEvent)} onKeyDown={(e) => e.key === "Escape" && (setName(col.name), setEditing(false))}
              className="w-full rounded-sm border border-line-strong bg-surface px-1.5 py-0.5 text-ui font-semibold outline-none" />
          </form>
        ) : (
          <span className="min-w-0 flex-1 truncate text-ui font-semibold">{col.name}</span>
        )}
        {recording && <span className="size-2 animate-pulse rounded-full bg-state-weak" title={t("녹음 중")} />}
        <button type="button" onClick={() => (setMenu((m) => !m), setConfirming(false))} aria-label={t("노트북 메뉴")}
          className="relative z-10 grid size-7 place-items-center rounded-md text-ink-faint opacity-0 group-hover:opacity-100 hover:bg-sunken hover:text-ink focus:opacity-100">
          <Icon name="more" size={16} />
        </button>
        {menu && (
          <div className="absolute top-12 right-3 z-20 w-36 rounded-md border border-line bg-surface p-1 shadow-[0_8px_24px_rgb(0_0_0/0.1)]">
            <button type="button" onClick={() => (setMenu(false), setEditing(true))} className="block w-full rounded-sm px-2 py-1.5 text-left text-ui hover:bg-sunken">{t("이름 바꾸기")}</button>
            {confirming ? (
              <button type="button" onClick={() => void remove()} title={t("자료는 노트북 밖으로 옮겨집니다")}
                className="block w-full rounded-sm bg-state-weak/10 px-2 py-1.5 text-left text-ui font-semibold text-state-weak">{t("지우기 확인")}</button>
            ) : (
              <button type="button" onClick={() => setConfirming(true)} className="block w-full rounded-sm px-2 py-1.5 text-left text-ui text-state-weak hover:bg-sunken">{t("지우기")}</button>
            )}
          </div>
        )}
      </div>
      <div className="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-meta text-ink-muted">
        <span>{t("자료 {n}", { n: docs })}</span>
        {processing > 0 && <span className="text-state-learning">{t("처리 중 {n}", { n: processing })}</span>}
        {stat && stat.due_now > 0 && <span className="text-state-due">{t("복습 {n}", { n: stat.due_now })}</span>}
      </div>
      {/* 익숙한 카드가 생기기 전에는 빈 회색 막대 대신 카드 수만(학습 현황과 같은 규칙) */}
      <div className="mt-auto pt-3">
        {pct ? (
          <div className="mb-1 h-1.5 overflow-hidden rounded-full bg-sunken" title={t("익숙한 카드 {m}/{n}", { m: stat!.mature, n: stat!.total })}>
            <div className="h-full rounded-full bg-state-familiar" style={{ width: `${pct}%` }} />
          </div>
        ) : null}
        <div className="text-micro text-ink-faint tabular-nums">
          {pct === null ? t("카드 없음") : pct ? t("익숙함 {p}%", { p: pct }) : t("카드 {n}장", { n: stat!.total })}
        </div>
      </div>
    </div>
  );
}

function NewNotebook({ onCreate }: { onCreate: (name: string) => Promise<void> }) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      await onCreate(name.trim());
    } finally {
      setBusy(false);
    }
  };
  if (!editing)
    return (
      <button type="button" onClick={() => setEditing(true)}
        className="flex min-h-32 flex-col items-center justify-center gap-2 rounded-[14px] border border-dashed border-line-strong text-ink-muted hover:bg-sunken hover:text-ink">
        <Icon name="plus" size={20} />
        <span className="text-ui">{t("새 노트북")}</span>
      </button>
    );
  return (
    <form onSubmit={submit} className="flex min-h-32 flex-col justify-between gap-2 rounded-[14px] border border-line-strong bg-surface p-4">
      <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={t("과목 이름")} maxLength={80}
        onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
        className="w-full border-b border-line bg-transparent py-1 text-ui outline-none focus:border-accent" />
      <div className="flex justify-end gap-2">
        <button type="button" onClick={() => setEditing(false)} className="rounded-md px-3 py-1.5 text-ui text-ink-muted hover:bg-sunken">{t("취소")}</button>
        <button type="submit" disabled={!name.trim() || busy} className="rounded-md bg-accent px-3 py-1.5 text-ui text-on-accent disabled:opacity-50">{t("만들기")}</button>
      </div>
    </form>
  );
}

function runReducer(run: LiveRun, e: StreamEvent | "reset"): LiveRun {
  return e === "reset" ? initialRun() : applyEvent(run, e);
}

// 메인 도우미 — 노트북 밖 일(일정·공지 정리, 전체 자료 질문). 일정은 할 일 '제안'으로(사용자가 추가를 누른다)
function MainAgent() {
  const t = useT();
  const router = useRouter();
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [run, dispatch] = useReducer(runReducer, undefined, initialRun);
  const [pastId, setPastId] = useState<string | null>(null);
  // 지난 로비 대화 — 질문은 입력칸에, 답은 저장된 그대로(LLM 다시 안 부름)
  const openPast = async (sid: string) => {
    const past = await loadSession(sid).catch(() => []);
    const last = past[past.length - 1];
    if (!last) return;
    dispatch("reset");
    setQ(last.question);
    setPastId(sid);
    dispatch({ event: "done", data: last.response as unknown as Record<string, unknown> });
  };
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  const ask = async (e: FormEvent) => {
    e.preventDefault();
    const question = q.trim();
    if (!question || busy) return;
    dispatch("reset");
    setError(null);
    setBusy(true);
    abort.current = new AbortController();
    try {
      await api.assistantStream(question, (ev) => dispatch(ev), abort.current.signal, null, null, true);
    } catch (e) {
      setError(isConsentRequired(e) ? t("AI 처리 동의가 필요합니다") : t("도우미에 닿지 못했어요."));
    } finally {
      setBusy(false);
    }
  };
  const shown = run.final ?? (run.claims.length || run.supplement.length ? partialResponse(run, "done") : null);
  const active = run.items.find((i) => i.status === "active");
  return (
    <section className="mt-4">
      <form data-ui onSubmit={ask} className="flex items-center gap-2 rounded-[14px] border border-line bg-surface px-3 py-2 focus-within:border-line-strong">
        <Icon name="sparkle" size={18} />
        <textarea value={q} onChange={(e) => setQ(e.target.value)} rows={1}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void ask(e);
            }
          }}
          placeholder={t("일정·공지 붙여넣기, 무엇이든 묻기")}
          className="max-h-40 min-h-6 flex-1 resize-none bg-transparent py-1 text-ui outline-none [field-sizing:content]" />
        <ChatHistory scope="lobby" current={pastId} onPick={(sid) => void openPast(sid)}
          onNew={() => {
            dispatch("reset");
            setQ("");
            setPastId(null);
          }} />
        <InfoTip label={t("메인 도우미")}>
          <p>{t("수업 정보(녹음에서 뽑은 과제·시험·공지·교수님 팁)·일정·복습·퀴즈 기록을 봅니다. 강의계획서·공지를 붙여 넣으면 할 일로 제안합니다. 개념 질문은 그 노트북으로 넘깁니다.")}</p>
        </InfoTip>
        <button type="submit" disabled={!q.trim() || busy} aria-label={t("보내기")}
          className="grid size-8 place-items-center rounded-md bg-accent text-on-accent disabled:opacity-40">
          <Icon name="arrow-up" size={16} />
        </button>
      </form>
      {(busy || shown || error || run.proposals.length > 0) && (
        <div className="mt-2 rounded-[14px] border border-line bg-surface p-4">
          {busy && active && <p className="hint">{t(active.active)}</p>}
          {error && (
            <p className="error-text">
              {error}
              {error === t("AI 처리 동의가 필요합니다") && <Link href="/consent" className="ml-2 underline">{t("동의 화면")}</Link>}
            </p>
          )}
          {shown?.grounded && <QAAnswer result={shown} />}
          {shown && <OutsideAnswer supplement={shown.supplement ?? []} webSources={shown.web_sources ?? []} />}
          {shown && !shown.grounded && !shown.supplement?.length && !busy && shown.answer && <p className="hint">{shown.answer}</p>}
          {run.final?.notebook_suggestion && (
            <button type="button" onClick={() => {
              const s = run.final!.notebook_suggestion!;
              handAsk(s.collection_id, s.question);
              router.push(`/n/${s.collection_id}`);
            }} className="mt-2 flex items-center gap-2 rounded-md border border-line px-3 py-2 text-ui hover:bg-sunken">
              <Icon name="arrow-right" size={14} /> {t("{name}에서 묻기", { name: run.final.notebook_suggestion.name })}
            </button>
          )}
          <AgentProposals items={run.final?.proposals ?? run.proposals} compact />
        </div>
      )}
    </section>
  );
}

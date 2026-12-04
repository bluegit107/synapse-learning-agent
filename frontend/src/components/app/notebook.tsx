"use client";

// 노트북 — 과목 하나. NotebookLM의 세 칸을 따른다: 왼쪽 자료(주차별)·녹음 | 가운데 원문(필기)·지도·복습·녹음·정리 | 오른쪽 채팅·스튜디오.
// 그래프·학습률·도우미 맥락은 이 노트북 안에서만(다른 노트북과 섞지 않는다). 기존 기능은 그대로 끼운다:
// 배우는 길·그래프 = 옛 서재(Workspace, 이 노트북 문서만 — 원문은 노트북 원문 탭에서), 복습 = 복습 허브(이 노트북 범위), 채팅 = 학습 도우미(collection_id).
import { precheck, uploadFailReason } from "@/components/upload-form";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AppBar, IconButton } from "@/components/app/app-bar";
import { CourseInfoList } from "@/components/app/course-info";
import { DocumentView } from "@/components/documents/document-view";
import { LearnHead } from "@/components/app/learn-head";
import { NotebookCurriculum } from "@/components/reader/learning-map";
import { NotebookChat } from "@/components/app/notebook-chat";
import { NotebookReader } from "@/components/app/notebook-reader";
import { NotebookMindmap } from "@/components/app/notebook-mindmap";
import { quizOutput, Studio, STUDIO_ICON, StudioView, type StudioOutput } from "@/components/app/studio";
import { Icon } from "@/components/icon";
import { CardSession, type CardSessionSpec } from "@/components/review/card-session";
import { ReviewHub } from "@/components/review/hub";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { NotebookNavProvider, type NotebookNav } from "@/lib/notebook-nav";
import { saveContinue, takeAsk } from "@/lib/notebook-state";
import { formatClock, useRecorder } from "@/lib/recorder";
import type { CollectionOut, RecordingOut, SourceDocumentOut, TranscriptSegmentOut } from "@/lib/types";

const Workspace = dynamic(() => import("@/components/workspace/workspace").then((m) => m.Workspace), { ssr: false });

// 가운데 = 편집기식 탭(2026-11-01): 고정 탭(원문·학습 지도·복습) + 연 것(녹음·퀴즈·정리 — × 로 닫는다).
// 큰 화면이 필요한 것은 모두 가운데에 '열린다' — 없던 탭이 갑자기 생기는 게 아니라 VS Code·브라우저처럼 연 것이 탭이 된다.
type Pinned = "course" | "reader" | "learn" | "review";
type Opened =
  | { key: string; kind: "recording"; title: string; rec: RecordingOut; focus: { tMs: number; nonce: number } | null }
  | { key: string; kind: "output"; title: string; output: StudioOutput }
  | { key: string; kind: "doc"; title: string; docId: string }   // 자료 처리·정보(옛 /documents/[id]) — 확인·취소·유형·목차·지우기
  | { key: string; kind: "cards"; title: string; spec: NonNullable<CardSessionSpec> }   // 카드 복습 — 근거를 보고 돌아와도 그 카드에 그대로
  | { key: string; kind: "mindmap"; title: string };   // 노트북 마인드맵(스튜디오) — 노트북 전체 한 나무
const MAX_OPENED = 8;
// 전사 재생(×1·5·20)은 자동 메모를 지난 강의로 시험하는 개발 도구다 — 소리를 틀지 않아 사용자에게는 뜻 모를 단추였다(2026-11-17). 운영 빌드에서는 숨긴다
const DEV_REPLAY = process.env.NODE_ENV !== "production";
const PANEL_KEY = "synapse.nb.panels";

export function Notebook({ id }: { id: string }) {
  const t = useT();
  const rec = useRecorder();
  const [col, setCol] = useState<CollectionOut | null>(null);
  const [missing, setMissing] = useState(false);
  const [docs, setDocs] = useState<SourceDocumentOut[]>([]);
  const [recs, setRecs] = useState<RecordingOut[]>([]);
  // 처음 보는 화면은 노트북 커리큘럼(11-28 P0-1 — 그래프 대신 '무엇을 어떤 순서로'). 자료 주소(?doc=)로 들어오면 원문
  const [active, setActive] = useState<string>("course");   // Pinned 또는 Opened.key
  const [opened, setOpened] = useState<Opened[]>([]);
  const [learnView, setLearnView] = useState<"map" | "graph">("map");
  const [netAll, setNetAll] = useState(true);   // 관계망 범위 — 기본은 노트북의 모든 자료, 자료를 고르면 그 자료만
  const [mapMounted, setMapMounted] = useState(false);
  const open = useCallback((o: Opened) => {
    setOpened((xs) => (xs.some((x) => x.key === o.key) ? xs.map((x) => (x.key === o.key ? o : x)) : [...xs, o].slice(-MAX_OPENED)));
    setActive(o.key);
  }, []);
  const close = (key: string) => {
    const i = opened.findIndex((x) => x.key === key);
    const rest = opened.filter((x) => x.key !== key);
    setOpened(rest);
    if (active === key) setActive(rest[Math.max(0, i - 1)]?.key ?? "course");
  };
  const openRecording = (r: RecordingOut, focus: { tMs: number; nonce: number } | null = null) =>
    open({ key: `rec:${r.id}`, kind: "recording", title: r.title, rec: r, focus });
  const openOutput = (o: StudioOutput) => open({ key: `out:${o.id}`, kind: "output", title: o.title, output: o });
  const openDocTab = useCallback((docId: string, title: string) => open({ key: `doc:${docId}`, kind: "doc", title, docId }), [open]);
  const openLearn = (view: "map" | "graph") => {
    setLearnView(view);
    setMapMounted(true);
    setActive("learn");
  };
  const [docId, setDocId] = useState<string | null>(null);
  const [startPage, setStartPage] = useState<number | null>(null);
  const [studioKey, setStudioKey] = useState(0);
  const weakQuiz = async () => {
    try {
      const q = await api.createQuiz({ collection_id: id, n: 10, focus: "weak" });
      openOutput(quizOutput(q));
    } finally {
      setStudioKey((k) => k + 1);
    }
  };
  const [right, setRight] = useState<"chat" | "studio">("chat");
  const [panels, setPanels] = useState({ left: true, right: true });
  const [lastSegs, setLastSegs] = useState<TranscriptSegmentOut[]>([]);
  const [handed, setHanded] = useState<string | null>(null);   // 로비 도우미가 넘긴 질문 — 채팅이 받아 바로 묻는다
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const transcriptRef = useRef<HTMLInputElement>(null);
  const importTranscript = async (f: File | undefined) => {
    if (!f) return;
    try {
      const r = await api.importTranscript({ collection_id: id, source_id: docId, title: f.name.replace(/\.[^.]+$/, ""), text: await f.text() });
      await loadRecs();
      openRecording(r);
    } finally {
      if (transcriptRef.current) transcriptRef.current.value = "";
    }
  };

  const mine = useMemo(() => docs.filter((d) => d.collection_id === id), [docs, id]);
  const doc = mine.find((d) => d.id === docId) ?? null;
  const readyDocs = mine.filter((d) => d.status === "ready");
  const curDoc = readyDocs.find((d) => d.id === docId)?.id ?? readyDocs[0]?.id ?? null;   // 커리큘럼·학습 지도가 보는 자료

  const loadDocs = useCallback(() => api.listDocuments().then(setDocs, () => undefined), []);
  const loadRecs = useCallback(() => api.listRecordings(id).then(setRecs, () => setRecs([])), [id]);
  useEffect(() => {
    api.listCollections().then((cs) => {
      const c = cs.find((x) => x.id === id) ?? null;
      setCol(c);
      setMissing(!c);
    }, () => setMissing(true));
    void loadDocs();
    void loadRecs();
    const q = new URLSearchParams(window.location.search);
    const asked = takeAsk(id);
    if (asked) {
      setHanded(asked);
      setRight("chat");
    }
    setDocId(q.get("doc"));
    setStartPage(Number(q.get("page")) || null);
    if (q.get("doc")) setActive("reader");
    // 알림·다른 화면에서 온 주소: ?open=learn(학습 지도) · ?open=doc&doc=…(자료 처리·정보)
    const want = q.get("open");
    if (want === "learn" || want === "map") openLearn("map");
    else if (want === "graph") openLearn("graph");
    else if (want === "doc" && q.get("doc")) openDocTab(q.get("doc")!, t("자료"));
    try {
      const p = JSON.parse(localStorage.getItem(PANEL_KEY) ?? "null");
      if (p && window.innerWidth >= 1100) setPanels({ left: !!p.left, right: !!p.right || !!asked });
      else if (window.innerWidth < 1100) setPanels({ left: false, right: !!asked });
    } catch {
      // 기본 배치
    }
  }, [id, loadDocs, loadRecs]); // eslint-disable-line react-hooks/exhaustive-deps -- 주소는 처음 한 번만 읽는다
  // 이미 이 노트북에 있을 때 알림을 누르면(같은 주소) 페이지를 옮기지 않고 탭만 연다 — lib/processing이 보낸다
  useEffect(() => {
    const onOpen = (e: Event) => {
      const d = (e as CustomEvent<{ notebookId: string; docId: string; open: "learn" | "doc" }>).detail;
      if (d.notebookId !== id) return;
      setDocId(d.docId);
      if (d.open === "learn") openLearn("map");
      else openDocTab(d.docId, t("자료"));
    };
    window.addEventListener("synapse:nb-open", onOpen);
    return () => window.removeEventListener("synapse:nb-open", onOpen);
  }, [id, openDocTab, t]);

  // 처음 열면 첫 자료 · 처리 중·확인 대기 자료가 있으면 5초마다 다시 본다
  useEffect(() => {
    if (!docId && mine.length) setDocId((mine.find((d) => d.status === "ready") ?? mine[0]).id);
  }, [mine, docId]);
  useEffect(() => {
    // 확인 대기도 본다 — 자료 탭에서 '계속'을 누른 뒤 왼쪽 목록·원문 위 띠가 '확인 대기'에 멈춰 있었다(2026-11-03 시연 점검)
    if (!mine.some((d) => d.status === "pending" || d.status === "indexing" || d.status === "awaiting_confirmation")) return;
    const h = setInterval(() => void loadDocs(), 5000);
    return () => clearInterval(h);
  }, [mine, loadDocs]);
  // 채팅의 '최근 녹음' — 가장 최근 녹음의 마지막 조각들
  useEffect(() => {
    if (!recs[0]) return setLastSegs([]);
    api.getRecording(recs[0].id).then((r) => setLastSegs(r.segments), () => setLastSegs([]));
  }, [recs]);
  // 녹음이 끝나면 목록을 다시
  const recStatus = rec.status;
  useEffect(() => {
    if (recStatus === "idle") void loadRecs();
  }, [recStatus, loadRecs]);

  const recordingHere = rec.status !== "idle" && rec.collectionId === id;
  // 녹음기에 지금 보는 자료·쪽을 알린다 — 녹음을 시작한 때·자료를 바꾼 때도(쪽은 원문이 바뀔 때마다 onPage가)
  const viewedPage = useRef<number | null>(null);
  useEffect(() => {
    if (!recordingHere) return;
    rec.setSource(docId);
    rec.setPage(viewedPage.current);
  }, [recordingHere, docId, rec]);

  const setPanel = (side: "left" | "right") =>
    setPanels((p) => {
      const n = { ...p, [side]: !p[side] };
      try {
        localStorage.setItem(PANEL_KEY, JSON.stringify(n));
      } catch {
        // 무시
      }
      return n;
    });

  const openDoc = (d: string, page: number | null = null) => {
    if (d !== docId) viewedPage.current = page;   // 다른 자료의 쪽이 남지 않게
    setDocId(d);
    setStartPage(page);
    setActive("reader");
    const url = new URL(window.location.href);
    url.searchParams.set("doc", d);
    if (page) url.searchParams.set("page", String(page));
    else url.searchParams.delete("page");
    window.history.replaceState(null, "", url);
  };
  const onPage = useCallback((p: number) => {
    viewedPage.current = p;
    if (recordingHere) rec.setPage(p);
    if (col && doc) saveContinue({ notebookId: id, notebookName: col.name, docId: doc.id, docName: doc.filename, page: p, at: Date.now() });
  }, [recordingHere, rec, col, doc, id]);

  // 파일마다 따로 — 하나가 실패해도 나머지는 올리고, 실패는 이름·이유로 보인다(크기·형식은 보내기 전에 거름 — upload-form과 같은 검사)
  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    setUploadErrors([]);
    try {
      let last: { id: string; name: string } | null = null;
      const failed: string[] = [];
      for (const f of Array.from(files)) {
        const bad = precheck(f, t);
        if (bad) {
          failed.push(`${f.name} — ${bad}`);
          continue;
        }
        try {
          const r = await api.uploadDocument(f);
          await api.moveDocument(r.source_id, id);
          last = { id: r.source_id, name: f.name };
        } catch (e) {
          failed.push(`${f.name} — ${uploadFailReason(e, t)}`);
        }
      }
      setUploadErrors(failed);
      await loadDocs();
      if (last) openDocTab(last.id, last.name);   // 올린 자료의 처리 확인(비용·계속)을 노트북 안에서 — 예전엔 옛 문서 화면으로 가야 했다
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  if (missing) {
    return (
      <>
        <AppBar />
        <p className="hint" style={{ padding: 24 }}>{t("노트북을 찾지 못했어요.")} <Link href="/">{t("로비로")}</Link></p>
      </>
    );
  }

  // 안쪽 화면(복습·퀴즈·지도·채팅)이 원문·개념을 열고 카드 복습을 시작하는 길 — 모두 이 노트북의 탭으로(lib/notebook-nav)
  const nav: NotebookNav = {
    openSource: (sid, p) => openDoc(sid, p),
    openConcept: () => openLearn("graph"),
    startCards: (ids, label) => open({ key: `cards:${Date.now()}`, kind: "cards", title: label, spec: { card_ids: ids, label, source: "scoped" } }),
  };

  // 첫 녹음 전에 한 번 — 녹음 방침 확인과 음성을 남기지 않는다는 안내(11-28 법·정책 검토: 통신비밀보호법·강의 저작권·교수님 목소리)
  const recordingOk = () => {
    try {
      if (localStorage.getItem("synapse.rec.ack")) return true;
    } catch {
      // 저장소를 못 쓰면 매번 묻는다
    }
    const ok = window.confirm(t("수업 녹음은 학교와 교수님의 녹음 방침을 확인한 뒤에 해 주세요. 녹음은 글로만 남고 음성 파일은 저장하지 않습니다. 계속할까요?"));
    if (ok) {
      try {
        localStorage.setItem("synapse.rec.ack", "1");
      } catch {
        // 무시
      }
    }
    return ok;
  };
  const recBtn = rec.status === "idle" || rec.status === "error" ? (
    <button type="button" onClick={() => col && recordingOk() && void rec.start({ collectionId: id, notebookName: col.name, sourceId: docId })}
      className="mr-1 flex h-9 items-center gap-1.5 rounded-full bg-sunken px-3 text-ui text-state-weak hover:bg-state-weak/10">
      <Icon name="mic" size={15} /> {t("녹음")}
    </button>
  ) : recordingHere ? (
    <span className="mr-1 flex h-9 items-center gap-1.5 rounded-full bg-state-weak/10 px-3 text-ui text-state-weak tabular-nums">
      <span className="size-2 animate-pulse rounded-full bg-state-weak" /> {formatClock(rec.elapsedMs)}
    </span>
  ) : (
    <span className="mr-1 text-meta text-ink-faint" title={t("다른 노트북에서 녹음 중")}><Icon name="mic" size={15} /></span>
  );

  return (
    <NotebookNavProvider value={nav}>
    <div className="flex h-dvh flex-col">
      <AppBar
        crumbs={
          <>
            <IconButton label={t("자료 칸")} onClick={() => setPanel("left")} active={panels.left}><Icon name="panel-left" size={17} /></IconButton>
            <span className="truncate font-semibold text-ink">{col?.name ?? ""}</span>
          </>
        }
        actions={
          <>
            {recBtn}
            <IconButton label={t("채팅·스튜디오 칸")} onClick={() => setPanel("right")} active={panels.right}><Icon name="panel-right" size={17} /></IconButton>
          </>
        }
      />
      <div className="flex min-h-0 flex-1 gap-3 bg-paper p-3">
        {panels.left && (
          <aside data-ui className="flex w-64 flex-none flex-col overflow-hidden rounded-[20px] bg-surface">
            <div className="flex items-center justify-between px-3 pt-3 pb-1">
              <span className="text-micro font-semibold text-ink-faint">{t("자료")}</span>
              <span className="flex items-center gap-0.5">
                <ImportLoose docs={docs.filter((d) => !d.collection_id)} onPick={async (sid) => {
                  await api.moveDocument(sid, id);
                  await loadDocs();
                }} />
                <button type="button" onClick={() => fileRef.current?.click()} disabled={uploading} aria-label={t("자료 올리기")} title={t("자료 올리기")}
                  className="grid size-7 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink">
                  <Icon name={uploading ? "clock" : "plus"} size={15} />
                </button>
              </span>
              <input ref={fileRef} type="file" multiple hidden accept=".pdf,.docx,.txt,.md" onChange={(e) => void upload(e.target.files)} />
            </div>
            {uploadErrors.length > 0 && (
              <div role="alert" className="mx-2 mb-2 flex items-start gap-1.5 rounded-lg bg-sunken px-2 py-1.5 text-meta">
                <ul className="error-text min-w-0 flex-1 space-y-0.5">{uploadErrors.map((m) => <li key={m}>{m}</li>)}</ul>
                <button type="button" onClick={() => setUploadErrors([])} aria-label={t("닫기")} className="text-ink-muted hover:text-ink"><Icon name="x" size={13} /></button>
              </div>
            )}
            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
              <WeekGroups docs={mine} active={active === "reader" ? docId : null} onChanged={loadDocs}
                onOpen={(d) => openDoc(d)}
                onManage={(d) => openDocTab(d.id, d.filename)} />
              <div className="mt-4 mb-1 flex items-center justify-between px-1">
                <span className="text-micro font-semibold text-ink-faint">{t("녹음")}</span>
                <button type="button" onClick={() => transcriptRef.current?.click()} aria-label={t("전사 가져오기")} title={t("전사 가져오기 — [mm:ss]·SRT·VTT·글")}
                  className="grid size-6 place-items-center rounded-md text-ink-faint hover:bg-sunken hover:text-ink">
                  <Icon name="upload" size={13} />
                </button>
                <input ref={transcriptRef} type="file" hidden accept=".txt,.srt,.vtt,.md" onChange={(e) => void importTranscript(e.target.files?.[0])} />
              </div>
              {recordingHere && !rec.replay && <LiveTranscript segments={rec.segments} pending={rec.pending} />}
              {recs.length === 0 && !recordingHere && <p className="px-2 text-meta text-ink-faint">–</p>}
              {recs.map((r) => (
                <button key={r.id} type="button"
                  onClick={() => api.getRecording(r.id).then((full) => openRecording(full))}
                  className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-meta hover:bg-sunken",
                    active === `rec:${r.id}` && "bg-sunken")}>
                  <Icon name="mic" size={14} />
                  <span className="min-w-0 flex-1 truncate">{r.title}</span>
                  <span className="text-micro text-ink-faint tabular-nums">{r.status === "recording" ? "●" : formatClock(r.duration_ms)}</span>
                </button>
              ))}
              <CourseInfoList notebookId={id} recs={recs} refreshKey={recs}
                onOpen={(rid, tMs) => api.getRecording(rid).then((full) => openRecording(full, tMs === null ? null : { tMs, nonce: Date.now() }))} />
            </div>
          </aside>
        )}

        <section className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-[20px] bg-surface">
          <div data-ui className="flex h-11 flex-none items-center gap-1 border-b border-line px-2">
            <div role="tablist" className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto [scrollbar-width:none]">
              {([
                ["course", "list", tk("커리큘럼")],
                ["reader", "file", tk("원문")],
                ["learn", "timeline", tk("학습 지도")],
                ["review", "chart", tk("학습 현황")],
              ] as [Pinned, Parameters<typeof Icon>[0]["name"], string][]).map(([k, icon, label]) => (
                <button key={k} type="button" role="tab" aria-selected={active === k} onClick={() => (k === "learn" ? openLearn(learnView) : setActive(k))}
                  className={cn("flex h-8 flex-none items-center gap-1.5 rounded-md px-3 text-ui", active === k ? "bg-sunken text-ink" : "text-ink-muted hover:text-ink")}>
                  <Icon name={icon} size={15} /> {t(label)}
                </button>
              ))}
              {opened.length > 0 && <span className="mx-1 h-5 w-px flex-none bg-line" />}
              {opened.map((o) => (
                <span key={o.key} role="tab" aria-selected={active === o.key}
                  className={cn("group flex h-8 max-w-48 flex-none items-center rounded-md pl-2.5 text-ui", active === o.key ? "bg-sunken text-ink" : "text-ink-muted hover:text-ink")}>
                  <button type="button" onClick={() => setActive(o.key)} className="flex min-w-0 items-center gap-1.5" title={o.title}>
                    <Icon name={o.kind === "recording" ? "mic" : o.kind === "doc" ? "file" : o.kind === "cards" ? "chart" : o.kind === "mindmap" ? STUDIO_ICON.mindmap : STUDIO_ICON[o.output.kind]} size={14} />
                    <span className="truncate">{o.kind === "doc" ? (mine.find((m) => m.id === o.docId)?.filename ?? o.title) : o.title}</span>
                  </button>
                  <button type="button" onClick={() => close(o.key)} aria-label={t("닫기")} title={t("닫기")}
                    className={cn("ml-1 mr-1 grid size-5 flex-none place-items-center rounded-sm hover:bg-surface", active === o.key ? "opacity-70" : "opacity-0 group-hover:opacity-70")}>
                    <Icon name="x" size={11} />
                  </button>
                </span>
              ))}
            </div>
            {/* 보기·자료 고르기는 늘 탭 줄 오른쪽 한 곳(학습 지도·관계망·학습 현황 같은 자리) — 개념 패널이 열려도 가리지 않는다 */}
            {active === "learn" && (
              <div data-ui role="tablist" aria-label={t("보기")} className="flex h-8 flex-none items-center rounded-md bg-sunken p-0.5">
                {([["map", "timeline", tk("순서")], ["graph", "graph", tk("관계망")]] as const).map(([v, icon, label]) => (
                  <button key={v} type="button" role="tab" aria-selected={learnView === v} onClick={() => setLearnView(v)} title={t(label)}
                    className={cn("flex h-full items-center gap-1.5 rounded-sm px-2 text-meta", learnView === v ? "bg-surface text-ink shadow-[0_1px_3px_rgb(0_0_0/0.08)]" : "text-ink-muted hover:text-ink")}>
                    <Icon name={icon} size={13} /> <span className="hidden xl:inline">{t(label)}</span>
                  </button>
                ))}
              </div>
            )}
            {(active === "learn" || active === "review") && readyDocs.length > 0 && (
              <select aria-label={t("자료")}
                value={active === "learn" && learnView === "graph" && netAll ? "" : (curDoc ?? "")}
                onChange={(e) => {
                  if (!e.target.value) return setNetAll(true);
                  setDocId(e.target.value);
                  setNetAll(false);
                }}
                disabled={readyDocs.length < 2 && !(active === "learn" && learnView === "graph")}
                className="h-8 max-w-40 flex-none truncate rounded-lg bg-sunken px-2 text-meta text-ink disabled:opacity-100 xl:max-w-56">
                {active === "learn" && learnView === "graph" && <option value="">{t("모든 자료")}</option>}
                {readyDocs.map((d) => <option key={d.id} value={d.id}>{d.filename.replace(/\.[^.]+$/, "")}</option>)}
              </select>
            )}
            {active === "reader" && doc && <span className="max-w-60 flex-none truncate pr-2 text-meta text-ink-faint">{doc.filename}</span>}
          </div>
          <div className="relative min-h-0 flex-1 overflow-hidden">
            {active === "reader" && (
              doc ? (
                <div className="flex h-full flex-col">
                  {/* 자료를 누르면 늘 원문 — 아직 처리 전·실패한 자료는 위 띠에서 처리 확인(자료 탭)으로 */}
                  {doc.status !== "ready" && (
                    <div data-ui className="flex flex-none items-center gap-2 border-b border-line bg-paper px-4 py-2 text-meta">
                      <span className={cn("size-1.5 rounded-full", doc.status === "failed" ? "bg-state-weak" : doc.status === "awaiting_confirmation" ? "bg-state-due" : "animate-pulse bg-state-learning")} />
                      <span className="text-ink-muted">
                        {doc.status === "awaiting_confirmation" ? t("확인 대기") : doc.status === "failed" ? t("처리 실패") : t("처리 중")}
                      </span>
                      <button type="button" onClick={() => openDocTab(doc.id, doc.filename)}
                        className="ml-auto rounded-md bg-sunken px-2.5 py-1 text-meta text-ink hover:bg-line">
                        {doc.status === "awaiting_confirmation" ? t("처리 확인") : t("자료 정보")}
                      </button>
                    </div>
                  )}
                  <div className="relative min-h-0 flex-1">
                    {doc.status === "ready" || doc.file_type === "pdf" ? (
                      <div className="nbk-reader"><NotebookReader key={doc.id} doc={doc} notebookId={id} initialPage={startPage} onPage={onPage} /></div>
                    ) : (
                      <p className="hint" style={{ padding: 24 }}>{t("처리 중이에요.")}</p>
                    )}
                  </div>
                </div>
              ) : (
                <EmptyState onUpload={() => fileRef.current?.click()} />
              )
            )}
            {mapMounted && (
              <div className={cn("absolute inset-0 flex flex-col", active !== "learn" && "invisible")}>
                <LearnHead sourceId={learnView === "graph" && netAll ? null : curDoc} notebookName={col?.name ?? ""} docCount={readyDocs.length} />
                <div className="relative min-h-0 flex-1">
                  <Workspace collectionId={id} fixedView={active === "learn" ? learnView : undefined} docId={curDoc}
                    scopeDoc={netAll ? null : curDoc} onOpenSource={(sid, p) => openDoc(sid, p)} />
                </div>
              </div>
            )}
            {active === "course" && (
              <div className="h-full overflow-y-auto">
                {mine.length === 0 ? <EmptyState onUpload={() => fileRef.current?.click()} /> : <NotebookCurriculum notebookId={id} refreshKey={docs}
                  onPickConcept={(sid) => {
                    setDocId(sid);
                    openLearn("map");
                  }}
                  onOpenSource={(sid, p) => openDoc(sid, p)} />}
              </div>
            )}
            {active === "review" && (
              <div className="h-full overflow-y-auto px-6 py-6">
                <ReviewHub collectionId={id} hidePath
                  onOpenDoc={(sid) => {
                    setDocId(sid);
                    openLearn("map");
                  }}
                  onOpenConcept={() => openLearn("graph")}
                  onStart={nav.startCards} />
              </div>
            )}
            {/* 연 탭은 닫을 때까지 살려 둔다 — 퀴즈를 풀다 원문을 보고 돌아와도 그 문제에 그대로 */}
            {opened.map((o) => (
              <div key={o.key} className={cn("absolute inset-0", active !== o.key && "hidden")}>
                {o.kind === "doc" ? (
                  <div className="h-full overflow-y-auto">
                    <div className="mx-auto max-w-[880px] px-6 py-6">
                      <DocumentView sourceId={o.docId}
                        onOpenSource={(sid, p) => openDoc(sid, p)}
                        onOpenMap={(sid) => {
                          setDocId(sid);
                          openLearn("map");
                        }}
                        onDeleted={() => {
                          close(o.key);
                          if (docId === o.docId) setDocId(null);
                          void loadDocs();
                        }} />
                    </div>
                  </div>
                ) : o.kind === "cards" ? (
                  <div className="h-full overflow-y-auto">
                    <div className="mx-auto max-w-[720px] px-6 py-6">
                      <CardSession spec={o.spec} active={active === o.key} onExit={() => close(o.key)} />
                    </div>
                  </div>
                ) : o.kind === "mindmap" ? (
                  <NotebookMindmap notebookId={id} notebookName={col?.name ?? ""} onOpenSource={(sid, p) => openDoc(sid, p)} />
                ) : o.kind === "recording" ? (
                  <RecordingView rec={o.rec} focus={o.focus} onOpenPage={(sid, p) => openDoc(sid, p)}
                    canReplay={DEV_REPLAY && rec.status === "idle" && !!o.rec.source_id && o.rec.segments.length > 0}
                    onReplay={(speed) => {
                      if (!col || !o.rec.source_id) return;
                      rec.replayRecording({ recording: o.rec, notebookName: col.name, speed });
                      openDoc(o.rec.source_id, o.rec.segments[0]?.page ?? null);
                    }} />
                ) : (
                  <div className="h-full overflow-y-auto">
                    <StudioView output={o.output} onOpenSource={(sid, p) => openDoc(sid, p)} onWeak={() => void weakQuiz()}
                      onDone={() => setStudioKey((k) => k + 1)} />
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>

        {panels.right && (
          <aside className="flex w-[380px] flex-none flex-col overflow-hidden rounded-[20px] bg-surface">
            <div data-ui className="flex h-11 flex-none items-center gap-1 border-b border-line px-2">
              {(["chat", "studio"] as const).map((k) => (
                <button key={k} type="button" onClick={() => setRight(k)}
                  className={cn("flex h-8 items-center gap-1.5 rounded-md px-3 text-ui", right === k ? "bg-sunken text-ink" : "text-ink-muted hover:text-ink")}>
                  <Icon name={k === "chat" ? "message" : "sparkle"} size={15} /> {k === "chat" ? t("채팅") : t("스튜디오")}
                </button>
              ))}
            </div>
            {right === "chat" ? (
              <NotebookChat notebookId={id} lastSegments={lastSegs} initialAsk={handed}
                suggestions={[t("이번 주 핵심 정리"), t("헷갈리기 쉬운 개념"), t("예상 문제 3개")]}
                onOpenSource={(sid, p) => openDoc(sid, p)} onOpenConcept={() => openLearn("graph")} />
            ) : (
              <Studio notebookId={id} refreshKey={studioKey}
                onOpen={openOutput}
                onMindmap={() => open({ key: "mindmap", kind: "mindmap", title: t("마인드맵") })} />
            )}
          </aside>
        )}
      </div>
    </div>
    </NotebookNavProvider>
  );
}

// 녹음 중 전사(2026-11-17) — 조각(15초)마다 서버 전사가 오는 대로 붙는다. 맨 아래를 보고 있을 때만 따라 내려간다(위로 올려 읽는 중이면 그대로)
function LiveTranscript({ segments, pending }: { segments: TranscriptSegmentOut[]; pending: number }) {
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useEffect(() => {
    const el = box.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [segments.length]);
  return (
    <section aria-label={t("실시간 전사")} className="mb-2 rounded-lg bg-paper">
      <div className="flex items-center gap-1.5 px-2 pt-1.5 text-micro font-semibold text-state-weak">
        <span className="size-1.5 animate-pulse rounded-full bg-state-weak" aria-hidden /> {t("실시간 전사")}
        {pending > 0 && <span className="ml-auto font-normal text-ink-faint">{t("전사 중…")}</span>}
      </div>
      <div ref={box} aria-live="polite" className="max-h-80 overflow-y-auto px-2 pb-2"
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}>
        {segments.length === 0 ? (
          <p className="mt-1.5 text-meta text-ink-faint">{t("첫 전사는 15초쯤 뒤에 나와요.")}</p>
        ) : segments.map((s) => (
          <p key={s.id} className="mt-1.5 text-meta leading-relaxed text-ink">
            <span className="mr-1.5 text-micro text-ink-faint tabular-nums">{formatClock(s.t_start_ms)}</span>
            {s.text}
          </p>
        ))}
      </div>
    </section>
  );
}

// 긴 이름은 가운데를 줄인다 — 'part2'·'part3'처럼 끝만 다른 자료가 똑같이 잘려 보였다(2026-11-01)
function midTrim(name: string, max = 17) {
  return name.length <= max ? name : `${name.slice(0, max - 7)}…${name.slice(-6)}`;
}

function WeekGroups({ docs, active, onOpen, onManage, onChanged }: {
  docs: SourceDocumentOut[]; active: string | null; onOpen: (id: string) => void; onManage: (d: SourceDocumentOut) => void; onChanged: () => void;
}) {
  const t = useT();
  // 주차별로 묶고, 묶음 안은 끌어 정한 순서(position) → 올린 순서
  const groups = useMemo(() => {
    const sorted = [...docs].sort((a, b) => (a.position ?? 1e9) - (b.position ?? 1e9) || a.created_at.localeCompare(b.created_at));
    const m = new Map<number | null, SourceDocumentOut[]>();
    for (const d of sorted) m.set(d.week ?? null, [...(m.get(d.week ?? null) ?? []), d]);
    return [...m.entries()].sort(([a], [b]) => (a === null ? 1 : b === null ? -1 : a - b));
  }, [docs]);
  // 끌어서 순서 바꾸기 — 다른 주차 위에 놓으면 그 주차로도 옮긴다
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const drop = async (targetWeek: number | null, beforeId: string | null) => {
    const moving = docs.find((d) => d.id === dragId);
    setDragId(null);
    setOverId(null);
    if (!moving || beforeId === moving.id) return;
    const flat = groups.flatMap(([, ds]) => ds).filter((d) => d.id !== moving.id);
    const at = beforeId ? flat.findIndex((d) => d.id === beforeId) : flat.map((d) => d.week ?? null).lastIndexOf(targetWeek) + 1;
    flat.splice(at < 0 ? flat.length : at, 0, moving);
    if ((moving.week ?? null) !== targetWeek) await api.setDocumentWeek(moving.id, targetWeek);
    await api.setDocumentOrder(flat.map((d) => d.id));
    onChanged();
  };
  const [picking, setPicking] = useState<string | null>(null);   // 주차 고르는 자료(브라우저 대화창 대신 작은 칸)
  const setWeek = async (d: SourceDocumentOut, week: number | null) => {
    setPicking(null);
    await api.setDocumentWeek(d.id, week);
    onChanged();
  };
  if (docs.length === 0) return <p className="px-2 py-2 text-meta text-ink-faint">–</p>;
  return (
    <>
      {groups.map(([week, ds]) => (
        <div key={week ?? "none"} className="mt-2">
          <div className="px-1 pb-1 text-micro text-ink-faint"
            onDragOver={(e) => dragId && e.preventDefault()} onDrop={(e) => (e.preventDefault(), void drop(week, null))}>
            {week === null ? t("주차 없음") : t("{n}주차", { n: week })}
          </div>
          {ds.map((d) => (
            <div key={d.id} draggable onDragStart={(e) => {
              setDragId(d.id);
              e.dataTransfer.effectAllowed = "move";
            }}
              onDragEnd={() => (setDragId(null), setOverId(null))}
              onDragOver={(e) => {
                if (!dragId) return;
                e.preventDefault();
                setOverId(d.id);
              }}
              onDrop={(e) => {
                e.preventDefault();
                void drop(week, d.id);
              }}
              className={cn("group flex items-center gap-2 rounded-lg px-2 py-1.5 text-meta hover:bg-sunken", active === d.id && "bg-sunken",
                dragId === d.id && "opacity-40", overId === d.id && dragId !== d.id && "shadow-[inset_0_2px_0_var(--color-accent)]")}>
              <button type="button" onClick={() => onOpen(d.id)} className="flex min-w-0 flex-1 items-center gap-2 text-left">
                <Icon name="file" size={14} />
                <span title={d.filename} className={cn("min-w-0 flex-1 truncate", active === d.id && "font-semibold")}>{midTrim(d.filename.replace(/\.[^.]+$/, ""))}</span>
                {(d.status === "indexing" || d.status === "pending") && <span className="size-1.5 animate-pulse rounded-full bg-state-learning" title={t("처리 중")} />}
                {d.status === "awaiting_confirmation" && <span className="size-1.5 rounded-full bg-state-due" title={t("확인 대기")} />}
              </button>
              <span className="relative">
                <button type="button" onClick={() => setPicking((p) => (p === d.id ? null : d.id))} aria-label={t("주차")} title={t("주차")}
                  aria-expanded={picking === d.id}
                  className={cn("grid size-6 place-items-center rounded-md text-ink-faint hover:text-ink", picking === d.id ? "opacity-100" : "opacity-0 group-hover:opacity-100")}>
                  <Icon name="calendar" size={13} />
                </button>
                {picking === d.id && (
                  <div role="menu" className="absolute top-7 right-0 z-30 w-48 rounded-xl bg-surface p-2 shadow-[0_8px_24px_rgb(0_0_0/0.1)]">
                    <div className="grid grid-cols-4 gap-1">
                      {Array.from({ length: 16 }, (_, i) => i + 1).map((w) => (
                        <button key={w} type="button" onClick={() => void setWeek(d, w)}
                          className={cn("rounded-sm py-1 text-meta tabular-nums hover:bg-sunken", d.week === w && "bg-ink text-surface hover:bg-ink")}>{w}</button>
                      ))}
                    </div>
                    <button type="button" onClick={() => void setWeek(d, null)}
                      className="mt-1 w-full rounded-sm py-1 text-meta text-ink-muted hover:bg-sunken">{t("주차 없음")}</button>
                  </div>
                )}
              </span>
              <button type="button" onClick={() => onManage(d)} aria-label={t("자료 정보")} title={t("자료 정보")}
                className="grid size-6 place-items-center rounded-md text-ink-faint opacity-0 group-hover:opacity-100 hover:text-ink">
                <Icon name="settings" size={13} />
              </button>
            </div>
          ))}
        </div>
      ))}
    </>
  );
}

function ImportLoose({ docs, onPick }: { docs: SourceDocumentOut[]; onPick: (id: string) => Promise<void> }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  if (docs.length === 0) return null;
  return (
    <span className="relative">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-label={t("노트북 밖 자료 가져오기")} title={t("노트북 밖 자료 가져오기")}
        className="grid size-7 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink">
        <Icon name="inbox" size={15} />
      </button>
      {open && (
        <div className="absolute top-8 right-0 z-20 max-h-72 w-60 overflow-y-auto rounded-xl bg-surface p-1 shadow-[0_8px_24px_rgb(0_0_0/0.1)]">
          {docs.map((d) => (
            <button key={d.id} type="button" onClick={() => void onPick(d.id).then(() => setOpen(false))}
              className="block w-full truncate rounded-sm px-2 py-1.5 text-left text-meta hover:bg-sunken">{d.filename}</button>
          ))}
        </div>
      )}
    </span>
  );
}

function EmptyState({ onUpload }: { onUpload: () => void }) {
  const t = useT();
  return (
    <div data-ui className="flex h-full flex-col items-center justify-center gap-3 text-ink-muted">
      <Icon name="upload" size={28} />
      <button type="button" onClick={onUpload} className="rounded-md bg-accent px-4 py-2 text-ui text-on-accent">{t("자료 올리기")}</button>
    </div>
  );
}

function RecordingView({ rec, onOpenPage, canReplay, onReplay, focus }: {
  rec: RecordingOut; onOpenPage: (sourceId: string, page: number) => void; canReplay: boolean; onReplay: (speed: number) => void;
  focus?: { tMs: number; nonce: number } | null; // 수업 정보의 근거 말 — 그 조각으로 내려가 잠깐 밝힌다
}) {
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const hit = focus ? (rec.segments.find((s) => s.t_start_ms <= focus.tMs && focus.tMs < s.t_end_ms) ??
    rec.segments.reduce<TranscriptSegmentOut | null>((b, s) => (!b || Math.abs(s.t_start_ms - focus.tMs) < Math.abs(b.t_start_ms - focus.tMs) ? s : b), null)) : null;
  useEffect(() => {
    if (!hit) return;
    box.current?.querySelector(`[data-seg="${hit.id}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [hit, focus?.nonce]);
  // 언어(12-03) — 조각마다 EN·KO·섞임 표시, 언어로 거르기, 영어(섞인) 조각은 누를 때만 한국어로(저장 안 함, 몇 원)
  const [langFilter, setLangFilter] = useState<"all" | "en" | "ko">("all");
  const [ko, setKo] = useState<Record<number, string | "…" | "error">>({});
  const counts = { en: rec.segments.filter((s) => s.lang === "en" || s.lang === "mixed").length, ko: rec.segments.filter((s) => s.lang === "ko").length };
  const shown = rec.segments.filter((s) => langFilter === "all" || (langFilter === "ko" ? s.lang === "ko" : s.lang === "en" || s.lang === "mixed"));
  const translate = (seq: number) => {
    setKo((m) => ({ ...m, [seq]: "…" }));
    api.translateSegment(rec.id, seq).then((r) => setKo((m) => ({ ...m, [seq]: r.text })), () => setKo((m) => ({ ...m, [seq]: "error" })));
  };
  return (
    <div ref={box} data-ui className="h-full overflow-y-auto">
      <div className="mx-auto max-w-reading px-6 py-8">
        <div className="mb-1 flex items-center gap-2 text-meta text-ink-muted">
          <Icon name="mic" size={14} /> {new Date(rec.started_at).toLocaleString()} · {formatClock(rec.duration_ms)}
        </div>
        <h2 className="mb-4 font-serif text-title">{rec.title}</h2>
        {canReplay && (
          <div className="mb-6 flex items-center gap-1.5">
            <span className="mr-1 text-meta text-ink-muted"><Icon name="play" size={13} /> {t("수업처럼 재생")}</span>
            {[1, 5, 20].map((x) => (
              <button key={x} type="button" onClick={() => onReplay(x)}
                className="rounded-md bg-sunken px-2.5 py-1 text-meta tabular-nums hover:bg-line">×{x}</button>
            ))}
          </div>
        )}
        {rec.segments.length === 0 && <p className="hint">{t("전사된 내용이 없어요.")}</p>}
        {counts.en > 0 && counts.ko > 0 && (
          <div className="mb-5 flex items-center gap-1.5 text-meta">
            {([["all", t("전체")], ["en", t("영어 {n}", { n: counts.en })], ["ko", t("한국어 {n}", { n: counts.ko })]] as const).map(([k, label]) => (
              <button key={k} type="button" onClick={() => setLangFilter(k)}
                className={cn("rounded-full px-3 py-1", langFilter === k ? "bg-ink text-surface" : "bg-sunken text-ink-muted hover:text-ink")}>{label}</button>
            ))}
          </div>
        )}
        <ol className="flex flex-col gap-3">
          {shown.map((s) => (
            <li key={s.id} data-seg={s.id}
              className={cn("flex gap-3 rounded-md transition-colors duration-(--dur-slow)", hit?.id === s.id && "-mx-2 bg-accent-soft/50 px-2 py-1")}>
              <span className="w-12 flex-none pt-0.5 text-meta text-ink-faint tabular-nums">
                {formatClock(s.t_start_ms)}
                {s.lang && <span className="mt-1 block text-[10px] font-semibold tracking-wide text-ink-faint">{s.lang === "mixed" ? t("섞임") : s.lang.toUpperCase()}</span>}
              </span>
              <p className="m-0 flex-1 text-body text-ink">
                {s.text}
                {(s.lang === "en" || s.lang === "mixed") && !ko[s.seq] && (
                  <button type="button" onClick={() => translate(s.seq)}
                    className="ml-2 rounded-sm bg-sunken px-1.5 py-0.5 align-middle text-micro text-ink-muted hover:text-ink">{t("한국어로")}</button>
                )}
                {ko[s.seq] && (
                  <span className="mt-1.5 block rounded-md bg-sunken px-2.5 py-1.5 text-meta text-ink-muted">
                    {ko[s.seq] === "…" ? t("옮기는 중...") : ko[s.seq] === "error" ? t("옮기지 못했어요.") : ko[s.seq]}
                  </span>
                )}
                {s.page && (s.source_id ?? rec.source_id) && (
                  <button type="button" onClick={() => onOpenPage((s.source_id ?? rec.source_id)!, s.page!)}
                    className="ml-2 rounded-sm bg-sunken px-1.5 py-0.5 align-middle text-micro text-ink-muted hover:text-ink">p.{s.page}</button>
                )}
              </p>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

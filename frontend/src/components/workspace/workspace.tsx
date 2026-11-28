"use client";

// 노트북(2026-09-30, 사용자 피드백 — Gemini 노트북·NotebookLM식 배치). 한 화면에 세 칸:
//   왼쪽 자료(문서 목록·추가·그래프 표시 선택) | 가운데 개념 지도 + 아래 질문칸 | 오른쪽 스튜디오(복습·주제별 학습·노드 상세)
// 기능은 이전 화면(문서·업로드·그래프·진단·질문하기·승인 큐)과 같고 배치만 바꿨다 — 이전 배치는 태그 v0.13.
// 뉴모픽: 양옆 칸은 떠 있는 판, 가운데 지도는 오목한 작업대.
// 가운데 칸은 [그래프 | 지도 | 원문] 전환: 자료를 누르면 노트북에 남은 채 그 문서의 학습 지도,
// 인용·개념·목차의 "p.12"는 원문 그 쪽. 주소는 ?doc=&view=map|reader(&page=&atom=) — 뒤로가기가 된다.
// 그래프는 전환해도 떼지 않는다(배치를 다시 계산하지 않게) — 지도·원문이 그 위를 덮는다.

import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { GraphCanvas, type GraphCanvasHandle, type GraphFilter } from "@/components/graph/graph-canvas";
import { STATE_LABEL } from "@/components/graph/node-inspector";
import { GraphTuningPanel } from "@/components/graph/graph-tuning-panel";
import { LearningMap } from "@/components/reader/learning-map";
import type { ReaderTarget } from "@/components/reader/pdf-reader";
import { TextReader } from "@/components/reader/text-reader";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import { applyTuning, DEFAULT_TUNING, type GraphTuning } from "@/lib/graph-tuning";
import { usePresence } from "@/lib/presence";
import { useNotebookNav } from "@/lib/notebook-nav";
import { openScopedQuiz } from "@/lib/review-session";
import type { GraphNodeDetailOut, GraphResponse, NodeState, ScopedSessionIn, SourceDocumentOut } from "@/lib/types";
import { GraphHoverCard } from "@/components/graph/hover-card";
import { AskDock } from "./ask-dock";
import { SourcesPanel } from "./sources-panel";
import { ConceptPanel } from "./concept-panel";
import { TidyCorner } from "./tidy-corner";
import { cn } from "@/lib/cn";

// pdf.js는 원문을 처음 열 때만 불러온다
const PdfReader = dynamic(() => import("@/components/reader/pdf-reader").then((m) => m.PdfReader), { ssr: false });

const STATES: NodeState[] = ["weak", "due", "learning", "mastered", "unlearned", "isolated"];
const DEBUG_KEY = "synapse.graph.debug";
const WIDE_KEY = "synapse.graph.wide"; // 관계 넓게 보기(브라우저마다 기억)
const TUNING_KEY = "synapse.graph.tuning";

function readTuning(): GraphTuning {
  try {
    const v = JSON.parse(localStorage.getItem(TUNING_KEY) ?? "null");
    if (v) return { ...DEFAULT_TUNING, ...v, predicates: { ...DEFAULT_TUNING.predicates, ...v.predicates } };
  } catch {
    // 저장소가 막혀 있어도 기본값으로
  }
  return DEFAULT_TUNING;
}
type View = "graph" | "map" | "reader";

function readView(): {
  view: View; doc: string | null; page: number | null; atom: string | null; hl: string | null; pageEnd: number | null;
} {
  const q = new URLSearchParams(window.location.search);
  const doc = q.get("doc");
  const v = q.get("view");
  const view: View = doc && (v === "map" || v === "reader") ? v : "graph";
  // hl·pe = 인용 문장 기준으로 찾은 원문 조각·찾을 쪽 끝 — 새로고침·뒤로가기에도 같은 곳을 밝힌다
  return {
    view, doc, page: Number(q.get("page")) || null, atom: q.get("atom"), hl: q.get("hl"), pageEnd: Number(q.get("pe")) || null,
  };
}
const PREF_KEY = "synapse.notebook.panels";

function readPanels(): { left: boolean; right: boolean } {
  const wide = window.innerWidth >= 1100; // 좁은 화면에서는 양옆 칸이 지도를 덮으므로 닫고 시작
  try {
    const v = JSON.parse(localStorage.getItem(PREF_KEY) ?? "null");
    if (v && wide) return { left: !!v.left, right: !!v.right };
  } catch {
    // 저장소가 막혀 있어도 동작한다
  }
  return { left: wide, right: wide };
}

// collectionId = 노트북 화면 안에서 쓸 때 — 그 노트북 문서만 그래프·지도에 올리고, 자료 칸(노트북에 따로 있다)은 숨긴다.
// 노트북은 보기(그래프·배우는 길)를 자기 탭으로 고르고(fixedView), 원문은 노트북 원문 탭에서 연다(onOpenSource) — 원문 뷰어를 둘 두지 않는다
export function Workspace({ collectionId, fixedView, docId: fixedDoc, scopeDoc, onOpenSource }: {
  collectionId?: string;
  fixedView?: "graph" | "map";
  docId?: string | null;
  onOpenSource?: (sourceId: string, page: number | null) => void;
  scopeDoc?: string | null;   // 노트북 관계망 범위 — 없으면 노트북의 모든 자료(보기 전환·자료 고르기는 노트북 탭 줄에)
} = {}) {
  const t = useT();
  const nav = useNotebookNav();
  const [data, setData] = useState<GraphResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<GraphNodeDetailOut | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  // 노트북 관계망은 연결 없는 개념(고립)을 기본으로 숨긴다 — '정리 필요' 줄 대신 거르기에서 켠다(2026-11-01)
  const [activeStates, setActiveStates] = useState<Set<NodeState>>(new Set(collectionId ? STATES.filter((x) => x !== "isolated") : STATES));
  const [filterOpen, setFilterOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [sourceIds, setSourceIds] = useState<Set<string> | null>(null);
  const [panels, setPanels] = useState({ left: true, right: true });
  // 양옆 칸은 폭이 줄며 닫힌다(지도가 부드럽게 넓어진다) — 닫힌 뒤 잠깐 남겨 두고 .is-closing
  const leftCol = usePresence(panels.left, 260);
  const rightOpen = panels.right && !!selectedId;   // 오른쪽 칸 = 개념 패널 — 고른 개념이 있을 때만
  const rightCol = usePresence(rightOpen, 260);
  const [askFocus, setAskFocus] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const handleRef = useRef<GraphCanvasHandle | null>(null);
  const [view, setView] = useState<View>("graph");
  const [docId, setDocId] = useState<string | null>(null);
  const [target, setTarget] = useState<ReaderTarget | null>(null);
  const [docs, setDocs] = useState<SourceDocumentOut[]>([]);
  const nonce = useRef(0);
  const overlay = usePresence(view !== "graph", 220);
  const [lastView, setLastView] = useState<Exclude<View, "graph">>("map");
  // 그래프 임계값 디버그(?debug=1 · Ctrl+Shift+D) — 켜 둔 동안만 화면에서 거른다
  const [debug, setDebug] = useState(false);
  const [wide, setWide] = useState(false);
  const [tuning, setTuning] = useState<GraphTuning>(DEFAULT_TUNING);
  const [appliedTuning, setAppliedTuning] = useState<GraphTuning>(DEFAULT_TUNING);
  const debugPanel = usePresence(debug, 200);
  if (view !== "graph" && view !== lastView) setLastView(view);

  // 문구 함수(t)는 언어가 바뀔 때마다 새로 만들어진다 — 의존성에 넣으면 언어를 바꿀 때 노트북 전체가 초기화되고 그래프를 다시 받았다.
  // 오류 문구만 ref로 읽는다. 요청마다 번호를 매겨 늦게 온 옛 응답이 새 응답을 덮지 않게 한다(코드 리뷰 2026-10-12).
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const graphReq = useRef(0);
  const loadGraph = useCallback(() => {
    const req = ++graphReq.current;
    setError(null);
    api.graph().then(
      (d) => req === graphReq.current && setData(d),
      () => req === graphReq.current && setError(tRef.current(tk("개념 지도를 불러오지 못했습니다."))),
    );
    setRefreshKey((k) => k + 1);
  }, []);
  const docRef = useRef<string | null>(null);

  // 주소 → 가운데 칸 상태. 원자문서(atom)가 있으면 그 원문 조각을 받아 하이라이트한다
  const applyLocation = useCallback(() => {
    const v = readView();
    setView(v.view);
    setDocId(v.doc);
    docRef.current = v.doc;
    if (v.view === "reader" && v.doc && v.page) {
      const page = v.page;
      const mine = ++nonce.current;
      setTarget({ page, anchor: v.hl, pageEnd: v.pageEnd, nonce: mine });
      if (v.atom && !v.hl)
        api.getAtomic(v.atom).then(
          // 그사이 다른 쪽·문서로 옮겼으면(nonce가 바뀜) 늦게 온 응답으로 화면을 다시 끌어가지 않는다
          (a) => a.anchor_text && nonce.current === mine && setTarget({ page: a.page ?? page, anchor: a.anchor_text, nonce: ++nonce.current }),
          () => undefined,
        );
    }
  }, []);

  useEffect(() => {
    let on = new URLSearchParams(window.location.search).get("debug") === "1";
    try {
      on ||= localStorage.getItem(DEBUG_KEY) === "1";
    } catch {
      // 무시
    }
    try {
      setWide(localStorage.getItem(WIDE_KEY) === "1");
    } catch {
      // 무시
    }
    const saved = readTuning();
    setTuning(saved);
    setAppliedTuning(saved);
    setDebug(on);
  }, []);

  // 슬라이더를 움직이는 동안 매번 다시 그리지 않게 잠깐 모았다가 적용한다
  useEffect(() => {
    const timer = setTimeout(() => {
      setAppliedTuning(tuning);
      try {
        localStorage.setItem(TUNING_KEY, JSON.stringify(tuning));
      } catch {
        // 무시
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [tuning]);

  const toggleDebug = useCallback((on: boolean) => {
    setDebug(on);
    try {
      localStorage.setItem(DEBUG_KEY, on ? "1" : "0");
    } catch {
      // 무시
    }
  }, []);

  const tuned = useMemo(() => (data && debug ? applyTuning(data, appliedTuning) : null), [data, debug, appliedTuning]);
  // 자료 칸에서 체크한 문서의 노드만 그래프에 올린다 — 숨기기만 하면 안 보이는 노드도 배치(힘 계산)에 끼어
  // 보이는 문서의 노드 위치가 다른 문서에 끌려간다(2026-10-09 사용자 피드백). 간선은 양 끝이 남은 것만.
  // 엄격하게(기본) = 골격 관계만, 넓게 = 고립·약한 노드를 잇는 보기 보조 간선(tier=relaxed)도 — 이전처럼 전부는 아니다
  useEffect(() => {
    if (collectionId && fixedView) setSourceIds(scopeDoc ? new Set([scopeDoc]) : null);
  }, [collectionId, fixedView, scopeDoc]);
  const scoped = useMemo(() => {
    const base = tuned?.data ?? data;
    if (!base) return base;
    const inScope = collectionId ? new Set(docs.filter((d) => d.collection_id === collectionId).map((d) => d.id)) : null;
    const allowed = inScope && sourceIds ? new Set([...sourceIds].filter((id) => inScope.has(id))) : (inScope ?? sourceIds);
    const nodes = allowed ? base.nodes.filter((n) => n.source_ids.some((id) => allowed.has(id))) : base.nodes;
    const keep = new Set(nodes.map((n) => n.id));
    const edges = base.edges.filter((e) => keep.has(e.source) && keep.has(e.target) && (wide || e.tier !== "relaxed"));
    return { ...base, nodes, edges };
  }, [data, tuned, sourceIds, wide, collectionId, docs]);
  const hasRelaxed = useMemo(() => !!data?.edges.some((e) => e.tier === "relaxed"), [data]);

  const toggleWide = useCallback(() => {
    setWide((on) => {
      try {
        localStorage.setItem(WIDE_KEY, on ? "0" : "1");
      } catch {
        // 무시
      }
      return !on;
    });
  }, []);

  useEffect(() => {
    setPanels(readPanels());
    const q = new URLSearchParams(window.location.search);
    const initial = q.get("node");
    if (initial) setSelectedId(initial);
    if (q.get("ask")) setAskFocus(true);
    applyLocation();
    loadGraph();
  }, [loadGraph, applyLocation]);

  useEffect(() => {
    api.listDocuments().then(setDocs, () => undefined);
  }, [refreshKey]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(timer);
  }, [notice]);

  const setPanel = (side: "left" | "right", open: boolean) =>
    setPanels((p) => {
      const next = { ...p, [side]: open };
      try {
        localStorage.setItem(PREF_KEY, JSON.stringify(next));
      } catch {
        // 무시
      }
      return next;
    });

  // 노드 선택은 방문 기록에 쌓는다 — 브라우저 뒤로가기가 직전 선택으로 돌아간다
  useEffect(() => {
    const onPop = () => {
      setSelectedId(new URLSearchParams(window.location.search).get("node"));
      applyLocation();
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [applyLocation]);

  const pushView = useCallback((next: View, doc: string | null, page?: number | null, hl?: { anchor?: string | null; pageEnd?: number | null }) => {
    setView(next);
    setDocId(doc);
    // 다른 문서로 바꾸면 이전 문서의 원문 위치(쪽·조각)를 버린다 — 예전엔 B를 열어도 A의 12쪽·조각을 찾으러 갔다(코드 리뷰 2026-10-12).
    // openSource는 이 뒤에 새 위치를 다시 넣는다
    if (doc !== docRef.current) {
      setTarget(null);
      nonce.current++;
    }
    docRef.current = doc;
    const url = new URL(window.location.href);
    if (next === "graph") {
      url.searchParams.delete("view");
    } else {
      url.searchParams.set("view", next);
      if (doc) url.searchParams.set("doc", doc);
    }
    if (page) url.searchParams.set("page", String(page));
    else url.searchParams.delete("page");
    url.searchParams.delete("atom");
    url.searchParams.delete("ask");
    if (page && hl?.anchor) url.searchParams.set("hl", hl.anchor);
    else url.searchParams.delete("hl");
    if (page && hl?.pageEnd && hl.pageEnd > page) url.searchParams.set("pe", String(hl.pageEnd));
    else url.searchParams.delete("pe");
    if (url.href !== window.location.href) window.history.pushState(null, "", url);
  }, []);

  const openDoc = useCallback((id: string) => pushView("map", id), [pushView]);
  // 원문 그 쪽으로 — 인용·개념 상세·학습 지도·목차가 부른다
  const openSource = useCallback(
    (sourceId: string, page: number, anchor?: string | null, pageEnd?: number | null) => {
      if (onOpenSource) return onOpenSource(sourceId, page);
      pushView("reader", sourceId, page, { anchor, pageEnd });
      setTarget({ page, anchor, pageEnd, nonce: ++nonce.current });
    },
    [pushView, onOpenSource],
  );

  const select = useCallback((id: string | null) => {
    setSelectedId(id);
    const url = new URL(window.location.href);
    if (url.searchParams.get("node") !== id) {
      if (id) url.searchParams.set("node", id);
      else url.searchParams.delete("node");
      url.searchParams.delete("ask");
      window.history.pushState(null, "", url);
    }
    if (id) setPanels((p) => (p.right ? p : { ...p, right: true })); // 상세는 오른쪽 칸에 열린다
  }, []);

  const pick = useCallback(
    (id: string) => {
      select(id);
      handleRef.current?.focus(id);
    },
    [select],
  );

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setDetailLoading(false);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    api.graphNode(selectedId)
      .then((d) => !cancelled && setDetail(d))
      .catch(() => !cancelled && setDetail(null))
      .finally(() => !cancelled && setDetailLoading(false));
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el?.tagName === "INPUT" || el?.tagName === "TEXTAREA" || el?.isContentEditable) return;
      if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "d") {
        e.preventDefault();
        toggleDebug(!debug);
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "Escape") {
        if (selectedId) select(null);
        else if (view !== "graph") pushView("graph", docId);
      }
      if (e.key === "/") {
        e.preventDefault();
        setAskFocus(false);
        requestAnimationFrame(() => setAskFocus(true)); // 질문칸으로
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [select, selectedId, view, docId, pushView, debug, toggleDebug]);

  const counts = useMemo(() => {
    const c: Record<NodeState, number> = { weak: 0, due: 0, learning: 0, mastered: 0, unlearned: 0, isolated: 0 };
    scoped?.nodes.forEach((n) => c[n.state]++);
    return c;
  }, [scoped]);

  const filter = useMemo<GraphFilter>(
    () => ({ states: activeStates, category: null, sourceIds, search }),
    [activeStates, sourceIds, search],
  );

  async function startCohortReview(community: number, label: string) {
    try {
      const session = await api.sessionFromCohort(community);
      if (session.card_ids.length === 0) return setNotice(t("이 주제에는 아직 카드가 없습니다."));
      nav.startCards(session.card_ids, t("노드군 복습 · {label}", { label }));
    } catch {
      setNotice(t("복습 세션을 만들지 못했습니다."));
    }
  }

  // 범위 퀴즈 — 개념 패널 '이 개념 퀴즈', 자료·묶음 ⋯ 메뉴 '퀴즈'
  async function startQuiz(body: ScopedSessionIn, label: string) {
    try {
      if (!(await openScopedQuiz(body, label, nav.startCards))) setNotice(t("이 범위에는 아직 카드가 없습니다."));
    } catch {
      setNotice(t("복습 세션을 만들지 못했습니다."));
    }
  }

  function toggleState(s: NodeState) {
    setActiveStates((prev) => {
      const next = new Set(prev);
      if (next.has(s)) next.delete(s);
      else next.add(s);
      return next;
    });
  }

  // 노트북이 고른 보기·자료를 따른다(배우는 길은 그 자료의 지도)
  const fixedTarget = fixedView === "map"
    ? (docs.find((d) => d.id === fixedDoc && d.status === "ready") ?? docs.find((d) => d.status === "ready" && (!collectionId || d.collection_id === collectionId)))?.id ?? null
    : null;
  useEffect(() => {
    if (!fixedView) return;
    if (fixedView === "graph" && view !== "graph") pushView("graph", docRef.current);
    else if (fixedView === "map" && fixedTarget && (view !== "map" || docRef.current !== fixedTarget)) pushView("map", fixedTarget);
  }, [fixedView, fixedTarget, view, pushView]);

  const currentDoc = docs.find((d) => d.id === docId) ?? null;
  // 아직 고른 문서가 없으면 지도·원문 단추는 첫 처리 완료 문서를 연다
  const viewDoc = currentDoc ?? docs.find((d) => d.status === "ready") ?? null;
  const cls = `notebook${panels.left && !collectionId ? " left-open" : ""}${rightOpen ? " right-open" : ""}${collectionId ? " embedded" : ""}${fixedView ? ` fixed-${fixedView}` : ""}`;
  return (
    <div className={cls}>
      {leftCol.mounted && !collectionId && (
        <div className={`nb-col nb-col-left${leftCol.closing ? " is-closing" : ""}`}>
          <SourcesPanel
            checked={sourceIds}
            onChecked={setSourceIds}
            onReadyChanged={loadGraph}
            activeDocId={view === "graph" ? null : docId}
            onOpenDoc={openDoc}
            onQuiz={(body, label) => void startQuiz(body, label)}
          />
        </div>
      )}

      <div className="nb-center">
        <div className="nb-toolbar">
          {!collectionId && (
            <button
              type="button"
              className={`nb-icon-btn${panels.left ? " on" : ""}`}
              onClick={() => setPanel("left", !panels.left)}
              aria-label={t("자료 칸 열고 닫기")}
              title={t("자료")}
            >
              <Icon name="panel-left" size={18} />
            </button>
          )}
          {!fixedView && <div className="seg-switch nb-views" role="tablist" aria-label={t("가운데 칸 보기")}>
            <button type="button" role="tab" aria-selected={view === "graph"} className={view === "graph" ? "on" : undefined} onClick={() => pushView("graph", docId)}>
              <Icon name="graph" size={14} /> <span>{t("그래프")}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "map"}
              className={view === "map" ? "on" : undefined}
              disabled={!viewDoc}
              title={viewDoc ? undefined : t("처리가 끝난 자료가 아직 없습니다")}
              onClick={() => viewDoc && pushView("map", viewDoc.id)}
            >
              <Icon name="timeline" size={14} /> <span>{t("지도")}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "reader"}
              className={view === "reader" ? "on" : undefined}
              disabled={!viewDoc}
              title={viewDoc ? undefined : t("처리가 끝난 자료가 아직 없습니다")}
              onClick={() => viewDoc && pushView("reader", viewDoc.id)}
            >
              <Icon name="book" size={14} /> <span>{t("원문")}</span>
            </button>
          </div>}
          {view === "graph" ? (
            fixedView ? (
              // 노트북 관계망 — 학습 지도와 같은 한 줄(찾기·거르기 왼쪽, 개수 오른쪽, 아래 가로줄 없음). 상태 칩·정리 필요 줄은 거르기 안으로
              <div data-ui className="flex w-full items-center gap-1.5 px-[18px] pt-3 pb-2">
                <label className="flex h-8 items-center gap-1.5 rounded-md border border-line bg-surface px-2 text-ink-muted focus-within:border-line-strong">
                  <Icon name="search" size={14} />
                  <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("개념 찾기")} aria-label={t("개념 찾기")}
                    onKeyDown={(e) => {
                      if (e.key !== "Enter" || !data) return;
                      const q = search.trim().toLowerCase();
                      const hit = q && data.nodes.find((n) => n.label.toLowerCase().includes(q));
                      if (hit) pick(hit.id);
                    }}
                    className="w-32 bg-transparent text-meta text-ink outline-none" />
                </label>
                <span className="relative">
                  <button type="button" onClick={() => setFilterOpen((o) => !o)} aria-expanded={filterOpen}
                    className={cn("flex h-8 items-center gap-1.5 rounded-md px-2.5 text-meta hover:bg-sunken hover:text-ink",
                      activeStates.size < STATES.length - 1 || activeStates.has("isolated") || wide ? "text-ink" : "text-ink-muted")}>
                    <Icon name="filter" size={14} /> {t("거르기")}
                  </button>
                  {filterOpen && (
                    <div className="absolute top-9 left-0 z-30 w-56 rounded-md border border-line bg-surface p-1.5 shadow-[0_8px_24px_rgb(0_0_0/0.1)]">
                      {STATES.map((st) => (
                        <label key={st} className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-meta hover:bg-sunken">
                          <input type="checkbox" checked={activeStates.has(st)} onChange={() => toggleState(st)} />
                          <span className={`st-dot st-${st}`} />
                          <span className="flex-1">{st === "isolated" ? t("연결 없는 개념") : t(STATE_LABEL[st])}</span>
                          <span className="text-micro text-ink-faint tabular-nums">{counts[st]}</span>
                        </label>
                      ))}
                      {hasRelaxed && (
                        <label className="mt-1 flex cursor-pointer items-center gap-2 border-t border-line px-2 pt-2 pb-1 text-meta">
                          <input type="checkbox" checked={wide} onChange={toggleWide} /> {t("관계 넓게 보기")}
                        </label>
                      )}
                    </div>
                  )}
                </span>
                <span className="ml-auto text-micro text-ink-faint tabular-nums">{t("개념 {n}개", { n: scoped?.nodes.length ?? 0 })}</span>
              </div>
            ) : (
            <>
            <input
              className="graph-search"
              placeholder={t("개념 찾기")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== "Enter" || !data) return;
                const q = search.trim().toLowerCase();
                const hit = q && data.nodes.find((n) => n.label.toLowerCase().includes(q));
                if (hit) pick(hit.id);
              }}
            />
            <div className="graph-chips">
              {STATES.map((s) => (
                <button
                  key={s}
                  type="button"
                  className={activeStates.has(s) ? `chip chip-${s} on` : `chip chip-${s}`}
                  onClick={() => toggleState(s)}
                  aria-pressed={activeStates.has(s)}
                  title={t(STATE_LABEL[s])}
                >
                  <span className="dot" />
                  <span className="chip-label">{t(STATE_LABEL[s])}</span>
                  <span className="chip-n">{counts[s]}</span>
                </button>
              ))}
            </div>
            {hasRelaxed && (
              <span className="graph-wide">
                <button
                  type="button"
                  className={wide ? "chip on" : "chip"}
                  onClick={toggleWide}
                  aria-pressed={wide}
                  title={t("관계 넓게 보기")}
                >
                  <Icon name="graph" size={14} />
                  <span className="chip-label">{t("관계 넓게 보기")}</span>
                </button>
                <InfoTip>
                  <p>{t("기본은 문서가 실제로 보여 주는 관계만 엄격하게 그립니다.")}</p>
                  <p>{t("넓게 보기는 연결이 적은 개념에 한해, 같은 문단에 자주 함께 나오는 개념과 너무 당연해서 뺐던 관계를 연한 선으로 더합니다. 학습 상태·핵심도 계산에는 쓰지 않습니다.")}</p>
                </InfoTip>
              </span>
            )}
            </>
            )
          ) : null /* 지도·원문의 문서는 왼쪽 자료 칸에서만 고른다(고르는 곳이 두 군데였다) */}
        </div>

        <div className="graph-stage nb-stage">
          {error ? (
            <p className="error-text nb-pad">{error}</p>
          ) : !data ? (
            <p className="hint nb-pad">{t("개념 지도를 불러오는 중...")}</p>
          ) : data.nodes.length === 0 ? (
            <div className="nb-empty-map">
              <p>{t("아직 개념 지도가 비어 있습니다.")}</p>
              <p className="hint">{t("왼쪽 ‘자료’에 강의 노트나 교재를 추가하면 개념과 관계가 여기에 그려집니다.")}</p>
            </div>
          ) : scoped && scoped.nodes.length === 0 ? (
            <div className="nb-empty-map">
              <p className="hint">{t("체크한 자료에 개념이 없습니다. 왼쪽 ‘자료’에서 볼 문서를 체크하세요.")}</p>
            </div>
          ) : (
            <GraphCanvas
              data={scoped ?? data}
              selectedId={selectedId}
              filter={filter}
              onSelect={select}
              rightInset={collectionId && rightOpen ? 380 : 0}
              renderHover={(id) => {
                const n = (scoped ?? data)?.nodes.find((x) => x.id === id);
                return n ? <GraphHoverCard id={id} name={n.label} state={n.state} /> : null;
              }}
              onReady={(h) => {
                handleRef.current = h;
                if (selectedId) h.focus(selectedId);
              }}
            />
          )}

          {/* 노트북 관계망에서도 '정리 필요'(병합·관계 검토 큐) 입구 — 새 노트북 화면에서 끊겼던 것(11-28 회귀 점검) */}
          {view === "graph" && fixedView !== "map" && <TidyCorner onPick={pick} refreshKey={refreshKey} />}
          {view === "graph" && debugPanel.mounted && (
            <GraphTuningPanel
              tuning={tuning}
              onChange={setTuning}
              stats={tuned?.stats ?? null}
              closing={debugPanel.closing}
              onClose={() => toggleDebug(false)}
            />
          )}
          {view === "graph" && data && data.nodes.length > 0 && (
            <div className="nb-map-tools">
              <button type="button" className="btn-ghost nb-tool" onClick={() => handleRef.current?.zoomIn()} title={t("확대")} aria-label={t("확대")}><Icon name="plus" /></button>
              <button type="button" className="btn-ghost nb-tool" onClick={() => handleRef.current?.zoomOut()} title={t("축소")} aria-label={t("축소")}><Icon name="minus" /></button>
              <button type="button" className="btn-ghost nb-tool" onClick={() => handleRef.current?.fit()} title={t("전체 맞춤")} aria-label={t("전체 맞춤")}><Icon name="maximize" /></button>
            </div>
          )}
          {overlay.mounted && docId && (
            <div className={`nb-doc-view${overlay.closing ? " is-closing" : ""}`}>
              <div className="nb-doc-inner" key={`${lastView}-${docId}`}>
                {lastView === "map" ? (
                  <LearningMap
                    single={!!fixedView}
                    sourceId={docId}
                    selectedId={selectedId}
                    onPickConcept={select}
                    onOpenSource={(page, anchor) => openSource(docId, page, anchor)}
                  />
                ) : currentDoc?.file_type && currentDoc.file_type !== "pdf" ? (
                  <TextReader sourceId={docId} target={target} />
                ) : (
                  <PdfReader sourceId={docId} target={target} />
                )}
              </div>
            </div>
          )}
          {/* 원문 보기에서도 질문칸을 남긴다 — p.N으로 원문에 와도 답이 사라지지 않는다 */}
          {/* 노트북 안(collectionId)에서는 오른쪽 채팅 칸이 질문을 맡는다 — 질문칸을 겹쳐 두지 않는다 */}
          {!collectionId && <AskDock autoFocus={askFocus} onPickEntity={view === "graph" ? pick : select} onOpenSource={openSource} />}
        </div>
      </div>

      {rightCol.mounted && (
        <div className={`nb-col nb-col-right${rightCol.closing ? " is-closing" : ""}`}>
          <ConceptPanel
            detail={detail}
            detailLoading={detailLoading}
            onPick={pick}
            onClose={() => select(null)}
            onReview={startCohortReview}
            onQuiz={(entityId, name) => void startQuiz({ entity_ids: [entityId], limit: 20 }, name)}
            onOpenSource={openSource}
            onMakeTask={(entity_id, name) => {
              // 새 할 일의 제목·태그는 지금 화면 언어로 저장된다
              const title = t("공부: {name}", { name });
              return api.createTask({ title, entity_id, tags: [t("공부")] }).then(
                () => setNotice(t("할 일에 추가했습니다 — ‘{title}’", { title })),
                () => setNotice(t("할 일을 만들지 못했습니다.")),
              );
            }}
          />
        </div>
      )}

      {notice && (
        <div className="graph-toast" role="status" onClick={() => setNotice(null)}>
          {notice}
        </div>
      )}
    </div>
  );
}

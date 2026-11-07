"use client";

// 지식 그래프 캔버스 — sigma.js(WebGL 렌더) + d3-force(물리).
//
// 렌더링만 한다. 노드 색(학습 상태)·크기 근거(PageRank)·선행 깊이·대분류는 전부 백엔드가
// 계산해서 내려준다(계층 규칙: frontend에 그래프 지표 계산 금지). 여기서 하는 계산은 "좌표"와
// "라벨을 어디에 그릴 수 있는가"(화면 충돌 검사)뿐이다.
//
// 옵시디언 그래프 뷰와 같은 모델:
//   - 좌표계 = 화면 픽셀(줌 1배 기준). 노드·간선이 줌에 따라 함께 커지고 작아진다(itemSizesReference=positions)
//   - 물리는 d3-force 하나. alpha가 서서히 식어 자연스럽게 멈추고, 드래그하면 재가열했다가 다시 식는다
//   - forceCollide로 노드끼리 겹치지 않는다(드래그 중 일시적인 겹침만 허용)
//   - 라벨은 직접 그린다: 우선순위 순으로 놓아보고 겹치면 생략, 줌아웃하면 서서히 사라진다
//
// sigma는 모듈 평가 시점에 WebGL2RenderingContext를 참조하므로 SSR에서 import하면 죽는다.
// 그래서 useEffect 안에서 동적 import한다.

import Graph from "graphology";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type Sigma from "sigma";
import type { Simulation, SimulationLinkDatum, SimulationNodeDatum } from "d3-force";
import type { GraphResponse, NodeState, Predicate } from "@/lib/types";

export interface GraphCanvasHandle {
  zoomIn: () => void;
  zoomOut: () => void;
  fit: () => void;
  relayout: () => void;
  focus: (id: string) => void;
}

export interface GraphFilter {
  states: Set<NodeState>;
  category: string | null; // null = 전체
  sourceIds: Set<string> | null; // null = 전체 문서. 노트북 자료 패널에서 체크한 문서들
  search: string;
}

interface Props {
  rightInset?: number; // 캔버스 오른쪽을 덮는 패널 폭(px) — 맞춤 계산에서 제외
  data: GraphResponse;
  selectedId: string | null;
  filter: GraphFilter;
  onSelect: (id: string | null) => void;
  onReady: (handle: GraphCanvasHandle) => void;
  // 노드에 올리면 뜨는 작은 카드 — 내용은 부르는 쪽이 그린다. 위치는 여기서 팬·줌·물리를 따라 매 프레임 옮긴다
  renderHover?: (id: string) => ReactNode;
}

interface SimNode extends SimulationNodeDatum {
  id: string;
  r: number;
}
interface SimLink extends SimulationLinkDatum<SimNode> {
  predicate: Predicate;
  cross: boolean;
  relaxed?: boolean; // 넓게 보기 보조 간선 — 약하게 당긴다(배치를 끌고 다니지 않게)
}

const SHOW_WATERMARK = false; // 배경 노드군 이름(임시로 끔)

type Tokens = Record<
  NodeState | "text" | "textMuted" | "bg" | "dim" | "edge" | "edgeFocus" | "focus" | "watermark",
  string
>;

function readTokens(): Tokens {
  const cs = getComputedStyle(document.documentElement);
  const v = (name: string) => cs.getPropertyValue(name).trim();
  return {
    weak: v("--syn-state-weak"),
    isolated: v("--syn-state-isolated"),
    due: v("--syn-state-due"),
    learning: v("--syn-state-learning"),
    mastered: v("--syn-state-mastered"),
    unlearned: v("--syn-bg"), // 미학습 = 채움 없음. 외곽선은 라벨 레이어가 점선으로 그린다
    text: v("--syn-text"),
    textMuted: v("--syn-text-muted"),
    bg: v("--syn-bg"),
    dim: v("--syn-border"),
    edge: v("--syn-edge"), // 모든 간선 한 색(관계 종류는 화살표 머리로)
    edgeFocus: v("--syn-edge-requires"), // 호버·선택한 노드에 닿은 간선

    focus: v("--syn-focus-ring"),
    watermark: v("--syn-cluster-watermark"),
  };
}

// 간선 타입별 스프링. 교차 노드군 연결은 약하고 길게 — 노드군을 흩뜨리면 안 된다.
function linkDistance(l: SimLink): number {
  if (l.relaxed) return 120;
  if (l.cross) return 150;
  if (l.predicate === "PART_OF" || l.predicate === "IS_A") return 55; // 구조 관계(포함·분류)는 가깝게
  if (l.predicate === "REQUIRES" || l.predicate === "SEQUENCE") return 70;
  if (l.predicate === "CONTRADICTS") return 110;
  return 90;
}
function linkStrength(l: SimLink): number {
  if (l.relaxed) return 0.08;
  if (l.cross) return 0.05;
  if (l.predicate === "PART_OF" || l.predicate === "IS_A") return 0.7;
  if (l.predicate === "REQUIRES" || l.predicate === "SEQUENCE") return 0.5;
  return 0.3;
}

function hash01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return ((h >>> 0) % 10000) / 10000;
}

// "위에 있는 것을 먼저 배운다": REQUIRES 간선마다 선행 노드가 후행 노드보다 gap만큼
// 위에 있도록 속도를 조금씩 보정하는 커스텀 힘. sigma 그래프 좌표는 y가 위로 증가한다.
function prerequisiteForce(links: SimLink[], gap = 60, k = 0.12) {
  const req = links.filter((l) => l.predicate === "REQUIRES");
  const force = (alpha: number) => {
    for (const l of req) {
      const pre = l.target as SimNode; // "source REQUIRES target" → target이 선행
      const post = l.source as SimNode;
      const deficit = (post.y ?? 0) + gap - (pre.y ?? 0);
      if (deficit > 0) {
        pre.vy = (pre.vy ?? 0) + deficit * k * alpha;
        post.vy = (post.vy ?? 0) - deficit * k * alpha;
      }
    }
  };
  return force;
}

interface Box {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}
const overlaps = (a: Box, b: Box) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;

export function GraphCanvas({ data, selectedId, filter, onSelect, onReady, rightInset = 0, renderHover }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const underlayRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const sigmaRef = useRef<Sigma | null>(null);
  const viewRef = useRef({ selectedId, filter, hovered: null as string | null });
  const onSelectRef = useRef(onSelect);
  const onReadyRef = useRef(onReady);
  const rightInsetRef = useRef(rightInset);
  // 호버 카드: 어떤 노드인지만 상태로 두고(올리고 내릴 때만 다시 그린다), 위치는 그리기마다 DOM에 직접 쓴다
  const [hoverId, setHoverId] = useState<string | null>(null);
  const hoverBoxRef = useRef<HTMLDivElement>(null);
  const placeHoverRef = useRef<() => void>(() => {});
  useLayoutEffect(() => placeHoverRef.current(), [hoverId]);

  useEffect(() => {
    onSelectRef.current = onSelect;
    onReadyRef.current = onReady;
    rightInsetRef.current = rightInset;
  });

  useEffect(() => {
    viewRef.current = { ...viewRef.current, selectedId, filter };
    sigmaRef.current?.refresh({ skipIndexation: true });
  }, [selectedId, filter]);

  useEffect(() => {
    let disposed = false;
    let cleanup = () => {};

    (async () => {
      const [{ default: SigmaCls }, rendering, d3] = await Promise.all([
        import("sigma"),
        import("sigma/rendering"),
        import("d3-force"),
      ]);
      const container = containerRef.current;
      if (disposed || !container) return;

      viewRef.current.hovered = null;
      let t = readTokens();   // 화면 밝기를 바꾸면 다시 읽는다(아래 themeObserver)
      const graph = new Graph({ multi: false, type: "directed" });
      const prs = data.nodes.map((n) => n.pagerank);
      const [lo, hi] = [Math.min(...prs), Math.max(...prs)];
      const simNodes: SimNode[] = [];
      for (const n of data.nodes) {
        // PageRank → 반지름 4.5~11(그래프 단위 = 줌 1배 픽셀). 범위를 좁혀 크기가 제각각으로 튀지 않게
        const norm = hi > lo ? (n.pagerank - lo) / (hi - lo) : 0.5;
        const r = 4.5 + 6.5 * Math.sqrt(norm);
        const a = hash01(n.id) * 2 * Math.PI;
        const d = 20 + 60 * hash01(n.id + "r");
        const sn: SimNode = { id: n.id, r, x: d * Math.cos(a), y: d * Math.sin(a) };
        simNodes.push(sn);
        graph.addNode(n.id, {
          label: n.label,
          x: sn.x,
          y: sn.y,
          size: r,
          color: t[n.state],
          state: n.state,
          community: n.community,
          category: n.category,
          sources: n.source_ids,
          pagerank: n.pagerank,
        });
      }
      const simLinks: SimLink[] = [];
      for (const e of data.edges) {
        if (!graph.hasNode(e.source) || !graph.hasNode(e.target) || e.source === e.target) continue;
        simLinks.push({ source: e.source, target: e.target, predicate: e.predicate, cross: e.cross_cluster, relaxed: e.tier === "relaxed" });
        // 화살표는 선행 → 후행. "A REQUIRES B"면 B를 먼저 배우므로 B → A로 그린다.
        const [s, d] = e.predicate === "REQUIRES" ? [e.target, e.source] : [e.source, e.target];
        if (graph.hasEdge(s, d)) continue;
        // 간선은 한 색이다(2026-09-30 사용자 피드백) — 관계 종류는 색이 아니라 화살표 머리로만 구분한다:
        // 선행(REQUIRES)·원인(CAUSES, 원인 → 결과) = 한쪽 화살표, 대조(CONTRADICTS) = 양쪽 화살표, 나머지 = 선. 머리는 기본보다 조금 크게(아래 프로그램)
        const style =
          e.tier === "relaxed"
            ? { type: "line", size: 0.5, color: t.dim } // 넓게 보기 보조 간선 — 가늘고 연하게(관계 주장이 아니다)
            : e.predicate === "REQUIRES" || e.predicate === "CAUSES"
            ? { type: "arrow", size: 1.1, color: t.edge }
            : e.predicate === "CONTRADICTS"
              ? { type: "double", size: 1.1, color: t.edge }
              : { type: "line", size: 0.8, color: t.edge };
        graph.addDirectedEdge(s, d, { ...style, predicate: e.predicate, cross: e.cross_cluster });
      }

      // --- 필터·포커스 판정 (리듀서와 라벨 레이어가 같이 쓴다) ---
      const isFilteredOut = (node: string) => {
        const f = viewRef.current.filter;
        const a = graph.getNodeAttributes(node);
        if (!f.states.has(a.state as NodeState)) return true;
        if (f.category && a.category !== f.category) return true;
        if (f.sourceIds && !(a.sources as string[]).some((id) => f.sourceIds!.has(id))) return true;
        return false;
      };
      const matchesSearch = (node: string) => {
        const q = viewRef.current.filter.search.trim().toLowerCase();
        return !q || String(graph.getNodeAttribute(node, "label")).toLowerCase().includes(q);
      };
      const focusNode = () => viewRef.current.hovered;
      const isDimmed = (node: string) => {
        const f = focusNode();
        if (f && f !== node && !graph.areNeighbors(f, node)) return true;
        return !matchesSearch(node);
      };

      const sigma = new SigmaCls(graph, container, {
        itemSizesReference: "positions",
        zoomToSizeRatioFunction: (ratio) => ratio,
        autoRescale: false,
        renderLabels: false, // 라벨은 충돌 검사를 직접 하려고 오버레이에 그린다
        renderEdgeLabels: false,
        defaultDrawNodeHover: () => {}, // sigma 기본 호버 박스는 선택 표시와 겹쳐 잔상처럼 보였다 — 오버레이가 대신 그린다
        // 화살표 머리를 기본(길이 2.5·폭 2 × 선 굵기)보다 조금 키운다 — 색 없이도 선행·대조가 보이게
        edgeProgramClasses: {
          arrow: rendering.createEdgeArrowProgram({ lengthToThicknessRatio: 3.2, widenessToThicknessRatio: 2.6 }),
          double: rendering.createEdgeDoubleArrowProgram({ lengthToThicknessRatio: 3.2, widenessToThicknessRatio: 2.6 }),
        },
        zIndex: true,
        minCameraRatio: 0.15,
        maxCameraRatio: 8,
        stagePadding: 0,
        nodeReducer: (node, attr) => {
          const res = { ...attr } as Record<string, unknown>;
          if (isFilteredOut(node)) {
            res.hidden = true;
            return res;
          }
          if (isDimmed(node)) {
            res.color = t.dim;
            res.zIndex = 0;
          } else {
            res.zIndex = 1;
          }
          return res;
        },
        edgeReducer: (edge, attr) => {
          const res = { ...attr } as Record<string, unknown>;
          const [s, d] = graph.extremities(edge);
          if (isFilteredOut(s) || isFilteredOut(d)) {
            res.hidden = true;
            return res;
          }
          const f = focusNode();
          const selected = viewRef.current.selectedId;
          if (f) {
            // 호버한 노드에 닿은 선만 진하게, 나머지는 흐리게 — 색 종류는 늘리지 않는다
            res.color = s === f || d === f ? t.edgeFocus : t.dim;
          } else if (selected && (s === selected || d === selected)) {
            res.color = t.edgeFocus;
          } else if (viewRef.current.filter.search.trim() && (!matchesSearch(s) || !matchesSearch(d))) {
            res.color = t.dim;
          }
          return res;
        },
      });
      sigmaRef.current = sigma;

      // 좌표계 고정: 그래프 1단위 = 줌 1배에서 화면 1px, 원점 = 화면 중앙. 레이아웃이 움직여도 카메라가 따라 흔들리지 않는다.
      const fixBBox = () => {
        const { width, height } = sigma.getDimensions();
        sigma.setCustomBBox({ x: [-width / 2, width / 2], y: [-height / 2, height / 2] });
      };
      fixBBox();
      sigma.on("resize", fixBBox);
      // sigma는 창 크기 변화만 듣는다 — 노트북 양옆 칸을 여닫으면 캔버스만 바뀌므로 직접 알려준다
      const resizeObserver = new ResizeObserver(() => {
        sigma.resize();
        sigma.refresh();
      });
      resizeObserver.observe(container);

      // --- 물리 ---
      const byId = new Map(simNodes.map((n) => [n.id, n]));
      const sim: Simulation<SimNode, SimLink> = d3
        .forceSimulation(simNodes)
        .force("link", d3.forceLink<SimNode, SimLink>(simLinks).id((n) => n.id).distance(linkDistance).strength(linkStrength))
        .force("charge", d3.forceManyBody<SimNode>().strength(-220).distanceMax(450))
        .force("collide", d3.forceCollide<SimNode>((n) => n.r + 7).strength(0.9)) // 노드 겹침 방지
        .force("x", d3.forceX<SimNode>(0).strength(0.045)) // 중심 인력 — 고립 노드도 화면 안에 머문다
        .force("y", d3.forceY<SimNode>(0).strength(0.045))
        .force("prereq", prerequisiteForce(simLinks))
        .velocityDecay(0.38)
        .alphaDecay(0.022); // 약 300틱에 걸쳐 서서히 식는다 — 뚝 멈추지 않는다

      let autoFitPending = true;
      // 레이아웃이 자리 잡기 전에 요청된 포커스(?node= 딥링크)는 자동 맞춤 시점에 적용한다
      let pendingFocus: string | null = null;
      sim.on("tick", () => {
        graph.updateEachNodeAttributes((id, attr) => {
          const n = byId.get(id)!;
          attr.x = n.x!;
          attr.y = n.y!;
          return attr;
        });
        if (autoFitPending && sim.alpha() < 0.25) {
          autoFitPending = false;
          const target = pendingFocus;
          pendingFocus = null;
          if (target && graph.hasNode(target)) focus(target);
          else fit(600);
        }
      });

      // --- 카메라 ---
      // 카메라 좌표(framed graph)로 변환 — sigma 공개 API에 graph→framed 직통 변환이 없어 viewport를 거친다
      const toFramed = (p: { x: number; y: number }) => sigma.viewportToFramedGraph(sigma.graphToViewport(p));
      const fit = (duration = 420) => {
        const { height } = sigma.getDimensions();
        const width = sigma.getDimensions().width - rightInsetRef.current;
        const visible = graph.filterNodes((n) => !isFilteredOut(n));
        if (!visible.length) return;
        let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
        for (const n of visible) {
          const a = graph.getNodeAttributes(n);
          x0 = Math.min(x0, a.x - a.size);
          x1 = Math.max(x1, a.x + a.size);
          y0 = Math.min(y0, a.y - a.size);
          y1 = Math.max(y1, a.y + a.size);
        }
        const pad = 80; // 라벨·고립 레인 여백
        const ratio = Math.min(8, Math.max(0.15, Math.max((x1 - x0 + pad * 2) / width, (y1 - y0 + pad * 2) / height)));
        // 가려지는 오른쪽 폭의 절반만큼 중심을 오른쪽으로 옮겨, 보이는 영역의 가운데에 오게 한다
        // (그래프 1단위 = 줌 1배 화면 1px이므로 목표 배율 ratio에서 화면 d px = 그래프 d·ratio 단위)
        const c = toFramed({ x: (x0 + x1) / 2 + (rightInsetRef.current / 2) * ratio, y: (y0 + y1) / 2 });
        sigma.getCamera().animate({ x: c.x, y: c.y, ratio, angle: 0 }, { duration });
      };
      const focus = (id: string) => {
        if (!graph.hasNode(id)) return;
        const a = graph.getNodeAttributes(id);
        const ratio = Math.min(sigma.getCamera().ratio, 0.8);
        // 겹쳐 열린 개념 패널(rightInset)에 가리지 않게 보이는 영역 가운데로
        const c = toFramed({ x: a.x + (rightInsetRef.current / 2) * ratio, y: a.y });
        sigma.getCamera().animate({ x: c.x, y: c.y, ratio }, { duration: 420 });
      };

      // --- 드래그: 잡으면 재가열·고정, 놓으면 해제해 스프링백, 물리는 다시 서서히 식는다 ---
      let dragged: string | null = null;
      let dragMoved = false;
      let downAt = { x: 0, y: 0 };
      sigma.on("downNode", ({ node, event }) => {
        dragged = node;
        setHoverId(null);   // 끄는 동안은 카드를 치운다
        dragMoved = false;
        downAt = { x: event.x, y: event.y };
      });
      sigma.on("moveBody", ({ event }) => {
        if (!dragged) return;
        // 노드를 누른 동안에는 항상 sigma 기본 동작을 막는다. 막지 않으면 sigma가 카메라를 팬하고
        // draggedEvents를 세어, 미세한 떨림 3번만으로 click 이벤트 자체를 삼킨다(draggedEventsTolerance=3).
        event.preventSigmaDefault();
        event.original.preventDefault();
        event.original.stopPropagation();
        // 4px 미만의 흔들림은 클릭으로 본다
        if (!dragMoved && Math.hypot(event.x - downAt.x, event.y - downAt.y) < 4) return;
        const n = byId.get(dragged)!;
        if (!dragMoved) {
          dragMoved = true;
          sim.alphaTarget(0.25).restart();
        }
        const pos = sigma.viewportToGraph(event);
        n.fx = pos.x;
        n.fy = pos.y;
      });
      const release = (shift: boolean) => {
        if (!dragged) return;
        const n = byId.get(dragged)!;
        if (dragMoved) {
          lastDragEnd = Date.now();
          sim.alphaTarget(0);
          // Shift+드래그는 그 자리에 고정
          if (!shift) {
            n.fx = null;
            n.fy = null;
          }
        }
        dragged = null;
      };
      const shiftOf = (e: { original: Event }) => Boolean((e.original as MouseEvent).shiftKey);
      sigma.on("upNode", ({ event }) => release(shiftOf(event)));
      sigma.on("upStage", ({ event }) => release(shiftOf(event)));

      sigma.on("clickNode", ({ node }) => {
        if (!dragMoved) onSelectRef.current(node);
      });
      let lastDragEnd = 0;
      sigma.on("clickStage", () => {
        // 드래그를 빈 곳 위에서 놓으면(노드가 커서보다 늦게 따라와서) clickStage가 온다 — 선택 해제로 오인하지 않는다
        if (Date.now() - lastDragEnd < 250) return;
        onSelectRef.current(null);
      });
      sigma.on("doubleClickNode", ({ node, event }) => {
        event.preventSigmaDefault();
        const a = graph.getNodeAttributes(node);
        const c = toFramed({ x: a.x, y: a.y });
        sigma.getCamera().animate({ x: c.x, y: c.y, ratio: 0.45 }, { duration: 420 });
      });
      sigma.on("enterNode", ({ node }) => {
        viewRef.current.hovered = node;
        container.style.cursor = "pointer";
        if (!dragged) setHoverId(node);
        sigma.refresh({ skipIndexation: true, schedule: true });
      });
      sigma.on("leaveNode", () => {
        viewRef.current.hovered = null;
        container.style.cursor = "";
        setHoverId(null);
        sigma.refresh({ skipIndexation: true, schedule: true });
      });

      // 호버 카드 자리 — 노드 오른쪽 위, 화면 끝에 닿으면 왼쪽·아래로 뒤집는다
      const placeHover = () => {
        const box = hoverBoxRef.current;
        const id = viewRef.current.hovered;
        if (!box || !id || !graph.hasNode(id)) return;
        const a = graph.getNodeAttributes(id);
        const p = sigma.graphToViewport({ x: a.x, y: a.y });
        const unit = sigma.graphToViewport({ x: 1, y: 0 }).x - sigma.graphToViewport({ x: 0, y: 0 }).x;
        const r = a.size * unit;
        const { width, height } = sigma.getDimensions();
        const w = box.offsetWidth;
        const h = box.offsetHeight;
        let x = p.x + r + 12;
        if (x + w > width - 8 - rightInsetRef.current) x = p.x - r - 12 - w;
        const y = Math.max(8, Math.min(height - h - 8, p.y - 16));
        // transform이 아니라 left/top — 등장 애니메이션(syn-fade-in)이 transform을 덮어쓴다
        box.style.left = `${Math.round(Math.max(8, x))}px`;
        box.style.top = `${Math.round(y)}px`;
      };
      placeHoverRef.current = placeHover;

      // --- 오버레이: 워터마크(아래) · 선택 링 · 라벨(위) ---
      const underlay = underlayRef.current!;
      const overlay = overlayRef.current!;
      const clusterName = new Map(data.clusters.map((c) => [c.community, c.label]));
      const labelFont = getComputedStyle(document.documentElement).getPropertyValue("--syn-font").trim() || "sans-serif";

      const prepare = (canvas: HTMLCanvasElement) => {
        const { width, height } = sigma.getDimensions();
        const dpr = window.devicePixelRatio || 1;
        if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
          canvas.width = Math.round(width * dpr);
          canvas.height = Math.round(height * dpr);
          canvas.style.width = `${width}px`;
          canvas.style.height = `${height}px`;
        }
        const ctx = canvas.getContext("2d")!;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);
        return { ctx, width, height };
      };

      const drawOverlays = () => {
        const { width, height } = sigma.getDimensions();
        const origin = sigma.graphToViewport({ x: 0, y: 0 });
        const unit = sigma.graphToViewport({ x: 1, y: 0 }).x - origin.x; // 화면 px / 그래프 단위
        const visible = graph.filterNodes((n) => !isFilteredOut(n));
        const screen = new Map<string, { x: number; y: number; r: number }>();
        for (const n of visible) {
          const a = graph.getNodeAttributes(n);
          const p = sigma.graphToViewport({ x: a.x, y: a.y });
          screen.set(n, { x: p.x, y: p.y, r: a.size * unit });
        }

        // 워터마크 — 노드군 이름을 멤버 중심에 연하게. 줌아웃(개관)일 때만, 줌인하면 서서히 사라진다
        // 2026-10-07 사용자 피드백: 방해만 된다 — 임시로 끈다(SHOW_WATERMARK). 계층 지도 정리 뒤 다시 판단
        {
          const { ctx } = prepare(underlay);
          const alpha = SHOW_WATERMARK ? Math.max(0, Math.min(1, (1.3 - unit) / 0.6)) : 0;
          if (alpha > 0.02) {
            const groups = new Map<number, { x: number; y: number; n: number }>();
            for (const n of visible) {
              const c = graph.getNodeAttribute(n, "community") as number;
              const s = screen.get(n)!;
              const g = groups.get(c) ?? { x: 0, y: 0, n: 0 };
              groups.set(c, { x: g.x + s.x, y: g.y + s.y, n: g.n + 1 });
            }
            const placed: Box[] = [];
            ctx.globalAlpha = alpha;
            ctx.fillStyle = t.watermark;
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            const size = Math.max(16, Math.min(44, 30 / Math.sqrt(Math.max(unit, 0.2))));
            ctx.font = `800 ${size}px ${labelFont}`;
            for (const [c, g] of [...groups.entries()].sort((a, b) => b[1].n - a[1].n)) {
              if (g.n < 3) continue;
              const label = clusterName.get(c);
              if (!label) continue;
              const x = g.x / g.n;
              const y = g.y / g.n;
              const w = ctx.measureText(label).width;
              const box = { x0: x - w / 2, y0: y - size / 2, x1: x + w / 2, y1: y + size / 2 };
              if (placed.some((b) => overlaps(b, box))) continue; // 겹치면 숨긴다
              placed.push(box);
              ctx.fillText(label, x, y);
            }
            ctx.globalAlpha = 1;
          }
        }

        const { ctx } = prepare(overlay);
        const view = viewRef.current;

        // 미학습 노드: 채움 없이 점선 외곽선 / 선택: 파란 링
        for (const n of visible) {
          const s = screen.get(n)!;
          if (graph.getNodeAttribute(n, "state") === "unlearned") {
            ctx.setLineDash([2, 2]);
            ctx.strokeStyle = isDimmed(n) ? t.dim : t.textMuted;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
            ctx.stroke();
            ctx.setLineDash([]);
          }
        }
        if (view.selectedId && screen.has(view.selectedId)) {
          const s = screen.get(view.selectedId)!;
          ctx.strokeStyle = t.focus;
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.arc(s.x, s.y, s.r + 4, 0, Math.PI * 2);
          ctx.stroke();
        }

        // 라벨: 우선순위(선택 > 호버 > 호버 이웃·검색 일치 > PageRank) 순으로 놓아보고,
        // 다른 라벨이나 노드와 겹치면 생략한다. 줌아웃하면 글자가 작아지다 사라진다.
        const baseSize = 12 * unit;
        const fade = Math.max(0, Math.min(1, (baseSize - 7) / 3)); // 7px 미만이면 일반 라벨은 숨김
        const focused = view.hovered;
        const priority = (n: string) => {
          if (n === view.selectedId) return 4;
          if (n === focused) return 3;
          if (focused && graph.areNeighbors(focused, n)) return 2;
          if (view.filter.search.trim() && matchesSearch(n)) return 2;
          return isDimmed(n) ? -1 : 0;
        };
        const order = visible
          .map((n) => ({ n, p: priority(n), pr: graph.getNodeAttribute(n, "pagerank") as number }))
          .filter((o) => o.p >= 0)
          .sort((a, b) => b.p - a.p || b.pr - a.pr);
        const placed: Box[] = [];
        const circles = [...screen.values()].filter(
          (c) => c.x + c.r > -20 && c.y + c.r > -20 && c.x - c.r < width + 20 && c.y - c.r < height + 20,
        );
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        for (const { n, p } of order) {
          const emphasized = p >= 2;
          const opacity = emphasized ? 1 : fade;
          if (opacity <= 0.02) continue;
          const s = screen.get(n)!;
          if (s.x < -50 || s.y < -50 || s.x > width + 50 || s.y > height + 50) continue;
          const size = emphasized ? Math.max(12, Math.min(15, baseSize)) : Math.min(15, baseSize);
          ctx.font = `${p >= 3 ? 700 : 500} ${size}px ${labelFont}`;
          const label = String(graph.getNodeAttribute(n, "label"));
          const w = ctx.measureText(label).width;
          const box = { x0: s.x - w / 2 - 2, y0: s.y + s.r + 3, x1: s.x + w / 2 + 2, y1: s.y + s.r + 3 + size + 2 };
          const hitsLabel = placed.some((b) => overlaps(b, box));
          const hitsNode = circles.some(
            (c) => c !== s && box.x0 < c.x + c.r && box.x1 > c.x - c.r && box.y0 < c.y + c.r && box.y1 > c.y - c.r,
          );
          if ((hitsLabel || hitsNode) && p < 3) continue; // 선택·호버 라벨만 겹쳐도 그린다
          placed.push(box);
          ctx.globalAlpha = opacity;
          ctx.lineWidth = 3;
          ctx.strokeStyle = t.bg; // 배경색 헤일로 — 간선 위에서도 읽힌다
          ctx.strokeText(label, s.x, box.y0 + 1);
          ctx.fillStyle = p >= 2 ? t.text : t.textMuted;
          ctx.fillText(label, s.x, box.y0 + 1);
        }
        ctx.globalAlpha = 1;
        placeHover();
      };
      sigma.on("afterRender", drawOverlays);

      onReadyRef.current({
        zoomIn: () => sigma.getCamera().animatedZoom({ duration: 220 }),
        zoomOut: () => sigma.getCamera().animatedUnzoom({ duration: 220 }),
        fit: () => fit(),
        relayout: () => {
          // "재배치"는 물리 재시작이지 노드군 재계산이 아니다. 가운데로 모았다가 다시 펼쳐지는 애니메이션.
          for (const n of simNodes) {
            n.fx = null;
            n.fy = null;
            const a = hash01(n.id + Math.random()) * 2 * Math.PI;
            n.x = 30 * Math.cos(a);
            n.y = 30 * Math.sin(a);
          }
          autoFitPending = true;
          sim.alpha(1).restart();
        },
        focus: (id: string) => {
          if (autoFitPending) pendingFocus = id;
          else focus(id);
        },
      });

      // 밝게/어둡게 전환 — 노드·간선 색은 그래프 속성에 박혀 있으니 토큰을 다시 읽어 칠하고 다시 그린다.
      // sigma는 color-mix·oklch를 못 읽으므로 상태색 토큰은 hex로 둔다(styles/brand.css)
      const themeObserver = new MutationObserver(() => {
        t = readTokens();
        graph.forEachNode((n, a) => graph.setNodeAttribute(n, "color", t[a.state as NodeState]));
        graph.forEachEdge((e, a) => graph.setEdgeAttribute(e, "color", a.size === 0.5 ? t.dim : t.edge));
        sigma.refresh();
      });
      themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

      cleanup = () => {
        themeObserver.disconnect();
        resizeObserver.disconnect();
        sim.stop();
        sigma.kill();
        sigmaRef.current = null;
        placeHoverRef.current = () => {};
      };
    })();

    return () => {
      disposed = true;
      cleanup();
    };
  }, [data]);

  return (
    <div className="graph-canvas-wrap">
      <canvas ref={underlayRef} className="graph-layer" aria-hidden />
      <div ref={containerRef} className="graph-canvas" />
      <canvas ref={overlayRef} className="graph-layer graph-layer-top" aria-hidden />
      {renderHover && hoverId && (
        <div ref={hoverBoxRef} className="graph-hover" role="tooltip">
          {renderHover(hoverId)}
        </div>
      )}
    </div>
  );
}

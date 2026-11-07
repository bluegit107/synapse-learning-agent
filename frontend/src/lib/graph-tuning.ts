// 그래프 임계값(2026-10-07 디버깅용) — 노드·간선을 화면에서만 걸러 본다. 서버 데이터는 그대로.
// 개발자가 고른 값은 "설정 복사"로 받아 기본값·서버 쪽 규칙으로 옮긴다(ADR 예정).
// 순수 함수라 node --test로 검증한다(tests/graph-tuning.test.ts).
import type { GraphEdge, GraphNode, GraphResponse, Predicate } from "./types";

export const PREDICATES: Predicate[] = ["REQUIRES", "PART_OF", "IS_A", "SEQUENCE", "USED_FOR", "CONTRADICTS", "CAUSES", "LOCATED_IN", "RELATED_TO"];

export interface GraphTuning {
  predicates: Record<Predicate, boolean>;
  minConfidence: number; // LLM 확신도 하한
  minSupport: number; // 같은 원자문서에 함께 나온 횟수 하한
  topK: number; // 노드마다 점수 상위 k개 간선만(0 = 제한 없음)
  mutual: boolean; // 참이면 양 끝 모두의 상위 k에 들 때만
  hideCrossCluster: boolean;
  minMentions: number; // 노드: 언급한 원자문서 수 하한
  minDocs: number; // 노드: 나온 문서 수 하한
  hideCodeLike: boolean; // 노드: 코드 식별자처럼 생긴 이름 숨김
  reasons: { frequency: boolean; heading: boolean; user: boolean };
  maxNodes: number; // PageRank 상위 n개(0 = 제한 없음)
  hideIsolated: boolean; // 거른 뒤 간선이 하나도 없는 노드 숨김
}

export const DEFAULT_TUNING: GraphTuning = {
  predicates: { REQUIRES: true, PART_OF: true, IS_A: true, SEQUENCE: true, USED_FOR: true, CONTRADICTS: true, CAUSES: true, LOCATED_IN: true, RELATED_TO: true },
  minConfidence: 0,
  minSupport: 0,
  topK: 0,
  mutual: false,
  hideCrossCluster: false,
  minMentions: 0,
  minDocs: 0,
  hideCodeLike: false,
  reasons: { frequency: true, heading: true, user: true },
  maxNodes: 0,
  hideIsolated: false,
};

// 간선 점수 = 확신도 × (1 + log2(1 + 함께 나온 횟수)) — 원문 근거가 많은 연결을 앞에
export function edgeScore(e: GraphEdge): number {
  return (e.confidence ?? 1) * (1 + Math.log2(1 + (e.support ?? 0)));
}

export interface TuningStats {
  nodes: number;
  edges: number;
  totalNodes: number;
  totalEdges: number;
  avgDegree: number;
  maxDegree: number;
  hubs: { label: string; degree: number }[];
}

export function applyTuning(data: GraphResponse, t: GraphTuning): { data: GraphResponse; stats: TuningStats } {
  // 1) 노드
  let nodes: GraphNode[] = data.nodes.filter((n) => {
    if ((n.mention_count ?? 0) < t.minMentions) return false;
    if ((n.doc_count ?? 0) < t.minDocs) return false;
    if (t.hideCodeLike && n.code_like) return false;
    const r = n.promoted_reason;
    if (r && !t.reasons[r]) return false;
    return true;
  });
  if (t.maxNodes > 0 && nodes.length > t.maxNodes) {
    nodes = [...nodes].sort((a, b) => b.pagerank - a.pagerank).slice(0, t.maxNodes);
  }
  const keep = new Set(nodes.map((n) => n.id));

  // 2) 간선 — 종류·확신도·근거 횟수·노드군 경계
  let edges = data.edges.filter(
    (e) =>
      keep.has(e.source) &&
      keep.has(e.target) &&
      t.predicates[e.predicate] !== false && // 저장된 예전 설정에 없는 새 종류(CAUSES 등)는 켜진 것으로 본다
      (e.confidence ?? 1) >= t.minConfidence &&
      (e.support ?? 0) >= t.minSupport &&
      !(t.hideCrossCluster && e.cross_cluster),
  );

  // 3) 노드마다 상위 k개
  if (t.topK > 0) {
    const ranked = new Map<string, GraphEdge[]>();
    for (const e of edges) {
      for (const end of [e.source, e.target]) {
        const list = ranked.get(end) ?? [];
        list.push(e);
        ranked.set(end, list);
      }
    }
    const top = new Map<string, Set<GraphEdge>>();
    for (const [id, list] of ranked) top.set(id, new Set([...list].sort((a, b) => edgeScore(b) - edgeScore(a)).slice(0, t.topK)));
    edges = edges.filter((e) => {
      const a = top.get(e.source)?.has(e) ?? false;
      const b = top.get(e.target)?.has(e) ?? false;
      return t.mutual ? a && b : a || b;
    });
  }

  // 4) 차수 다시 세기 + 고립 숨김
  const degree = new Map<string, number>();
  for (const e of edges) {
    degree.set(e.source, (degree.get(e.source) ?? 0) + 1);
    degree.set(e.target, (degree.get(e.target) ?? 0) + 1);
  }
  if (t.hideIsolated) nodes = nodes.filter((n) => (degree.get(n.id) ?? 0) > 0);
  const shown = nodes.map((n) => ({ ...n, degree: degree.get(n.id) ?? 0 }));

  const degs = shown.map((n) => n.degree);
  const hubs = [...shown].sort((a, b) => b.degree - a.degree).slice(0, 5).map((n) => ({ label: n.label, degree: n.degree }));
  return {
    data: { ...data, nodes: shown, edges },
    stats: {
      nodes: shown.length,
      edges: edges.length,
      totalNodes: data.nodes.length,
      totalEdges: data.edges.length,
      avgDegree: shown.length ? (2 * edges.length) / shown.length : 0,
      maxDegree: degs.length ? Math.max(...degs) : 0,
      hubs,
    },
  };
}

export function isDefaultTuning(t: GraphTuning): boolean {
  return JSON.stringify(t) === JSON.stringify(DEFAULT_TUNING);
}

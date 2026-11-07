// 그래프 임계값 — 노드·간선 거르기와 노드별 상위 k(node --test)
import assert from "node:assert/strict";
import { test } from "node:test";
import { applyTuning, DEFAULT_TUNING, type GraphTuning } from "../src/lib/graph-tuning.ts";
import type { GraphEdge, GraphNode, GraphResponse } from "../src/lib/types.ts";

const node = (id: string, extra: Partial<GraphNode> = {}): GraphNode => ({
  id, label: id, kind: "entity", pagerank: 0.1, community: 1, fragility: null, degree: 0, state: "unlearned",
  card_count: 0, prereq_depth: null, category: null, source_ids: [], mention_count: 3, doc_count: 1,
  promoted_reason: "frequency", code_like: false, ...extra,
});
const edge = (s: string, t: string, extra: Partial<GraphEdge> = {}): GraphEdge => ({
  source: s, target: t, predicate: "RELATED_TO", cross_cluster: false, confidence: 0.8, support: 1, ...extra,
});
const graph = (nodes: GraphNode[], edges: GraphEdge[]): GraphResponse =>
  ({ nodes, edges, categories: [], sources: [], clusters: [], total_nodes: nodes.length, sampled: false, budget: 0, computed_at: null });
const tune = (p: Partial<GraphTuning>): GraphTuning => ({ ...DEFAULT_TUNING, ...p });

test("기본값은 아무것도 거르지 않고 차수를 다시 센다", () => {
  const g = graph([node("a"), node("b"), node("c")], [edge("a", "b"), edge("b", "c")]);
  const r = applyTuning(g, DEFAULT_TUNING);
  assert.equal(r.stats.edges, 2);
  assert.equal(r.data.nodes.find((n) => n.id === "b")!.degree, 2);
});

test("관계 종류·확신도·근거 횟수로 간선을 거른다", () => {
  const g = graph([node("a"), node("b"), node("c")], [
    edge("a", "b", { predicate: "REQUIRES", confidence: 0.9, support: 4 }),
    edge("b", "c", { confidence: 0.6, support: 0 }),
  ]);
  assert.equal(applyTuning(g, tune({ predicates: { ...DEFAULT_TUNING.predicates, RELATED_TO: false } })).stats.edges, 1);
  assert.equal(applyTuning(g, tune({ minConfidence: 0.7 })).stats.edges, 1);
  assert.equal(applyTuning(g, tune({ minSupport: 2 })).stats.edges, 1);
});

test("노드마다 상위 k개 — 허브의 간선이 줄고, mutual이면 더 준다", () => {
  const nodes = ["h", "a", "b", "c", "d"].map((id) => node(id));
  const edges = ["a", "b", "c", "d"].map((x, i) => edge("h", x, { support: i }));
  const g = graph(nodes, edges);
  assert.equal(applyTuning(g, tune({ topK: 2 })).stats.edges, 4); // 잎은 간선이 하나뿐이라 전부 살아남는다(합집합)
  assert.equal(applyTuning(g, tune({ topK: 2, mutual: true })).stats.edges, 2); // 허브의 상위 2개만
});

test("노드 거르기 — 코드 모양·언급 수·승격 이유, 거른 뒤 고립 숨김", () => {
  const g = graph(
    [node("sem"), node("rio_readn", { code_like: true }), node("item", { mention_count: 1 }), node("Intro", { promoted_reason: "heading" })],
    [edge("sem", "rio_readn"), edge("sem", "item")],
  );
  const r = applyTuning(g, tune({ hideCodeLike: true, minMentions: 2, reasons: { frequency: true, heading: false, user: true }, hideIsolated: true }));
  assert.deepEqual(r.data.nodes.map((n) => n.id), []);
  const r2 = applyTuning(g, tune({ hideCodeLike: true }));
  assert.deepEqual(r2.data.nodes.map((n) => n.id).sort(), ["Intro", "item", "sem"]);
});

"use client";

// 문서별 학습 지도 — 업로드한 자료를 "무엇부터 배울까" 순서의 마인드맵으로 떠먹여 준다.
//   문서 → 묶음(노드군) → 개념(선수 순서, PART_OF는 그 아래로). 번호 = 배우는 순서.
//   개념을 누르면 오른쪽 스튜디오에 핵심 설명, "p.12"를 누르면 원문 그 쪽으로.
// 저자 목차 보기도 같이 둔다 — 쪽 번호를 누르면 원문으로.
// 검수 보기: 골격 개념을 사람이 고친다(HITL) — 고치면 학습 순서 지도도 바로 다시 받는다.
// 배우는 길 보기(기본): 단원마다 번호 순서대로 개념·먼저 알 것·한 줄 설명·상태, 단원 퀴즈. 같은 지도 데이터를 목록으로 읽는다.
// 계층은 d3-hierarchy(ISC), 배치는 위로 붙인 마인드맵(부모 = 첫 자식 줄). 선은 SVG·마디는 HTML 버튼(초점·키보드·말줄임이 쉽다).
import { hierarchy, type HierarchyPointNode } from "d3-hierarchy";
import { useEffect, useMemo, useRef, useState } from "react";
import { GraphHoverCard } from "@/components/graph/hover-card";
import { boldMarks, STATE_LABEL } from "@/components/graph/node-inspector";
import { ConceptReview } from "@/components/reader/concept-review";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { Select } from "@/components/select";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { useNotebookNav } from "@/lib/notebook-nav";
import { openScopedQuiz } from "@/lib/review-session";
import { PROFILE_HINT, PROFILE_LABEL, PROFILES } from "@/lib/profiles";
import type { DocProfile, DocumentMapOut, DocumentStructureOut, MapConceptOut, MapExpressionUnitOut, NodeState, SectionNodeOut } from "@/lib/types";

const ROW = 34;
const COL = 232;
const NODE_W = 200;   // 자식이 있는 개념의 폭(오른쪽에 다음 열이 온다)
const GROUP_X = 180;  // 묶음 열의 x — 뿌리(문서) 노드는 150 폭이라 그 뒤로 바짝
const GROUP_W = 250;  // 묶음(주제) 폭 — 200이면 "Process Abstraction …"으로 잘렸다. 펼친 주제는 두 줄까지(디자인 검토 2026-10-14)
const LEAF_W = 420;   // 잎 개념은 오른쪽에 아무것도 없으니 이름을 다 보인다
const COLLAPSE_OVER = 40; // 개념이 이보다 많으면 처음엔 앞 묶음 몇 개만 펼친다

// 자료 유형 라우터가 고른 워크플로 — 유형을 바꾸면 다음 처리부터 이 워크플로가 바뀐다
const WORKFLOW_LABEL = { concepts: tk("개념 지도"), expressions: tk("표현 목록") } as const;
const KIND_LABEL: Record<string, string> = { expression: tk("표현"), pattern: tk("문형"), vocab: tk("어휘") };

type Datum =
  | { kind: "root"; id: string; label: string; children: Datum[] }
  | { kind: "group"; id: string; label: string; prior: boolean; count: number; open: boolean; children: Datum[] }
  | { kind: "concept"; id: string; c: MapConceptOut; step: number; children: Datum[] };

interface Props {
  sourceId: string;
  selectedId: string | null;
  onPickConcept: (id: string) => void;
  onOpenSource: (page: number, anchor?: string | null) => void;
  // 노트북 '학습 지도'(2026-11-01) — 보기 전환 없이 학습 순서 지도 하나(직각 선) + 찾기·상태 거르기·호버 카드.
  // 배우는 길은 학습 현황으로, 저자 목차·검수는 자료 탭으로 옮겼다. 관계망(힘 배치 그래프)과의 전환은 노트북 탭 줄에서.
  single?: boolean;
}

const FILTER_STATES: NodeState[] = ["weak", "due", "learning", "mastered", "unlearned"];

export function LearningMap({ sourceId, selectedId, onPickConcept, onOpenSource, single = false }: Props) {
  const t = useT();
  const [map, setMap] = useState<DocumentMapOut | null>(null);
  const [error, setError] = useState<string | null>(null);        // 지도 자체를 못 받음 — 화면 전체
  const [subError, setSubError] = useState<string | null>(null);  // 목차·유형 변경 실패 — 지도는 그대로 두고 한 줄만(코드 리뷰 2026-10-12)
  const [modeState, setMode] = useState<"path" | "order" | "toc" | "review">("path");
  const mode = single ? "order" : modeState;
  const [query, setQuery] = useState("");
  const [states, setStates] = useState<Set<NodeState>>(new Set());
  const [filterOpen, setFilterOpen] = useState(false);
  const [hover, setHover] = useState<{ c: MapConceptOut; left: number; top: number } | null>(null);
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const [toc, setToc] = useState<DocumentStructureOut | null>(null);
  const [closed, setClosed] = useState<Set<number> | null>(null);

  useEffect(() => {
    let cancelled = false;
    setMap(null);
    setError(null);
    setToc(null);
    setClosed(null);
    api.documentMap(sourceId).then(
      (m) => {
        if (cancelled) return;
        setMap(m);
        // 개념이 많으면 앞 세 묶음만 펼쳐 둔다 — 한 화면에 다 쏟지 않는다(인지 부하)
        const many = m.groups.reduce((n, g) => n + g.concepts.length, 0) > COLLAPSE_OVER;
        setClosed(new Set(many ? m.groups.slice(3).map((g) => g.key) : []));
      },
      () => !cancelled && setError(tRef.current(tk("학습 지도를 불러오지 못했습니다."))),
    );
    return () => {
      cancelled = true;
    };
  }, [sourceId]);   // t를 넣으면 언어를 바꿀 때마다 지도를 다시 받는다

  // 검수로 고친 뒤 지도만 조용히 다시 받는다(접힌 묶음·보기 방식은 그대로)
  const refreshMap = () => {
    api.documentMap(sourceId).then(setMap, () => undefined);
  };

  useEffect(() => {
    if (mode !== "toc" || toc) return;
    api.documentStructure(sourceId).then(setToc, () => setSubError(tRef.current(tk("목차를 불러오지 못했습니다."))));
  }, [mode, toc, sourceId]);

  const layout = useMemo(() => {
    if (!map || !closed) return null;
    let step = 0;
    const concept = (c: MapConceptOut): Datum => ({
      kind: "concept",
      id: c.id,
      c,
      step: ++step,
      children: c.children.map(concept),
    });
    const root: Datum = {
      kind: "root",
      id: "root",
      label: map.filename.replace(/\.[^.]+$/, ""),
      children: map.groups.map((g) => {
        const open = !closed.has(g.key);
        const kids = g.concepts.map(concept); // 접혀도 번호는 매긴다(순서가 바뀌지 않게)
        return {
          kind: "group" as const,
          id: `g${g.key}`,
          label: g.prior ? t("먼저 알아둘 개념") : g.label,
          prior: g.prior,
          count: kids.reduce(function count(n: number, d: Datum): number {
            return d.children.reduce(count, n + 1);
          }, 0),
          open,
          children: open ? kids : [],
        };
      }),
    };
    // 위로 붙인 마인드맵: 부모는 첫 자식과 같은 줄, 잎마다 한 줄 — 뿌리(문서)가 왼쪽 위에 보이고 아래로 읽어 내려간다
    const h = hierarchy<Datum>(root) as HierarchyPointNode<Datum>;
    let row = 0;
    const place = (n: HierarchyPointNode<Datum>) => {
      n.x = row * ROW;
      n.y = n.depth === 0 ? 0 : n.depth === 1 ? GROUP_X : GROUP_X + GROUP_W + 36 + (n.depth - 2) * COL;
      if (n.children?.length) n.children.forEach(place);
      else row++;
    };
    place(h);
    const nodes = h.descendants();
    const maxY = Math.max(...nodes.map((n) => n.y));
    return { nodes, links: h.links(), dx: ROW, height: row * ROW + ROW * 2, width: maxY + LEAF_W + 40 };
  }, [map, closed, t]);

  const toggle = (key: number) =>
    setClosed((s) => {
      const n = new Set(s);
      if (n.has(key)) n.delete(key);
      else n.add(key);
      return n;
    });

  if (error) return <p className="error-text nb-pad">{error}</p>;
  if (!map || !layout) return <p className="hint nb-pad">{t("학습 지도를 만드는 중...")}</p>;

  const pos = (n: HierarchyPointNode<Datum>) => ({ left: n.y + 20, top: n.x + layout.dx });
  return (
    <div className={`lm${single ? " single" : ""}`}>
      {single ? (
        // 노트북 학습 지도 — 관계망과 같은 한 줄(찾기·거르기 왼쪽, 개수 오른쪽). 제목·요약·배경 지식은 노트북 머리글(app/learn-head)
        <div data-ui className="flex flex-none items-center gap-1.5 px-[18px] pt-3 pb-2">
          <label className="flex h-8 items-center gap-1.5 rounded-md border border-line bg-surface px-2 text-ink-muted focus-within:border-line-strong">
          <Icon name="search" size={14} />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("개념 찾기")} aria-label={t("개념 찾기")}
            className="w-32 bg-transparent text-meta text-ink outline-none" />
        </label>
        <span className="relative">
          <button type="button" onClick={() => setFilterOpen((o) => !o)} aria-expanded={filterOpen}
            className={cn("flex h-8 items-center gap-1.5 rounded-md px-2.5 text-meta hover:bg-sunken hover:text-ink", states.size ? "text-ink" : "text-ink-muted")}>
            <Icon name="filter" size={14} /> {t("거르기")}{states.size > 0 && <span className="tabular-nums">{states.size}</span>}
          </button>
          {filterOpen && (
            <div className="absolute top-9 left-0 z-30 w-48 rounded-md border border-line bg-surface p-1.5 shadow-[0_8px_24px_rgb(0_0_0/0.1)]">
              {FILTER_STATES.map((st) => (
                <label key={st} className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-meta hover:bg-sunken">
                  <input type="checkbox" checked={states.has(st)} onChange={() => setStates((s0) => {
                    const n = new Set(s0);
                    if (n.has(st)) n.delete(st);
                    else n.add(st);
                    return n;
                  })} />
                  <span className={`st-dot st-${st}`} /> {t(STATE_LABEL[st])}
                </label>
              ))}
            </div>
          )}
        </span>
          <span className="ml-auto text-micro text-ink-faint tabular-nums">
            {map.mode === "expressions"
              ? t("표현 {n}개", { n: (map.expressions ?? []).reduce((n, u) => n + u.items.length, 0) })
              : t("개념 {n}개", { n: map.concept_count })}
            {map.page_count ? ` · ${t("{n}쪽", { n: map.page_count })}` : ""}
          </span>
        </div>
      ) : (
      <div className="lm-head">
        <div className="lm-title">
          <h2>
            <Icon name="file" size={16} /> {map.filename.replace(/\.[^.]+$/, "")}
          </h2>
          <span className="hint">
            {map.mode === "expressions"
              ? t("표현 {n}개", { n: (map.expressions ?? []).reduce((n, u) => n + u.items.length, 0) })
              : t("개념 {n}개", { n: map.concept_count })}
            {map.page_count ? ` · ${t("{n}쪽", { n: map.page_count })}` : ""}
          </span>
          {map.profile && (
            <span className="lm-profile">
              <Select
                className="lm-profile-select"
                value={map.profile}
                ariaLabel={t("자료 유형")}
                onChange={(v) => {
                  const next = v as DocProfile;
                  const before = { profile: map.profile, profile_source: map.profile_source };
                  setSubError(null);
                  setMap((m) => (m ? { ...m, profile: next, profile_source: "user" } : m));
                  api.setDocumentProfile(sourceId, next).catch(() => {
                    setMap((m) => (m ? { ...m, ...before } : m));   // 실패하면 고른 유형을 되돌린다
                    setSubError(t("자료 유형을 바꾸지 못했습니다."));
                  });
                }}
                options={PROFILES.map((p) => ({ value: p, label: t(PROFILE_LABEL[p]) }))}
              />
              <InfoTip>
                <p>{t(PROFILE_HINT[map.profile])}</p>
                <p className="hint">
                  {map.profile_source === "user" ? t("직접 고른 유형입니다.") : t("수식·코드·시대어·외국어 표기 같은 신호로 자동 판별했습니다. 틀리면 바꿔 주세요.")}
                </p>
              </InfoTip>
            </span>
          )}
          {map.workflow && (
            <span className="lm-workflow">
              <span className="chip">
                {t("워크플로")}: {t(WORKFLOW_LABEL[map.workflow])}
              </span>
              <InfoTip>
                <p>{t("자료 유형을 보고 코드(라우터)가 처리 방식을 고릅니다. 개념 자료는 개념 지도·그래프, 외국어 회화 자료는 단원별 표현 목록(그래프 노드 없음)으로 만듭니다.")}</p>
                {map.mode && map.workflow !== map.mode && <p>{t("유형이 바뀌었습니다 — 다시 처리하면 새 방식으로 만들어집니다.")}</p>}
              </InfoTip>
            </span>
          )}
        </div>
        <div className="seg-switch" role="tablist" aria-label={t("지도 보기 방식")}>
          <button type="button" role="tab" aria-selected={mode === "path"} className={mode === "path" ? "on" : undefined} onClick={() => setMode("path")}>
            <Icon name="route" size={14} /> {t("커리큘럼")}
          </button>
          <button type="button" role="tab" aria-selected={mode === "order"} className={mode === "order" ? "on" : undefined} onClick={() => setMode("order")}>
            <Icon name="graph" size={14} /> {t("학습 순서")}
          </button>
          <button type="button" role="tab" aria-selected={mode === "toc"} className={mode === "toc" ? "on" : undefined} onClick={() => setMode("toc")}>
            <Icon name="list" size={14} /> {t("저자 목차")}
          </button>
          {map.mode !== "expressions" && (
            // 골격이 없는 자료(모의 처리·옛 처리)는 고칠 개념 목록이 없다 — 숨기지 않고 이유와 함께 잠가 둔다
            <button type="button" role="tab" aria-selected={mode === "review"} className={mode === "review" ? "on" : undefined}
              onClick={() => setMode("review")} disabled={!map.skeleton}
              title={map.skeleton ? t("뽑힌 개념을 직접 고칩니다") : t("학습 골격으로 처리한 자료만 검수할 수 있습니다 — 이 자료는 골격 없이 처리됐습니다")}>
              <Icon name="pencil" size={14} /> {t("검수")}
            </button>
          )}
        </div>
      </div>
      )}

      {!single && map.skeleton && map.summary && (
        <div className="lm-summary">
          <p>
            <span className="lm-top-label">
              <Icon name="sparkle" size={14} /> {t("이 자료가 가르치는 것")}
            </span>{" "}
            {map.summary}
          </p>
          {(map.background?.length ?? 0) > 0 && (
            <p className="lm-bg">
              <span className="lm-top-label">{t("배경 지식")}</span>
              <InfoTip>
                <p>{t("이 자료가 알고 있다고 가정하고 따로 가르치지 않는 내용입니다. 개념 노드로 만들지 않았습니다.")}</p>
              </InfoTip>
              {map.background!.map((b) => (
                <span key={b} className="chip">
                  {b}
                </span>
              ))}
            </p>
          )}
        </div>
      )}
      {!single && map.top_concepts.length > 0 && (
        <div className="lm-top">
          <span className="lm-top-label">
            <Icon name="sparkle" size={14} /> {t("핵심 개념")}
          </span>
          {map.top_concepts.map((c) => (
            <button key={c.id} type="button" className={`chip-btn${selectedId === c.id ? " on" : ""}`} onClick={() => onPickConcept(c.id)}>
              {c.name}
            </button>
          ))}
        </div>
      )}
      {subError && (
        <p className="error-text nb-pad" role="alert">
          {subError}
        </p>
      )}
      {map.warning === "scanned_suspect" && (
        <p className="lm-warn">
          <Icon name="alert" size={14} /> {t("그림이 많은 문서라 글자로 뽑힌 내용이 적습니다 — 원문 쪽을 같이 보세요.")}
        </p>
      )}

      <div className="lm-body" key={mode}>
        {mode === "toc" ? (
          <TocView toc={toc} onOpenSource={onOpenSource} />
        ) : mode === "path" && map.mode !== "expressions" ? (
          <PathView map={map} selectedId={selectedId} onPickConcept={onPickConcept} onOpenSource={onOpenSource} onNotice={setSubError} />
        ) : mode === "review" ? (
          <ConceptReview sourceId={sourceId} selectedId={selectedId} onPickConcept={onPickConcept} onOpenSource={onOpenSource} onChanged={refreshMap} />
        ) : map.mode === "expressions" ? (
          <ExpressionView units={map.expressions ?? []} onOpenSource={onOpenSource} />
        ) : map.groups.length === 0 ? (
          <p className="hint nb-pad">{map.status === "ready" ? t("이 자료에서 뽑힌 개념이 없습니다.") : t("처리가 끝나면 학습 지도가 여기에 그려집니다.")}</p>
        ) : (
          <div className="lm-canvas" style={{ width: layout.width, height: layout.height }}>
            <svg className="lm-links" width={layout.width} height={layout.height} aria-hidden>
              {layout.links.map((l) => {
                const s = pos(l.source);
                const d = pos(l.target);
                // 꺾은선(줄기 하나에서 가지): 자식이 많아도 선이 다발로 겹치지 않는다
                const sk = l.source.data.kind;
                const sx = s.left + (sk === "root" ? 150 : sk === "group" ? GROUP_W : NODE_W) - 6;
                const mx = d.left - 18;
                // 직각만(곡선 없음, 2026-11-01 사용자 피드백: 곡선이 섞이면 알아보기 힘들다)
                const path = d.top === s.top ? `M${sx},${s.top}H${d.left}` : `M${sx},${s.top}H${mx}V${d.top}H${d.left}`;
                return <path key={`${l.source.data.id}-${l.target.data.id}`} d={path} />;
              })}
            </svg>
            {layout.nodes.map((n) => {
              const p = pos(n);
              const d = n.data;
              const style = { left: p.left, top: p.top - ROW / 2 + 3 };
              if (d.kind === "root")
                return (
                  <div key={d.id} className="lm-node lm-root" style={style} title={d.label}>
                    <span className="lm-name">{d.label}</span>
                  </div>
                );
              if (d.kind === "group") {
                const key = Number(d.id.slice(1));
                return (
                  <button
                    key={d.id}
                    type="button"
                    className={`lm-node lm-group${d.prior ? " prior" : ""}${d.open ? " open" : ""}`}
                    style={{ ...style, width: GROUP_W, maxWidth: GROUP_W }}
                    onClick={() => toggle(key)}
                    aria-expanded={d.open}
                    title={d.prior ? t("이 자료가 기대는, 다른 자료에서 다룬 개념") : d.label}
                  >
                    <Icon name="chevron-right" size={14} className="lm-chev" />
                    <span className="lm-name">{d.label}</span>
                    <span className="lm-count">{d.count}</span>
                  </button>
                );
              }
              const c = d.c;
              const q = query.trim().toLowerCase();
              const matched = (!q || c.name.toLowerCase().includes(q)) && (states.size === 0 || (c.state ? states.has(c.state) : false));
              const filtering = !!q || states.size > 0;
              return (
                <div
                  key={d.id}
                  className={`lm-node lm-concept${selectedId === c.id ? " on" : ""}${c.importance === "support" ? " support" : ""}${filtering ? (matched ? " hit" : " dim") : ""}`}
                  style={{ ...style, maxWidth: n.children?.length ? NODE_W : LEAF_W }}
                  onMouseEnter={single ? () => setHover({ c, left: p.left, top: p.top + ROW / 2 + 4 }) : undefined}
                  onMouseLeave={single ? () => setHover(null) : undefined}
                >
                  <button type="button" className="lm-pick" onClick={() => onPickConcept(c.id)} title={single ? undefined : (c.explanation?.replace(/\*\*/g, "") ?? c.name)}>
                    <span className="lm-step">{d.step}</span>
                    {c.state && <span className={`st-dot st-${c.state}`} aria-label={t(STATE_LABEL[c.state])} />}
                    <span className="lm-name">{c.name}</span>
                  </button>
                  {c.page && (
                    <button type="button" className="lm-page" onClick={() => onOpenSource(c.page!, c.anchor_text)} title={t("원문 {n}쪽 보기", { n: c.page })}>
                      p.{c.page}
                    </button>
                  )}
                </div>
              );
            })}
            {single && hover && (
              <div className="graph-hover" style={{ left: hover.left, top: hover.top }}>
                <GraphHoverCard id={hover.c.id} name={hover.c.name} state={hover.c.state ?? "unlearned"} />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// 배우는 길 — 단원(묶음) → 번호 순 개념. 번호는 학습 순서 보기와 같다(같은 순회). 단원 진척은 개념 상태(그래프와 같은 계산)로 센다
// 커리큘럼(옛 '배우는 길', 2026-11-01 이름 바꿈) — 노트북 학습 현황 맨 위에 자료 하나를 크게. 지도 데이터를 단원·번호 목록으로 읽는다
export function CurriculumView({ sourceId, onPickConcept, onOpenSource }: {
  sourceId: string;
  onPickConcept: (id: string) => void;
  onOpenSource: (page: number, anchor?: string | null) => void;
}) {
  const t = useT();
  const [map, setMap] = useState<DocumentMapOut | null | "error">(null);
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    setMap(null);
    api.documentMap(sourceId).then(setMap, () => setMap("error"));
  }, [sourceId]);
  if (map === null) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;
  if (map === "error") return <p className="hint nb-pad">{t("학습 지도를 불러오지 못했습니다.")}</p>;
  return (
    <>
      {notice && <p className="error-text nb-pad" role="alert">{notice}</p>}
      <PathView map={map} selectedId={null} onPickConcept={onPickConcept} onOpenSource={onOpenSource} onNotice={setNotice} />
    </>
  );
}

function PathView({ map, selectedId, onPickConcept, onOpenSource, onNotice }: {
  map: DocumentMapOut;
  selectedId: string | null;
  onPickConcept: (id: string) => void;
  onOpenSource: (page: number, anchor?: string | null) => void;
  onNotice: (msg: string | null) => void;
}) {
  const t = useT();
  const nav = useNotebookNav();
  const [busy, setBusy] = useState(false);
  const units = useMemo(() => {
    let step = 0;
    const names = new Map<string, string>();
    const flat = (cs: MapConceptOut[]): { c: MapConceptOut; step: number }[] =>
      cs.flatMap((c) => {
        const me = { c, step: ++step };
        names.set(c.id, c.name);
        return [me, ...flat(c.children)];
      });
    const out = map.groups.map((g) => ({ g, items: flat(g.concepts) }));
    return { out, names };
  }, [map]);
  if (map.groups.length === 0) {
    return <p className="hint nb-pad">{map.status === "ready" ? t("이 자료에서 뽑힌 개념이 없습니다.") : t("처리가 끝나면 학습 지도가 여기에 그려집니다.")}</p>;
  }
  const doc = map.filename.replace(/\.[^.]+$/, "");
  const quiz = async (ids: string[], label: string) => {
    setBusy(true);
    onNotice(null);
    try {
      if (!(await openScopedQuiz({ source_id: map.source_id, entity_ids: ids, limit: 30 }, label, nav.startCards)))
        onNotice(t("이 범위에는 아직 카드가 없습니다."));
    } catch {
      onNotice(t("퀴즈를 열지 못했습니다."));
    } finally {
      setBusy(false);
    }
  };
  let unitNo = 0;
  return (
    <ol className="lp">
      {units.out.map(({ g, items }) => {
        const label = g.prior ? t("먼저 알아둘 개념") : g.label;
        const no = g.prior ? null : ++unitNo;
        const mastered = items.filter((i) => i.c.state === "mastered").length;
        return (
          <li key={g.key} className={`lp-unit${g.prior ? " prior" : ""}`}>
            <div className="lp-unit-head">
              <span className="lp-unit-no">{no ?? "·"}</span>
              <h3>{label}</h3>
              <span className="lp-unit-progress" title={t("익숙함 / 개념")}>
                <span className="lp-dots" aria-hidden>
                  {items.map((i) => <i key={i.c.id} className={`st-dot st-${i.c.state ?? "unlearned"}`} />)}
                </span>
                {mastered}/{items.length}
              </span>
              {!g.prior && items.length > 0 && (
                <button type="button" className="lp-quiz" disabled={busy} onClick={() => void quiz(items.map((i) => i.c.id), `${doc} · ${label}`)}>
                  <Icon name="play" size={11} /> {t("단원 퀴즈")}
                </button>
              )}
            </div>
            <ol className="lp-list">
              {items.map(({ c, step }) => {
                const before = c.requires.map((id) => units.names.get(id)).filter(Boolean) as string[];
                return (
                  <li key={c.id} className={`lp-item${selectedId === c.id ? " on" : ""}${c.importance === "support" ? " support" : ""}`}>
                    <span className="lp-step">{step}</span>
                    <div className="lp-body">
                      <div className="lp-line">
                        <button type="button" className="lp-name" onClick={() => onPickConcept(c.id)}>
                          {c.state && <span className={`st-dot st-${c.state}`} aria-label={t(STATE_LABEL[c.state])} />}
                          {c.name}
                        </button>
                        {before.length > 0 && <span className="lp-before">{t("먼저: {list}", { list: before.join(", ") })}</span>}
                        {c.page && (
                          <button type="button" className="lm-page" onClick={() => onOpenSource(c.page!, c.anchor_text)} title={t("원문 {n}쪽 보기", { n: c.page })}>
                            p.{c.page}
                          </button>
                        )}
                      </div>
                      {c.explanation && <p className="lp-expl">{boldMarks(c.explanation)}</p>}
                    </div>
                  </li>
                );
              })}
            </ol>
          </li>
        );
      })}
    </ol>
  );
}

function TocView({ toc, onOpenSource }: { toc: DocumentStructureOut | null; onOpenSource: (page: number) => void }) {
  const t = useT();
  if (!toc) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;
  if (toc.sections.length === 0) return <p className="hint nb-pad">{t("이 자료에는 저자가 붙인 목차가 없습니다.")}</p>;
  const row = (s: SectionNodeOut) => (
    <li key={s.id}>
      <button type="button" className="lm-toc-row" disabled={!s.page} onClick={() => s.page && onOpenSource(s.page)}>
        <span className="lm-toc-title">{s.title}</span>
        {s.concept_count > 0 && <span className="hint">{t("개념 {n}", { n: s.concept_count })}</span>}
        {s.page && <span className="lm-page">p.{s.page}</span>}
      </button>
      {s.children.length > 0 && <ul>{s.children.map(row)}</ul>}
    </li>
  );
  return <ul className="lm-toc">{toc.sections.map(row)}</ul>;
}

// 언어 습득형 학습 지도 — 단원 → 표현. 표현·예문은 원문과 글자 대조를 통과한 것만, 뜻은 모델이 쓴 것(표시한다).
function ExpressionView({ units, onOpenSource }: { units: MapExpressionUnitOut[]; onOpenSource: (page: number, anchor?: string | null) => void }) {
  const t = useT();
  if (!units.length) return <p className="hint nb-pad">{t("이 자료에서 뽑힌 표현이 없습니다.")}</p>;
  return (
    <div className="lm-expr">
      <p className="hint">{t("표현·예문은 원문에 그대로 있는 것만 남겼습니다. 뜻은 모델이 쓴 설명입니다.")}</p>
      {units.map((u, ui) => (
        <section key={ui} className="lm-expr-unit">
          <h3>
            <span className="lm-step">{ui + 1}</span> {u.title}
          </h3>
          <ul>
            {u.items.map((it, i) => (
              <li key={i} className={it.importance === "core" ? "core" : undefined}>
                <div className="lm-expr-text">
                  <span className="lm-expr-kind">{t(KIND_LABEL[it.kind] ?? it.kind)}</span>
                  <strong>{it.text}</strong>
                  {it.page && (
                    <button type="button" className="lm-page" onClick={() => onOpenSource(it.page!, it.anchor_text)} title={t("원문 {n}쪽 보기", { n: it.page })}>
                      p.{it.page}
                    </button>
                  )}
                </div>
                <div className="lm-expr-gloss">{it.gloss}</div>
                {it.example && <div className="lm-expr-example">{it.example}</div>}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

// 노트북 커리큘럼(11-28, 최종 개선 P0-1) — 노트북을 열면 처음 보는 화면. 자료 하나 = 장(주차 순), 장 안은 그 자료의 단원 → 개념(배우는 길 그대로).
// 정보 범람(장기 사용 — 치대 사용자 피드백)을 줄이는 세 가지: 앞 장에서 나온 개념은 다시 늘어놓지 않고 수만 · 보조 개념은 접어 둠 · 장은 접고 지금 할 장만 펼침.
// 그래프(관계망)는 '학습 지도' 탭에 그대로 남는다.
type Chapter = { week: number | null; map: DocumentMapOut };

function pruneConcepts(cs: MapConceptOut[], keep: (c: MapConceptOut) => boolean): MapConceptOut[] {
  return cs.filter(keep).map((c) => ({ ...c, children: pruneConcepts(c.children, keep) }));
}

function allConcepts(cs: MapConceptOut[]): MapConceptOut[] {
  return cs.flatMap((c) => [c, ...allConcepts(c.children)]);
}

export function NotebookCurriculum({ notebookId, refreshKey, onPickConcept, onOpenSource }: {
  notebookId: string;
  refreshKey?: unknown;
  onPickConcept: (sourceId: string, conceptId: string) => void;
  onOpenSource: (sourceId: string, page: number, anchor?: string | null) => void;
}) {
  const t = useT();
  const [chapters, setChapters] = useState<Chapter[] | null | "error">(null);
  const [open, setOpen] = useState<Set<string> | null>(null);
  const [support, setSupport] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    api.notebookCurriculum(notebookId).then((r) => setChapters(r.chapters), () => setChapters("error"));
  }, [notebookId, refreshKey]);

  const view = useMemo(() => {
    if (!chapters || chapters === "error") return null;
    const seen = new Set<string>();
    return chapters.map((ch) => {
      const id = ch.map.source_id;
      const mine = ch.map.groups.flatMap((g) => allConcepts(g.concepts));
      const fresh = mine.filter((c) => !seen.has(c.id));
      const repeats = mine.length - fresh.length;
      const freshIds = new Set(fresh.map((c) => c.id));
      const supportN = fresh.filter((c) => c.importance === "support").length;
      const showSupport = support.has(id);
      const keep = (c: MapConceptOut) => freshIds.has(c.id) && (showSupport || c.importance !== "support");
      const groups = ch.map.groups.map((g) => ({ ...g, concepts: pruneConcepts(g.concepts, keep) })).filter((g) => g.concepts.length);
      mine.forEach((c) => seen.add(c.id));
      const mastered = fresh.filter((c) => c.state === "mastered").length;
      return { ch, id, map: { ...ch.map, groups }, fresh: fresh.length, mastered, repeats, supportN, showSupport };
    });
  }, [chapters, support]);

  if (chapters === null) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;
  if (chapters === "error" || !view) return <p className="hint nb-pad">{t("학습 지도를 불러오지 못했습니다.")}</p>;
  if (!view.length) return <p className="hint nb-pad">{t("처리가 끝나면 학습 지도가 여기에 그려집니다.")}</p>;
  // 처음엔 아직 익숙하지 않은 개념이 남은 첫 장만 펼친다
  const opened = open ?? new Set([(view.find((v) => v.mastered < v.fresh) ?? view[0]).id]);
  const toggle = (id: string) => {
    const next = new Set(opened);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOpen(next);
  };
  const total = view.reduce((n, v) => n + v.fresh, 0);
  const done = view.reduce((n, v) => n + v.mastered, 0);
  return (
    <div className="nc">
      <div className="nc-head">
        <span className="nc-bar" aria-hidden><i style={{ width: `${total ? (done / total) * 100 : 0}%` }} /></span>
        <span className="nc-count" title={t("익숙함 / 개념")}>{done}/{total}</span>
        <InfoTip label={t("커리큘럼")}>
          <p>{t("자료를 주차 순서로 이어 붙인 학습 순서입니다. 앞 장에서 나온 개념은 다시 늘어놓지 않고, 보조 개념은 접어 둡니다. 관계망은 학습 지도 탭에 있습니다.")}</p>
        </InfoTip>
      </div>
      {notice && <p className="error-text nb-pad" role="alert">{notice}</p>}
      <ol className="nc-chapters">
        {view.map((v, i) => {
          const isOpen = opened.has(v.id);
          return (
            <li key={v.id} className={cn("nc-chapter", isOpen && "open")}>
              <button type="button" className="nc-chapter-head" aria-expanded={isOpen} onClick={() => toggle(v.id)}>
                <Icon name={isOpen ? "chevron-down" : "chevron-right"} size={14} />
                <span className="nc-chapter-no">{v.ch.week != null ? t("{n}주차", { n: v.ch.week }) : i + 1}</span>
                <span className="nc-chapter-title">{v.ch.map.filename.replace(/\.[^.]+$/, "")}</span>
                {v.repeats > 0 && <span className="nc-chip" title={t("앞 장에서 나온 개념")}>↩ {v.repeats}</span>}
                <span className="nc-bar small" aria-hidden><i style={{ width: `${v.fresh ? (v.mastered / v.fresh) * 100 : 0}%` }} /></span>
                <span className="nc-count">{v.mastered}/{v.fresh}</span>
              </button>
              {isOpen && (
                <div className="nc-body">
                  {v.ch.map.mode === "expressions" ? (
                    <ExpressionView units={v.ch.map.expressions ?? []} onOpenSource={(p, a) => onOpenSource(v.id, p, a)} />
                  ) : (
                    <PathView map={v.map} selectedId={null} onPickConcept={(cid) => onPickConcept(v.id, cid)}
                      onOpenSource={(p, a) => onOpenSource(v.id, p, a)} onNotice={setNotice} />
                  )}
                  {v.supportN > 0 && (
                    <button type="button" className="nc-support" onClick={() => setSupport((s) => {
                      const n = new Set(s);
                      if (n.has(v.id)) n.delete(v.id);
                      else n.add(v.id);
                      return n;
                    })}>
                      {v.showSupport ? t("보조 개념 접기") : t("보조 개념 {n}", { n: v.supportN })}
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

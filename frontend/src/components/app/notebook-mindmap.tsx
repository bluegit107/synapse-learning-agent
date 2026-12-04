"use client";

// 노트북 마인드맵(2026-11-30, 스튜디오 비교 품질) — NotebookLM 마인드맵처럼 노트북 전체를 한 나무로: 노트북 → 자료 → 주제 → 개념.
// 마디마다 접고 펴고(오른쪽 동그라미), 모두 펼치기·접기, SVG·PNG로 내려받는다. 데이터는 처리 때 만든 개념 지도(근거 있음)를 그대로 쓴다 —
// 새로 만들지 않으니 사용량이 들지 않는다. 개념 잎을 누르면 원문 그 쪽으로.
// 그림 전체가 SVG 하나라 내보내기는 그 SVG를 그대로 쓴다(색 토큰 var(--…)만 그 순간의 값으로 바꿔 넣는다).
import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { DocumentMapOut, MapConceptOut } from "@/lib/types";

type Node = { id: string; label: string; depth: number; page?: number | null; sourceId?: string; anchor?: string | null; children: Node[] };
type Placed = { n: Node; x: number; y: number; w: number; open: boolean };

const ROW = 40;
const GAP = 56;
const MAX_W = 260;
const PAD = 24;

/** 대략의 글자 폭(13px) — 한글·한자는 넓게. 칸 폭을 정하고 넘치면 말줄임한다. */
function textW(s: string): number {
  let w = 0;
  for (const ch of s) w += ch.charCodeAt(0) > 0x2e80 ? 13 : 7.4;
  return w;
}

function fit(s: string, max: number): string {
  if (textW(s) + PAD <= max) return s;
  let out = "";
  for (const ch of s) {
    if (textW(out + ch + "…") + PAD > max) break;
    out += ch;
  }
  return `${out}…`;
}

function buildTree(name: string, chapters: { map: DocumentMapOut }[], priorLabel: string): Node {
  const concept = (c: MapConceptOut, sid: string, depth: number): Node =>
    ({ id: `c:${sid}:${c.id}`, label: c.name, depth, page: c.page, sourceId: sid, anchor: c.anchor_text, children: c.children.map((k) => concept(k, sid, depth + 1)) });
  return {
    id: "root", label: name, depth: 0,
    children: chapters.map(({ map }) => ({
      id: `d:${map.source_id}`, label: map.filename.replace(/\.[^.]+$/, ""), depth: 1,
      children: map.groups.map((g) => ({
        id: `g:${map.source_id}:${g.key}`, label: g.prior ? priorLabel : g.label, depth: 2,
        children: g.concepts.map((c) => concept(c, map.source_id, 3)),
      })),
    })),
  };
}

function allIds(n: Node, out: string[] = []): string[] {
  if (n.children.length) out.push(n.id);
  n.children.forEach((k) => allIds(k, out));
  return out;
}

export function NotebookMindmap({ notebookId, notebookName, onOpenSource }: {
  notebookId: string;
  notebookName: string;
  onOpenSource: (sourceId: string, page: number, anchor?: string | null) => void;
}) {
  const t = useT();
  const [tree, setTree] = useState<Node | null | "error">(null);
  const [open, setOpen] = useState<Set<string>>(new Set(["root"]));
  const svgRef = useRef<SVGSVGElement>(null);
  const priorLabel = t("먼저 알아둘 개념");
  useEffect(() => {
    api.notebookCurriculum(notebookId).then((r) => {
      const root = buildTree(notebookName, r.chapters, priorLabel);
      setTree(root);
      setOpen(new Set(["root", ...root.children.map((d) => d.id)]));   // 처음엔 자료까지 — 주제는 눌러서 편다
    }, () => setTree("error"));
  }, [notebookId, notebookName, priorLabel]);

  const layout = useMemo(() => {
    if (!tree || tree === "error") return null;
    // 보이는 마디만, 깊이별 칸 폭 = 그 깊이에서 가장 긴 이름(상한 MAX_W)
    const visible: Node[] = [];
    const walk = (n: Node) => {
      visible.push(n);
      if (open.has(n.id)) n.children.forEach(walk);
    };
    walk(tree);
    const colW: number[] = [];
    for (const n of visible) colW[n.depth] = Math.max(colW[n.depth] ?? 0, Math.min(MAX_W, textW(n.label) + PAD));
    const colX: number[] = [0];
    for (let d = 1; d < colW.length; d++) colX[d] = colX[d - 1] + colW[d - 1] + GAP;
    // 잎마다 한 줄, 부모는 자식들 가운데(NotebookLM 배치)
    const placed: Placed[] = [];
    const links: { from: Placed; to: Placed }[] = [];
    let row = 0;
    const place = (n: Node): Placed => {
      const isOpen = open.has(n.id) && n.children.length > 0;
      const me: Placed = { n, x: colX[n.depth], y: 0, w: colW[n.depth], open: isOpen };
      if (isOpen) {
        const kids = n.children.map(place);
        me.y = (kids[0].y + kids[kids.length - 1].y) / 2;
        kids.forEach((k) => links.push({ from: me, to: k }));
      } else me.y = row++ * ROW + ROW / 2;
      placed.push(me);
      return me;
    };
    place(tree);
    const width = colX[colX.length - 1] + colW[colW.length - 1] + 40;
    return { placed, links, width, height: row * ROW + 8 };
  }, [tree, open]);

  if (tree === null) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;
  if (tree === "error" || !layout) return <p className="hint nb-pad">{t("학습 지도를 불러오지 못했습니다.")}</p>;
  if (!tree.children.length) return <p className="hint nb-pad">{t("처리가 끝나면 학습 지도가 여기에 그려집니다.")}</p>;

  const toggle = (id: string) => setOpen((s) => {
    const n = new Set(s);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    return n;
  });

  const serialize = (): string => {
    const el = svgRef.current!;
    const css = getComputedStyle(el);
    const xml = new XMLSerializer().serializeToString(el)
      .replace(/var\((--[\w-]+)\)/g, (_, v: string) => css.getPropertyValue(v).trim() || "#888");
    return xml.includes("xmlns=") ? xml : xml.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"');
  };
  const save = (blob: Blob, ext: string) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${notebookName || "mindmap"}.${ext}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const exportSvg = () => save(new Blob([serialize()], { type: "image/svg+xml" }), "svg");
  const exportPng = () => {
    const img = new Image();
    const url = URL.createObjectURL(new Blob([serialize()], { type: "image/svg+xml" }));
    img.onload = () => {
      const k = 2;
      const c = document.createElement("canvas");
      c.width = layout.width * k;
      c.height = layout.height * k;
      const ctx = c.getContext("2d")!;
      ctx.fillStyle = getComputedStyle(svgRef.current!).getPropertyValue("--syn-surface").trim() || "#fff";
      ctx.fillRect(0, 0, c.width, c.height);
      ctx.scale(k, k);
      ctx.drawImage(img, 0, 0);
      URL.revokeObjectURL(url);
      c.toBlob((b) => b && save(b, "png"), "image/png");
    };
    img.src = url;
  };

  const tool = "flex h-8 items-center border-0 bg-transparent gap-1.5 rounded-md px-2.5 text-meta text-ink-muted hover:bg-sunken hover:text-ink";
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-none flex-wrap items-center gap-1 px-[18px] pt-3 pb-2">
        <button type="button" className={tool} onClick={() => setOpen(new Set(allIds(tree)))}><Icon name="maximize" size={14} /> {t("모두 펼치기")}</button>
        <button type="button" className={tool} onClick={() => setOpen(new Set(["root"]))}><Icon name="minus" size={14} /> {t("모두 접기")}</button>
        <span className="ml-auto" />
        <button type="button" className={tool} onClick={exportSvg}><Icon name="upload" size={14} className="rotate-180" /> SVG</button>
        <button type="button" className={tool} onClick={exportPng}><Icon name="upload" size={14} className="rotate-180" /> PNG</button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-[18px] pb-6">
        <svg ref={svgRef} width={layout.width} height={layout.height} viewBox={`0 0 ${layout.width} ${layout.height}`}
          fontFamily="Pretendard, 'Noto Sans KR', system-ui, sans-serif" fontSize={13} role="tree" aria-label={t("마인드맵")}>
          <g fill="none" stroke="var(--syn-border-strong)" strokeWidth={1.25}>
            {layout.links.map(({ from, to }) => {
              const sx = from.x + from.w + 23;   // 접기 동그라미 오른쪽에서 출발
              const mx = (sx + to.x) / 2;
              return <path key={`${from.n.id}>${to.n.id}`} d={`M${sx},${from.y} C${mx},${from.y} ${mx},${to.y} ${to.x},${to.y}`} />;
            })}
          </g>
          {layout.placed.map((p) => {
            const { n } = p;
            const has = n.children.length > 0;
            const leafPage = !has && n.page && n.sourceId;
            const fill = n.depth === 0 ? "var(--syn-action-soft)" : n.depth === 1 ? "var(--syn-well)" : n.depth === 2 ? "var(--syn-bg-subtle)" : "var(--syn-surface)";
            const act = () => (has ? toggle(n.id) : leafPage ? onOpenSource(n.sourceId!, n.page!, n.anchor) : undefined);
            return (
              <g key={n.id} transform={`translate(${p.x},${p.y})`} role="treeitem" aria-expanded={has ? p.open : undefined}
                aria-label={n.label} tabIndex={has || leafPage ? 0 : -1} style={{ cursor: has || leafPage ? "pointer" : "default", outline: "none" }}
                onClick={act} onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    act();
                  }
                }}>
                <title>{leafPage ? `${n.label} · p.${n.page}` : n.label}</title>
                <rect x={0} y={-14} width={p.w} height={28} rx={14} fill={fill} stroke={n.depth >= 3 ? "var(--syn-border)" : "none"} />
                <text x={12} y={4.5} fill={n.depth >= 3 ? "var(--syn-text-muted)" : "var(--syn-text)"} fontWeight={n.depth <= 1 ? 600 : 400}>
                  {fit(n.label, p.w)}
                </text>
                {has && (
                  <g transform={`translate(${p.w + 14},0)`}>
                    <circle r={9} fill="var(--syn-surface)" stroke="var(--syn-border-strong)" />
                    <path d={p.open ? "M2,-3.5 L-2,0 L2,3.5" : "M-2,-3.5 L2,0 L-2,3.5"} fill="none" stroke="var(--syn-text-muted)" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" />
                  </g>
                )}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

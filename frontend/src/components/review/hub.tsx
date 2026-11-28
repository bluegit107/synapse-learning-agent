"use client";

// 복습 허브(2026-10-25 — 옛 스튜디오를 탭 하나로) — 오늘 복습 · 측정 지표 · 배우는 길(문서·단원) · 많이 틀린 개념 · 주제별.
// 어디서든 바로 퀴즈를 열 수 있다(자유도): 범위 = 전체 | 묶음 | 문서 | 단원 | 개념. 흐름을 강제하지 않는다.
// 숫자는 전부 측정값(복습 기록·FSRS 상태·예정일)이다 — 예측 점수·확률은 보이지 않는다.
import Link from "next/link";
import { DropdownMenu } from "radix-ui";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { STATE_LABEL } from "@/components/graph/node-inspector";
import { tk, useT } from "@/i18n";
// 노트북 안(복습 탭)에서는 자료·개념 링크가 옛 서재로 나가지 않고 노트북 탭을 연다
type HubNav = { onOpenDoc?: (sourceId: string) => void; onOpenConcept?: (entityId: string) => void };
const NavCtx = createContext<HubNav>({});

function HubLink({ doc, node, className, title, children }: {
  doc?: string; node?: string; className?: string; title?: string; children: ReactNode;
}) {
  const nav = useContext(NavCtx);
  const go = doc ? nav.onOpenDoc && (() => nav.onOpenDoc!(doc)) : node ? nav.onOpenConcept && (() => nav.onOpenConcept!(node)) : undefined;
  if (go) return <button type="button" onClick={go} className={cn("text-left", className)} title={title}>{children}</button>;
  return <Link href={doc ? mapHref(doc) : conceptHref(node!)} className={className} title={title}>{children}</Link>;
}

import type { T } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { conceptHref, mapHref } from "@/lib/reader-link";
import type {
  CardBucketsOut,
  CohortOut,
  CollectionOut,
  DocumentMapOut,
  DocumentReviewStatsOut,
  MapConceptOut,
  NodeState,
  ReviewHubStatsOut,
  ScopedSessionIn,
  SourceDocumentOut,
} from "@/lib/types";

type Scope = { kind: "all" } | { kind: "collection"; id: string } | { kind: "source"; id: string };
export type StartSession = (ids: string[], label: string) => void;

// 카드 상태 = 그래프·진척 막대와 같은 색과 이름(한 의미 한 색)
const BUCKETS = [
  { key: "mature", label: tk("익숙함"), color: "var(--syn-progress-mature)" },
  { key: "learning", label: tk("학습 중"), color: "var(--syn-progress-learning)" },
  { key: "weak", label: tk("취약"), color: "var(--syn-progress-weak)" },
  { key: "new", label: tk("새 카드"), color: "var(--syn-progress-new)" },
] as const;

const STATE_COLOR: Record<NodeState, string> = {
  weak: "var(--syn-state-weak)",
  due: "var(--syn-state-due)",
  learning: "var(--syn-state-learning)",
  mastered: "var(--syn-state-mastered)",
  unlearned: "var(--syn-state-unlearned)",
  isolated: "var(--syn-state-isolated)",
};

const pct = (ok: number, n: number) => (n ? Math.round((ok / n) * 100) : null);
const stem = (f: string) => f.replace(/\.[^.]+$/, "");

function Section({ title, info, action, children }: { title: string; info?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-1.5 text-micro font-medium text-ink-faint">
          {title}
          {info && <InfoTip size={13}>{info}</InfoTip>}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("rounded-lg border border-line bg-surface", className)}>{children}</div>;
}

function QuizButton({ onClick, label, primary = false, busy = false }: { onClick: () => void; label: string; primary?: boolean; busy?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy}
      className={cn(
        "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-3 text-meta font-medium transition-colors disabled:opacity-50",
        primary ? "bg-accent text-on-accent hover:bg-accent-hover" : "border border-line text-ink hover:bg-sunken",
      )}
    >
      <Icon name="play" size={12} />
      {label}
    </button>
  );
}

/** 카드 상태 막대 — 칸 사이 2px 틈, 색만으로 구분하지 않게 범례에 이름과 수 */
function BucketBar({ b, legend = false, height = 8 }: { b: CardBucketsOut; legend?: boolean; height?: number }) {
  const t = useT();
  const parts = BUCKETS.map((k) => ({ ...k, n: b[k.key] })).filter((k) => k.n > 0);
  // 아직 아무것도 안 배웠으면 막대 대신 글 한 줄 — 처음엔 회색 막대만 길게 줄지어 보였다(2026-11-01 사용자 피드백)
  const blank = b.total === b.new;
  if (blank && !legend) {
    return <p className="text-micro text-ink-faint tabular-nums">{b.total ? t("새 카드 {n}", { n: b.total }) : t("카드 없음")}</p>;
  }
  return (
    <div className="space-y-2">
      {!blank && <div className={cn("flex w-full gap-[2px] overflow-hidden rounded-full", !legend && "max-w-56")} style={{ height }} role="img"
        aria-label={BUCKETS.map((k) => `${t(k.label)} ${b[k.key]}`).join(", ")}>
        {b.total === 0 ? <span className="flex-1 bg-sunken" /> : parts.map((k) => (
          // 새 카드(아직 안 배운 몫)는 빈 칸(테두리만) — 채워진 회색 막대처럼 보이지 않게
          <span key={k.key} title={`${t(k.label)} ${k.n}`}
            style={k.key === "new" ? { flexGrow: k.n, boxShadow: "inset 0 0 0 1px var(--color-line)", borderRadius: 999 } : { flexGrow: k.n, background: k.color }} />
        ))}
      </div>}
      {legend && (
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-meta text-ink-muted">
          {BUCKETS.map((k) => (
            <span key={k.key} className="inline-flex items-center gap-1.5">
              <i className="inline-block size-2 rounded-full" style={{ background: k.color }} />
              {t(k.label)} <span className="tabular-nums text-ink">{b[k.key]}</span>
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

function shortDate(iso: string) {
  const [, m, d] = iso.split("-");
  return `${Number(m)}/${Number(d)}`;
}

/** 날짜별 막대(한 계열) — 마우스·포커스로 그 날 값을 위 줄에 읽어 준다 */
function DayBars({ items, color, readout, empty }: {
  items: { date: string; value: number }[];
  color: string;
  readout: (i: { date: string; value: number }) => string;
  empty: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...items.map((i) => i.value));
  const shown = hover !== null ? items[hover] : null;
  return (
    <div className="space-y-2">
      <p className="h-5 text-meta text-ink-muted tabular-nums">{shown ? readout(shown) : items.every((i) => !i.value) ? empty : " "}</p>
      <div className="flex h-20 items-end gap-[2px] border-b border-line" onMouseLeave={() => setHover(null)}>
        {items.map((it, i) => (
          <button
            key={it.date}
            type="button"
            tabIndex={0}
            aria-label={readout(it)}
            onMouseEnter={() => setHover(i)}
            onFocus={() => setHover(i)}
            onBlur={() => setHover(null)}
            className="flex h-full flex-1 items-end justify-center"
          >
            <span
              className="w-full max-w-[18px] rounded-t-[4px] transition-opacity"
              style={{
                height: it.value ? `${Math.max(4, (it.value / max) * 100)}%` : 0,
                background: color,
                opacity: hover === null || hover === i ? 1 : 0.45,
              }}
            />
          </button>
        ))}
      </div>
      <div className="flex justify-between text-micro text-ink-faint tabular-nums">
        <span>{items[0] && shortDate(items[0].date)}</span>
        <span>{items.at(-1) && shortDate(items.at(-1)!.date)}</span>
      </div>
    </div>
  );
}

function Stat({ label, value, sub, info }: { label: string; value: ReactNode; sub?: ReactNode; info?: ReactNode }) {
  return (
    <div className="min-w-0 space-y-1 px-5 py-4">
      <p className="flex items-center gap-1 text-meta text-ink-muted">
        {label}
        {info && <InfoTip size={13}>{info}</InfoTip>}
      </p>
      <p className="font-serif text-title tabular-nums">{value}</p>
      {sub && <p className="text-micro text-ink-faint tabular-nums">{sub}</p>}
    </div>
  );
}

function accuracyText(ok: number, n: number, t: T) {
  const p = pct(ok, n);
  return p === null ? "—" : t("{p}% · {n}회", { p, n });
}

const REASON_LABEL: Record<string, string> = {
  too_easy: tk("너무 쉬움"), too_hard: tk("너무 어려움"), ambiguous: tk("모호함"), off_material: tk("자료 밖"),
};

function qualityTitle(doc: DocumentReviewStatsOut, t: ReturnType<typeof useT>): string {
  const parts = [t("첫 시도 정답 {k}/{n}", { k: doc.first_correct, n: doc.first_tries }), `👍 ${doc.thumbs_up} · 👎 ${doc.thumbs_down}`];
  const reasons = Object.entries(doc.down_reasons ?? {}).map(([r, n]) => `${t(REASON_LABEL[r] ?? r)} ${n}`);
  return [...parts, ...reasons].join(" · ");
}

/** 배우는 길 — 문서 한 줄 + 펼치면 단원(저자·골격 순서)별 개념과 단원 퀴즈 */
function DocPath({ doc, start, busy }: { doc: DocumentReviewStatsOut; start: (b: ScopedSessionIn, label: string) => void; busy: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [map, setMap] = useState<DocumentMapOut | null | "error">(null);
  useEffect(() => {
    if (!open || map !== null) return;
    api.documentMap(doc.source_id).then(setMap, () => setMap("error"));
  }, [open, map, doc.source_id]);
  const name = stem(doc.filename);
  return (
    <li className="border-b border-line last:border-b-0">
      <div className="flex items-center gap-3 px-4 py-3">
        <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
          aria-label={open ? t("접기") : t("펴기")} className="grid size-6 shrink-0 place-items-center rounded-md text-ink-muted hover:bg-sunken">
          <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />
        </button>
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex items-baseline gap-2">
            <HubLink doc={doc.source_id} className="truncate font-serif text-ui font-semibold text-ink no-underline hover:text-accent">
              {name}
            </HubLink>
            {doc.due_now > 0 && (
              <span className="shrink-0 rounded-full bg-state-due px-1.5 text-micro font-semibold text-on-accent tabular-nums"
                title={t("복습할 카드 {n}장", { n: doc.due_now })}>{doc.due_now}</span>
            )}
          </div>
          <BucketBar b={doc} height={5} />
        </div>
        <span className="hidden w-28 shrink-0 text-right text-meta text-ink-muted tabular-nums sm:block" title={t("누적 정답률")}>
          {accuracyText(doc.correct, doc.reviews, t)}
          {/* 카드 품질 측정값 — 처음 푼 판단의 정답률 · 👎 수(이유는 올리면) */}
          {(doc.first_tries > 0 || doc.thumbs_down > 0) && (
            <span className="block text-micro text-ink-faint" title={qualityTitle(doc, t)}>
              {doc.first_tries > 0 && t("첫 시도 {p}%", { p: Math.round((doc.first_correct / doc.first_tries) * 100) })}
              {doc.first_tries > 0 && doc.thumbs_down > 0 && " · "}
              {doc.thumbs_down > 0 && `👎 ${doc.thumbs_down}`}
            </span>
          )}
        </span>
        <QuizButton busy={busy} label={t("퀴즈")} onClick={() => start({ source_id: doc.source_id, limit: 30 }, name)} />
      </div>
      {open && (
        <div className="pb-3 pl-13 pr-4">
          {map === null ? <p className="text-meta text-ink-muted">{t("불러오는 중...")}</p>
            : map === "error" ? <p className="text-meta text-ink-muted">{t("학습 지도를 불러오지 못했습니다.")}</p>
              : map.groups.length === 0 ? <p className="text-meta text-ink-muted">{t("단원이 없습니다.")}</p>
                : (
                  <ol className="space-y-3">
                    {map.groups.map((g, gi) => {
                      const concepts = flatten(g.concepts);
                      const mastered = concepts.filter((c) => c.state === "mastered").length;
                      const label = g.prior ? t("먼저 알아둘 개념") : g.label;
                      return (
                        <li key={g.key} className="space-y-1.5">
                          <div className="flex items-center gap-2">
                            <span className="w-5 shrink-0 text-micro text-ink-faint tabular-nums">{g.prior ? "·" : gi + (map.groups[0]?.prior ? 0 : 1)}</span>
                            <span className="min-w-0 flex-1 truncate text-ui">{label}</span>
                            <span className="shrink-0 text-micro text-ink-faint tabular-nums" title={t("익숙함 / 개념")}>{mastered}/{concepts.length}</span>
                            {concepts.length > 0 && (
                              <button type="button" disabled={busy}
                                onClick={() => start({ source_id: doc.source_id, entity_ids: concepts.map((c) => c.id), limit: 30 }, `${name} · ${label}`)}
                                className="shrink-0 rounded-md px-2 py-0.5 text-micro text-ink-muted hover:bg-sunken hover:text-ink disabled:opacity-50">
                                {t("단원 퀴즈")}
                              </button>
                            )}
                          </div>
                          <div className="flex flex-wrap gap-1.5 pl-7">
                            {concepts.map((c) => (
                              <HubLink key={c.id} node={c.id} title={c.state ? t(STATE_LABEL[c.state]) : undefined}
                                className="inline-flex items-center gap-1.5 rounded-full border border-line px-2 py-0.5 text-micro text-ink no-underline hover:bg-sunken">
                                <i className="inline-block size-1.5 rounded-full" style={{ background: c.state ? STATE_COLOR[c.state] : "var(--syn-state-unlearned)" }} />
                                {c.name}
                              </HubLink>
                            ))}
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                )}
        </div>
      )}
    </li>
  );
}

/** 주제(그래프 노드군)별 — 옛 스튜디오의 '주제별 학습'. 수치는 백엔드가 FSRS 결과로 센 카드 수 그대로 */
function Topics({ onReview, busy }: { onReview: (community: number, label: string) => void; busy: boolean }) {
  const t = useT();
  const [topics, setTopics] = useState<CohortOut[] | null>(null);
  const [all, setAll] = useState(false);
  useEffect(() => {
    // 고립 개념은 1개짜리 코호트로 앞에 온다 — 넉넉히 받아 거른다
    api.cohorts(undefined, 200).then((c) => setTopics(c.filter((x) => x.kind !== "isolated" && x.card_count > 0)), () => setTopics([]));
  }, []);
  if (topics === null) return <p className="text-meta text-ink-muted">{t("불러오는 중...")}</p>;
  if (topics.length === 0) return <Panel className="px-5 py-4 text-meta text-ink-muted">{t("자료를 추가하면 주제별 진척이 여기에 나타납니다.")}</Panel>;
  const shown = all ? topics : topics.slice(0, 6);
  return (
    <Panel>
      <ul>
        {shown.map((tp) => {
          const m = tp.mature_card_count ?? 0;
          const l = tp.learning_card_count ?? 0;
          const n = tp.new_card_count ?? 0;
          return (
            <li key={tp.community} className="flex items-center gap-3 border-b border-line px-4 py-3 last:border-b-0">
              <div className="min-w-0 flex-1 space-y-1.5">
                <p className="truncate text-ui">{tp.label}</p>
                <BucketBar b={{ total: m + l + n, mature: m, learning: l, new: n, weak: 0, due_now: 0 }} height={5} />
              </div>
              <span className="hidden w-28 shrink-0 text-right text-meta text-ink-muted tabular-nums sm:block">
                {t("익숙함 {m}/{total}", { m, total: m + l + n })}
              </span>
              <QuizButton busy={busy} label={t("퀴즈")} onClick={() => onReview(tp.community, tp.label)} />
            </li>
          );
        })}
      </ul>
      {topics.length > 6 && (
        <button type="button" onClick={() => setAll((v) => !v)} className="w-full border-t border-line py-2 text-meta text-ink-muted hover:bg-sunken/60">
          {all ? t("접기") : t("{n}개 더 보기", { n: topics.length - 6 })}
        </button>
      )}
    </Panel>
  );
}

function flatten(cs: MapConceptOut[]): MapConceptOut[] {
  return cs.flatMap((c) => [c, ...flatten(c.children ?? [])]);
}

/** 범위 고르기 — 운영체제 기본 목록 대신 앱 모양. 묶음·자료를 머리글로 나눈다 */
function ScopePicker({ scope, onChange, cols, docs, label }: {
  scope: Scope;
  onChange: (s: Scope) => void;
  cols: CollectionOut[];
  docs: SourceDocumentOut[];
  label: string;
}) {
  const t = useT();
  const key = scope.kind === "all" ? "all" : `${scope.kind}:${scope.id}`;
  const item = (k: string, text: string, icon: "library" | "folder" | "file", next: Scope) => (
    <DropdownMenu.Item
      key={k}
      onSelect={() => onChange(next)}
      className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-ui text-ink outline-none data-[highlighted]:bg-sunken"
    >
      <Icon name={icon} size={14} className="shrink-0 text-ink-faint" />
      <span className="min-w-0 flex-1 truncate">{text}</span>
      {k === key && <Icon name="check" size={14} className="shrink-0 text-accent" />}
    </DropdownMenu.Item>
  );
  const head = (text: string) => (
    <DropdownMenu.Label className="px-2.5 pb-1 pt-2.5 text-micro font-medium text-ink-faint">{text}</DropdownMenu.Label>
  );
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button type="button" aria-label={t("범위")}
          className="inline-flex h-9 max-w-72 items-center gap-2 rounded-md border border-line bg-surface px-3 text-ui text-ink transition-colors hover:border-line-strong data-[state=open]:border-line-strong">
          <Icon name="filter" size={14} className="shrink-0 text-ink-muted" />
          <span className="min-w-0 truncate">{label}</span>
          <Icon name="chevron-down" size={14} className="shrink-0 text-ink-muted" />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content data-ui align="end" sideOffset={6}
          className="z-50 max-h-[min(420px,var(--radix-dropdown-menu-content-available-height))] w-64 overflow-y-auto rounded-lg border border-line bg-surface p-1 shadow-pop data-[state=open]:animate-pop-in data-[state=closed]:animate-pop-out">
          {item("all", t("모든 자료"), "library", { kind: "all" })}
          {cols.length > 0 && head(t("묶음"))}
          {cols.map((c) => item(`collection:${c.id}`, c.name, "folder", { kind: "collection", id: c.id }))}
          {docs.length > 0 && head(t("자료"))}
          {docs.map((d) => item(`source:${d.id}`, stem(d.filename), "file", { kind: "source", id: d.id }))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

// collectionId가 있으면 그 노트북 안에서만 — 범위 고르기·제목을 숨기고 노트북 화면의 한 탭으로 쓴다
export function ReviewHub({ onStart, collectionId, onOpenDoc, onOpenConcept, hidePath = false }: {
  onStart: StartSession; collectionId?: string; onOpenDoc?: (sourceId: string) => void; onOpenConcept?: (entityId: string) => void;
  hidePath?: boolean; // 노트북 학습 현황은 위에 커리큘럼(자료 하나를 크게)이 따로 있다
}) {
  const t = useT();
  const [scope, setScope] = useState<Scope>(collectionId ? { kind: "collection", id: collectionId } : { kind: "all" });
  const [stats, setStats] = useState<ReviewHubStatsOut | null>(null);
  const [error, setError] = useState(false);
  const [cols, setCols] = useState<CollectionOut[]>([]);
  const [docs, setDocs] = useState<SourceDocumentOut[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    api.listCollections().then(setCols, () => setCols([]));
    api.listDocuments().then((d) => setDocs(d.filter((x) => x.status === "ready")), () => setDocs([]));
  }, []);
  useEffect(() => {
    setError(false);
    api.reviewStats({
      collection: scope.kind === "collection" ? scope.id : null,
      source: scope.kind === "source" ? scope.id : null,
    }).then(setStats, () => setError(true));
  }, [scope]);

  const scopeBody: ScopedSessionIn = scope.kind === "collection" ? { collection_id: scope.id } : scope.kind === "source" ? { source_id: scope.id } : {};
  const scopeName = scope.kind === "collection" ? cols.find((c) => c.id === scope.id)?.name
    : scope.kind === "source" ? stem(docs.find((d) => d.id === scope.id)?.filename ?? "") : null;

  const start = useCallback(async (body: ScopedSessionIn, label: string) => {
    setBusy(true);
    setNotice(null);
    try {
      const s = await api.scopedSession(body);
      if (s.card_ids.length === 0) setNotice(tk("이 범위에는 아직 카드가 없습니다."));
      else onStart(s.card_ids, label);
    } catch {
      setNotice(tk("퀴즈를 열지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }, [onStart]);

  // 배우는 길 — 묶음 순서대로, 묶음 없는 자료는 마지막
  const grouped = useMemo(() => {
    const list = stats?.documents ?? [];
    const out: { key: string; name: string | null; docs: DocumentReviewStatsOut[] }[] = [];
    for (const c of cols) {
      const ds = list.filter((d) => d.collection_id === c.id);
      if (ds.length) out.push({ key: c.id, name: c.name, docs: ds });
    }
    const rest = list.filter((d) => !d.collection_id || !cols.some((c) => c.id === d.collection_id));
    if (rest.length) out.push({ key: "none", name: cols.length ? t("미분류") : null, docs: rest });
    return out;
  }, [stats, cols, t]);

  const due = stats?.cards.due_now ?? 0;
  return (
    <NavCtx.Provider value={{ onOpenDoc, onOpenConcept }}>
    <div data-ui className="space-y-10 py-6">
      {!collectionId && (
        <div className="flex flex-wrap items-end justify-between gap-4">
          <h1 className="font-serif text-display">{t("복습")}</h1>
          <ScopePicker scope={scope} onChange={setScope} cols={cols} docs={docs} label={scopeName ?? t("모든 자료")} />
        </div>
      )}

      {error ? (
        <p className="text-ui text-ink-muted">{t("통계를 불러오지 못했습니다.")}</p>
      ) : !stats ? (
        <p className="text-ui text-ink-muted">{t("불러오는 중...")}</p>
      ) : (
        <>
          {/* 오늘 — 지금 복습할 카드(FSRS 순서) · 언제든 퀴즈(취약한 것부터) */}
          <Panel className="flex flex-wrap items-center gap-x-8 gap-y-4 px-6 py-5">
            <div className="min-w-0 flex-1">
              <p className="text-meta text-ink-muted">{scopeName ? t("{name} · 지금 복습할 카드", { name: scopeName }) : t("지금 복습할 카드")}</p>
              <p className="font-serif text-display tabular-nums">{due}</p>
              <p className="text-micro text-ink-faint tabular-nums">
                {t("오늘 복습 {n}회", { n: stats.reviewed_today })}
                {stats.forecast[1] ? ` · ${t("내일 {n}장", { n: stats.forecast[1].count })}` : ""}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {due > 0 && (
                <QuizButton primary busy={busy} label={t("복습 시작")}
                  onClick={() => void start({ ...scopeBody, due_only: true, limit: 100 }, scopeName ?? t("오늘 복습"))} />
              )}
              <QuizButton busy={busy} label={t("퀴즈 20문제")}
                onClick={() => void start({ ...scopeBody, limit: 20 }, scopeName ? t("{name} 퀴즈", { name: scopeName }) : t("퀴즈"))} />
            </div>
          </Panel>
          {notice && <p className="text-meta text-ink-muted" role="status">{t(notice)}</p>}

          {/* 측정 지표 */}
          <Section title={t("기록")} info={t("실제로 푼 기록만 셉니다. 정답 = ‘좋음’·‘쉬움’으로 평가한 복습. 예측 점수는 보이지 않습니다.")}>
            <Panel className="grid grid-cols-2 divide-line sm:grid-cols-4 sm:divide-x">
              <Stat label={t("누적 정답률")} value={pct(stats.total_correct, stats.total_reviews) === null ? "—" : `${pct(stats.total_correct, stats.total_reviews)}%`}
                sub={t("{n}회 중 {ok}회", { n: stats.total_reviews, ok: stats.total_correct })} />
              <Stat label={t("최근 {d}일", { d: stats.days })} value={t("{n}회", { n: stats.period_reviews })}
                sub={pct(stats.period_correct, stats.period_reviews) === null ? "—" : t("정답률 {p}%", { p: pct(stats.period_correct, stats.period_reviews)! })} />
              <Stat label={t("연속")} value={t("{n}일", { n: stats.streak })} info={t("오늘(또는 어제)까지 하루도 빠지지 않고 복습한 날 수")} />
              <Stat label={t("카드")} value={t("{n}장", { n: stats.cards.total })} sub={t("익숙함 {n}", { n: stats.cards.mature })} />
            </Panel>
            <Panel className="px-5 py-4">
              <BucketBar b={stats.cards} legend height={10} />
            </Panel>
            <div className="grid gap-3 sm:grid-cols-2">
              <Panel className="space-y-1 px-5 py-4">
                <p className="text-meta text-ink">{t("지난 {d}일 복습", { d: stats.days })}</p>
                <DayBars
                  items={stats.daily.map((d) => ({ date: d.date, value: d.total }))}
                  color="var(--syn-text-faint)"
                  empty={t("아직 기록이 없습니다")}
                  readout={(i) => {
                    const d = stats.daily.find((x) => x.date === i.date)!;
                    return `${shortDate(i.date)} · ${t("{n}회", { n: d.total })}${d.total ? ` · ${t("정답 {n}", { n: d.correct })}` : ""}`;
                  }}
                />
              </Panel>
              <Panel className="space-y-1 px-5 py-4">
                <p className="flex items-center gap-1 text-meta text-ink">
                  {t("앞으로 14일 예정")}
                  <InfoTip size={13}>{t("FSRS가 정한 다음 복습 날짜별 카드 수입니다. 이미 지난 것은 오늘에 더합니다.")}</InfoTip>
                </p>
                <DayBars
                  items={stats.forecast.map((f) => ({ date: f.date, value: f.count }))}
                  color="var(--syn-state-due)"
                  empty={t("예정된 복습이 없습니다")}
                  readout={(i) => `${shortDate(i.date)} · ${t("{n}장", { n: i.value })}`}
                />
              </Panel>
            </div>
          </Section>

          {/* 커리큘럼(옛 '배우는 길') */}
          {!hidePath && <Section title={t("커리큘럼")} info={t("자료마다 단원(학습 순서)을 펼쳐 개념 상태를 보고, 단원·자료 단위로 바로 퀴즈를 풉니다. 이름을 누르면 학습 지도로 갑니다.")}>
            {grouped.length === 0 ? (
              <Panel className="px-5 py-4 text-meta text-ink-muted">{t("카드가 있는 자료가 아직 없습니다.")}</Panel>
            ) : grouped.map((g) => (
              <div key={g.key} className="space-y-2">
                {g.name && (
                  <div className="flex items-center gap-2 pt-1">
                    <Icon name="folder" size={14} className="text-ink-faint" />
                    <span className="min-w-0 flex-1 truncate text-meta font-medium text-ink-muted">{g.name}</span>
                    {g.key !== "none" && (
                      <button type="button" disabled={busy} onClick={() => void start({ collection_id: g.key, limit: 30 }, g.name!)}
                        className="rounded-md px-2 py-0.5 text-micro text-ink-muted hover:bg-sunken hover:text-ink disabled:opacity-50">
                        {t("묶음 퀴즈")}
                      </button>
                    )}
                  </div>
                )}
                <Panel>
                  <ul>{g.docs.map((d) => <DocPath key={d.source_id} doc={d} start={(b, l) => void start(b, l)} busy={busy} />)}</ul>
                </Panel>
              </div>
            ))}
          </Section>}

          {/* 많이 틀린 개념 */}
          {stats.missed.length > 0 && (
            <Section title={t("최근 {d}일 많이 틀린 개념", { d: stats.days })}>
              <Panel>
                <ul>
                  {stats.missed.map((m) => (
                    <li key={m.entity_id} className="flex items-center gap-3 border-b border-line px-4 py-2.5 last:border-b-0">
                      <i className="inline-block size-2 shrink-0 rounded-full bg-state-weak" aria-hidden />
                      <HubLink node={m.entity_id} className="min-w-0 flex-1 truncate text-ui text-ink no-underline hover:text-accent">{m.name}</HubLink>
                      <span className="shrink-0 text-meta text-ink-muted tabular-nums">{t("다시 {m} / {n}회", { m: m.misses, n: m.total })}</span>
                      <QuizButton busy={busy} label={t("퀴즈")} onClick={() => void start({ ...scopeBody, entity_ids: [m.entity_id], limit: 20 }, m.name)} />
                    </li>
                  ))}
                </ul>
              </Panel>
            </Section>
          )}

          {/* 주제(그래프 노드군)별 — 옛 스튜디오의 '주제별 학습' */}
          {scope.kind === "all" && (
            <Section title={t("주제별")} info={t("‘익숙함’은 기억이 3주 이상 유지될 만큼 반복된 카드입니다. 한 번 맞혔다고 바로 익숙해지지 않습니다.")}>
              <Topics
                busy={busy}
                onReview={(community, label) => {
                  setBusy(true);
                  api.sessionFromCohort(community).then(
                    (s) => (s.card_ids.length ? onStart(s.card_ids, label) : setNotice(tk("이 범위에는 아직 카드가 없습니다."))),
                    () => setNotice(tk("퀴즈를 열지 못했습니다.")),
                  ).finally(() => setBusy(false));
                }}
              />
            </Section>
          )}
        </>
      )}
    </div>
    </NavCtx.Provider>
  );
}

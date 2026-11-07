"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ConsentNotice, useConsented } from "@/components/consent-notice";
import { useAuth } from "@/lib/auth-context";
import { DocProgress } from "@/components/doc-progress";
import { tk, useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { STAGE_DONE_LABEL, STAGE_LABEL, statusText } from "@/lib/document-status";
import { mapHref, readerHref } from "@/lib/reader-link";
import { PROFILE_HINT, PROFILE_LABEL, PROFILES } from "@/lib/profiles";
import { Select } from "@/components/select";
import { InfoTip } from "@/components/info-tip";
import { ConceptReview } from "@/components/reader/concept-review";
import { LimitNotice, useUsageLimits } from "@/components/app/usage-bar";
import type {
  DocProfile,
  DocumentBrief,
  AtomicSummaryOut,
  ConceptCandidateOut,
  DocumentStructureOut,
  SectionNodeOut,
  SourceDocumentOut,
} from "@/lib/types";

// 문서 한 개의 처리·정보 화면(옛 /documents/[id] 본문, 2026-11-01 부품으로 뺌) — 노트북 가운데 '자료' 탭과 옛 주소가 같이 쓴다.
// 노트북 안(onOpenSource·onOpenMap 있음)에서는 페이지를 옮기지 않고 노트북 탭으로 연다. 지우기도 여기서(옛 서재에만 있던 것).
export interface DocumentViewProps {
  sourceId: string;
  onOpenSource?: (sourceId: string, page: number | null) => void;
  onOpenMap?: (sourceId: string) => void;
  onDeleted?: () => void;
}

// 처리 단계 표시. 업로드 직후 구조(목차)가 먼저 보이고, 원자문서·개념은 처리되는 대로 채워진다.
const STEPS = ["structure", "concepts", "relations", "done"] as const;

function StageSteps({ doc }: { doc: SourceDocumentOut }) {
  const t = useT();
  const current =
    doc.status === "ready" ? "done" : doc.status === "indexing" ? (doc.progress.stage ?? "concepts") : "structure";
  const idx = STEPS.indexOf(current as (typeof STEPS)[number]);
  return (
    <ol className="stage-steps">
      {STEPS.map((s, i) => (
        <li key={s} className={i < idx ? "done" : i === idx ? "current" : ""}>
          {t(i < idx ? STAGE_DONE_LABEL[s] : STAGE_LABEL[s])}
        </li>
      ))}
    </ol>
  );
}

function ConfirmPanel({ doc, onChanged }: { doc: SourceDocumentOut; onChanged: () => void }) {
  const est = doc.estimate;
  const [threshold, setThreshold] = useState<number>(doc.promotion_threshold ?? est?.threshold ?? 5);
  const [pins, setPins] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const consented = useConsented();
  const { consent } = useAuth();
  const local = consent?.local === true;   // 로컬 모델만 쓰면 과금이 없다 — "$0.000" 대신 그 사실을 말한다
  const t = useT();
  const limits = useUsageLimits(doc.status);   // 통합 사용량 — 이 자료가 5시간 창의 몇 %인지, 이미 막혔는지
  const pct = limits?.enabled && limits.window_usd > 0 && est ? Math.round((est.usd / limits.window_usd) * 100) : null;
  const blocked = !!limits?.enabled && limits.blocked;

  async function act(kind: "confirm" | "cancel") {
    setBusy(true);
    setError(null);
    try {
      if (kind === "confirm") {
        const pinned = pins.split(",").map((x) => x.trim()).filter(Boolean);
        await api.confirmDocument(doc.id, { promotion_threshold: threshold, pinned_concepts: pinned });
      } else {
        await api.cancelDocument(doc.id);
      }
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 429 ? t("사용량 한도") : err instanceof ApiError ? err.message : t("요청에 실패했습니다."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card confirm-panel">
      <p className="card-title">{t("처리를 시작할까요?")}</p>
      {doc.warning === "scanned_suspect" && (
        <p className="warning-text">
          {est?.vision_pages
            ? t("⚠ 스캔본(이미지) PDF로 보입니다 — 글자가 거의 없는 쪽은 이미지로 다시 읽습니다.")
            : t("⚠ 스캔본(이미지) PDF로 보입니다 — 이 서버 설정에서는 쪽을 이미지로 읽지 못해 결과가 비거나 불완전할 수 있습니다.")}
        </p>
      )}
      {doc.warning === "over_cap" && (
        <p className="warning-text">
          {t("⚠ 추정 비용이 문서당 상한(${cap})을 넘습니다. 핵심 개념 기준을 올려도 맞추지 못했습니다 — 계속하면 상한을 넘을 수 있습니다.", {
            cap: est?.cap_usd ?? "?",
          })}
        </p>
      )}
      {doc.warning === "cost_cap_reached" && (
        <p className="warning-text">
          {t("⚠ 처리 중 실제 비용이 문서당 상한(${cap})에 닿아 멈췄습니다(지금까지 약 ${spent}). 끝난 부분은 이미 저장돼 검색·그래프에 보입니다. 계속하면 이 문서는 상한 없이 끝까지 처리합니다.", {
            cap: est?.cap_usd ?? "?",
            spent: (doc.progress.spent_usd ?? 0).toFixed(3),
          })}
        </p>
      )}
      {est && doc.warning !== "cost_cap_reached" && (
        <p className="hint">
          {t("목차 {sections}개 · 예상 원자문서 약 {atoms}개 · 예상 핵심 개념 약 {promoted}개 · 카드 약 {cards}장", {
            sections: doc.section_count,
            atoms: est.atoms,
            promoted: est.promoted,
            cards: est.card_atoms,
          })}
          {!!est.vision_pages && ` · ${t("그림·수식이 많은 {n}쪽은 이미지로 읽음", { n: est.vision_pages })}`}
          <br />
          {local ? (
            t("이 서버의 로컬 모델로 처리합니다 — 외부 AI 서비스로 보내지 않고 과금도 없습니다.")
          ) : (
            <>
              {t("추정 비용 약")} <strong>${est.usd.toFixed(3)}</strong>{" "}
              {pct !== null && <strong>{t("· 5시간 사용량의 약 {p}%", { p: pct })}</strong>}{" "}
              ({COST_PARTS.filter(([k]) => (est.breakdown[k] ?? 0) >= 0.0005)
                .map(([k, label]) => `${t(label)} $${est.breakdown[k].toFixed(3)}`).join(" · ")})
              {" "}{t("— 과거 처리 기록 기반 추정치이며 청구 금액이 아닙니다.")}
            </>
          )}
          {est.raised_from != null &&
            ` ${t("상한에 맞추려고 핵심 개념 기준을 {from} → {to}로 올렸습니다.", { from: est.raised_from, to: est.threshold })}`}
        </p>
      )}
      <label className="hint">
        {t("핵심 개념 기준 — 이 수 이상의 원자문서에 나오는 개념만 그래프 노드가 됩니다(제목·목차에 나오는 개념은 항상 포함)")}
        <input
          type="number"
          min={1}
          max={100}
          value={threshold}
          onChange={(e) => setThreshold(Number(e.target.value) || 1)}
          style={{ width: 80, marginLeft: 8 }}
        />
      </label>
      <label className="hint" style={{ display: "block", marginTop: 8 }}>
        {t("꼭 포함할 개념(쉼표로 구분, 선택)")}
        <input value={pins} onChange={(e) => setPins(e.target.value)} placeholder={t("예: 세포 호흡, ATP")} style={{ width: "100%" }} />
      </label>
      {error && <p className="error-text">{error}</p>}
      <LimitNotice limits={limits} />
      <ConsentNotice action={tk("핵심 개념 추출·카드 생성을 시작할")} />
      <div className="btn-row">
        <button className="btn" disabled={busy || !consented || blocked} onClick={() => act("confirm")}>
          {t("계속")}
        </button>
        <button className="btn btn-secondary" disabled={busy} onClick={() => act("cancel")}>
          {t("취소")}
        </button>
      </div>
    </div>
  );
}

function SectionTree({ nodes, sourceId, onOpenSource }: {
  nodes: SectionNodeOut[]; sourceId: string; onOpenSource?: DocumentViewProps["onOpenSource"];
}) {
  const t = useT();
  if (nodes.length === 0) return null;
  return (
    <ul className="section-tree">
      {nodes.map((n) => (
        <li key={n.id}>
          {n.page ? (
            onOpenSource ? <a href="#" onClick={(e) => (e.preventDefault(), onOpenSource(sourceId, n.page ?? null))}>{n.title}</a>
              : <Link href={readerHref(sourceId, n.page)}>{n.title}</Link>
          ) : <span>{n.title}</span>}
          {n.page && <span className="src-page static">p.{n.page}</span>}
          {(n.atomic_count > 0 || n.concept_count > 0) && (
            <span className="hint">
              {" "}
              · {t("원자문서 {n}", { n: n.atomic_count })}
              {n.concept_count > 0 && ` · ${t("개념 {n}", { n: n.concept_count })}`}
            </span>
          )}
          {n.level < 2 && <SectionTree nodes={n.children} sourceId={sourceId} onOpenSource={onOpenSource} />}
        </li>
      ))}
    </ul>
  );
}

function Candidates({ sourceId }: { sourceId: string }) {
  const [items, setItems] = useState<ConceptCandidateOut[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const consented = useConsented();
  const t = useT();
  const load = useCallback(() => {
    api.documentConcepts(sourceId, false, 30).then(setItems).catch(() => setItems([]));
  }, [sourceId]);
  useEffect(load, [load]);
  if (!items || items.length === 0) return null;
  return (
    <details className="card">
      <summary>{t("핵심으로 승격되지 않은 후보 {n}개 — 필요한 개념은 직접 지정할 수 있습니다", { n: items.length })}</summary>
      <p className="hint">
        {t("이 용어들은 원자문서 본문에 남아 질문하기(검색)에는 그대로 쓰이지만, 그래프 노드·카드·병합 제안은 만들지 않습니다.")}
      </p>
      <div>
        {items.map((c) => (
          <button
            key={c.norm_key}
            className="tag"
            disabled={busy !== null || !consented}
            title={t("원자문서 {n}개에 등장", { n: c.doc_freq }) + (c.in_heading ? ` · ${t("제목에 등장")}` : "")}
            onClick={async () => {
              setBusy(c.norm_key);
              try {
                await api.promoteConcept(c.norm_key);
                load();
              } finally {
                setBusy(null);
              }
            }}
          >
            + {c.display} ({c.doc_freq})
          </button>
        ))}
      </div>
    </details>
  );
}

// 개념 검수(HITL) — 뽑힌 골격 개념을 고친다. 골격 없이 처리된 자료는 칸을 두지 않는다
function ReviewSection({ sourceId, skeleton, onSkeleton, onOpenSource }: {
  sourceId: string; skeleton: boolean; onSkeleton: (v: boolean) => void; onOpenSource: (page: number) => void;
}) {
  const t = useT();
  useEffect(() => {
    api.documentMap(sourceId).then((m) => onSkeleton(!!m.skeleton), () => onSkeleton(false));
  }, [sourceId, onSkeleton]);
  if (!skeleton) return null;
  return (
    <details className="card">
      <summary>{t("개념 검수")}</summary>
      <ConceptReview sourceId={sourceId} selectedId={null} onPickConcept={() => undefined}
        onOpenSource={(page) => onOpenSource(page)} onChanged={() => undefined} />
    </details>
  );
}

function AtomicList({ atomics }: { atomics: AtomicSummaryOut[] }) {
  return (
    <div>
      {atomics.map((a) => (
        <Link
          key={a.id}
          href={`/atomics/${a.id}`}
          className="card"
          style={{ display: "block", textDecoration: "none", color: "inherit" }}
        >
          <p className="card-title">{a.title}</p>
          <p className="hint">
            {a.body_md.slice(0, 140)}
            {a.body_md.length > 140 ? "..." : ""}
          </p>
          <div>
            {a.tags.map((tag) => (
              <span key={tag} className="tag">
                {tag}
              </span>
            ))}
          </div>
        </Link>
      ))}
    </div>
  );
}

export function DocumentView({ sourceId, onOpenSource, onOpenMap, onDeleted }: DocumentViewProps) {
  const router = useRouter();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [skeleton, setSkeleton] = useState(false);   // 학습 골격으로 처리한 자료만 검수(옛 학습 지도의 '검수' 보기를 여기로, 2026-11-01)
  const [doc, setDoc] = useState<SourceDocumentOut | null>(null);
  const [structure, setStructure] = useState<DocumentStructureOut | null>(null);
  const [atomics, setAtomics] = useState<AtomicSummaryOut[]>([]);
  const [error, setError] = useState<string | null>(null);
  const t = useT();

  const load = useCallback(async () => {
    try {
      const docs = await api.listDocuments();
      const d = docs.find((x) => x.id === sourceId) ?? null;
      setDoc(d);
      if (!d) return;
      const [s, a] = await Promise.all([api.documentStructure(sourceId), api.listAtomics(sourceId)]);
      setStructure(s);
      setAtomics(a);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("불러오지 못했습니다."));
    }
  }, [sourceId, t]);

  useEffect(() => {
    load();
    // 처리 중에는 끝난 청크·배치가 계속 채워진다 — 주기적으로 갱신(전체 완료를 기다리지 않는다)
    const timer = setInterval(() => {
      if (!doc || ["pending", "indexing"].includes(doc.status)) load();
    }, 4000);
    return () => clearInterval(timer);
  }, [load, doc]);

  if (error) return <p className="error-text">{error}</p>;
  if (doc === null) return <p className="hint">{t("불러오는 중...")}</p>;

  return (
    <>
      <h1>{doc.filename}</h1>
      <p className="hint">
        {statusText(doc, t)} · {t("원자문서 {n}개", { n: doc.atomic_count })}
        {doc.progress.concepts > 0 && ` · ${t("핵심 개념 {n}개", { n: doc.progress.concepts })}`}
      </p>
      {doc.profile && (
        <div className="doc-profile">
          <span className="hint">{t("자료 유형")}</span>
          <Select
            value={doc.profile}
            ariaLabel={t("자료 유형")}
            onChange={(v) => {
              const next = v as DocProfile;
              setDoc({ ...doc, profile: next, profile_source: "user" });
              api.setDocumentProfile(doc.id, next).catch(() => setError(t("자료 유형을 바꾸지 못했습니다.")));
            }}
            options={PROFILES.map((p) => ({ value: p, label: t(PROFILE_LABEL[p]) }))}
          />
          <InfoTip>
            <p>{t(PROFILE_HINT[doc.profile])}</p>
            <p className="hint">{t("처리 전에 바꾸면 이 유형에 맞춰 개념을 고릅니다(준비 중인 규칙은 다음 처리부터 적용).")}</p>
          </InfoTip>
        </div>
      )}
      {doc.doc_profile && <DocBrief brief={doc.doc_profile} />}
      {doc.status === "ready" && (
        <div className="doc-open-actions">
          {onOpenMap ? <button type="button" className="btn" onClick={() => onOpenMap(doc.id)}>{t("학습 지도 보기")}</button>
            : <Link className="btn" href={mapHref(doc.id)}>{t("학습 지도 보기")}</Link>}
          {onOpenSource ? <button type="button" className="btn-secondary" onClick={() => onOpenSource(doc.id, 1)}>{t("원문 보기")}</button>
            : <Link className="btn-secondary" href={readerHref(doc.id, 1)}>{t("원문 보기")}</Link>}
        </div>
      )}
      {!["failed", "cancelled"].includes(doc.status) && <StageSteps doc={doc} />}
      <DocProgress doc={doc} />
      {doc.status === "failed" && doc.error && <p className="error-text">{doc.error}</p>}
      {doc.status === "awaiting_confirmation" && <ConfirmPanel doc={doc} onChanged={load} />}
      {doc.status === "indexing" && (
        <p>
          <button className="btn btn-ghost" onClick={async () => { await api.cancelDocument(doc.id); load(); }}>
            {t("처리 취소")}
          </button>
          <span className="hint"> {t("이미 처리된 부분은 남습니다.")}</span>
        </p>
      )}
      {structure && structure.sections.length > 0 && (
        <details className="card" open={atomics.length === 0}>
          <summary>{t("목차(원문 구조) — {n}개", { n: doc.section_count })}</summary>
          <SectionTree nodes={structure.sections} sourceId={sourceId} onOpenSource={onOpenSource} />
        </details>
      )}
      {doc.status === "ready" && <Candidates sourceId={sourceId} />}
      {doc.status === "ready" && <ReviewSection sourceId={sourceId} skeleton={skeleton} onSkeleton={setSkeleton}
        onOpenSource={(page) => onOpenSource ? onOpenSource(sourceId, page) : router.push(readerHref(sourceId, page))} />}
      <h2>
        {t("원자 문서")} {atomics.length > 0 && `(${atomics.length})`}
      </h2>
      {atomics.length === 0 ? (
        <p className="hint">{t("아직 원자 문서가 없습니다. 처리가 시작되면 청크가 끝나는 대로 여기에 나타납니다.")}</p>
      ) : (
        <AtomicList atomics={atomics} />
      )}
      <p className="doc-danger">
        {confirmDelete ? (
          <>
            <button type="button" className="btn btn-danger" onClick={async () => {
              await api.deleteDocument(doc.id);
              if (onDeleted) onDeleted();
              else router.push("/library");
            }}>{t("지우기 확인")}</button>
            <button type="button" className="btn btn-ghost" onClick={() => setConfirmDelete(false)}>{t("취소")}</button>
            <span className="hint"> {t("원자문서·개념·카드·필기가 함께 지워집니다")}</span>
          </>
        ) : (
          <button type="button" className="btn btn-ghost" onClick={() => setConfirmDelete(true)}>{t("자료 지우기")}</button>
        )}
      </p>
    </>
  );
}

// 추정 비용 내역(core/cost·ingestion._adjust_v2_estimate) — 처리 순서대로, 0원 항목은 빼고 보인다
const COST_PARTS: [string, string][] = [
  ["vision", tk("쪽 이미지 읽기")],
  ["profile", tk("문서 프로필")],
  ["decompose", tk("분해")],
  ["concepts", tk("개념 지도")],
  ["relate", tk("관계")],
  ["cards", tk("카드")],
  ["embed", tk("임베딩")],
];

const LEVEL_LABEL: Record<DocumentBrief["level"], string> = {
  intro: tk("입문"),
  intermediate: tk("중급"),
  advanced: tk("심화"),
};

// 문서 프로필 한 줄 — 분야·수준만 보이고 대상·가르치는 방식·목표·용어는 ⓘ 안에(화면 원칙: 글은 최소)
function DocBrief({ brief }: { brief: DocumentBrief }) {
  const t = useT();
  return (
    <div className="doc-profile">
      <span className="hint">{brief.field} · {t(LEVEL_LABEL[brief.level])}</span>
      <InfoTip label={t("문서 프로필")}>
        <p>{brief.audience}</p>
        <p className="hint">{brief.persona}</p>
        {brief.goals.length > 0 && (
          <>
            <p className="hint">{t("다 배우면")}</p>
            <ul>{brief.goals.map((g) => <li key={g}>{g}</li>)}</ul>
          </>
        )}
        {brief.glossary.length > 0 && (
          <p className="hint">{t("용어")}: {brief.glossary.map((g) => g.term).join(" · ")}</p>
        )}
      </InfoTip>
    </div>
  );
}


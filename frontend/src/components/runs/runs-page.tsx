"use client";

// 실행 기록 — 학습 도우미가 질문 1건에 무엇을 했는지 밖에서 보이게(관찰가능성).
// 상세는 다이어그램의 시퀀스와 같은 순서로 그린다: 입력 → 도구 호출 → 근거 → 검증(통과/탈락) → 출력 + 비용·지연·모델.
// 저장된 기록을 읽기만 한다(LLM 호출 없음). ?run=<id>로 바로 연다(질문칸의 "실행 기록 열기").
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { formatArgs, TOOL_LABEL } from "@/components/agent-trace";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { tk, useI18n, useT } from "@/i18n";
import { api } from "@/lib/api";
import type { AssistantRunDetail, AssistantRunSummary } from "@/lib/types";

export const STOP_REASON: Record<string, string> = {
  done: tk("완료"),
  max_steps: tk("걸음 상한"),
  error: tk("오류"),
  fallback: tk("검색 1회로 대체"),
  cancelled: tk("사용자 중단"),
  deadline: tk("시간 상한"),
  budget: tk("호출 수 상한"),
};

const REJECT_REASON: Record<string, string> = {
  unknown_ref: tk("이번에 찾지 않은 근거를 인용"),
  no_ref: tk("인용 없음"),
  numbers_mismatch: tk("학습 기록과 수치가 다름"),
  weak_support: tk("근거와 내용이 맞지 않음"),
  unknown_source: tk("알 수 없는 출처"),
  no_citation: tk("인용 없음"),
};

// 결과 표시 — 근거 있는 답 / 기권(근거 없음) / 오류. 중단·상한은 부분 답이라 근거 여부를 함께 보인다
function outcome(r: AssistantRunSummary): { label: string; tone: "ok" | "abstain" | "fail" } {
  if (r.stop_reason === "error" && !r.grounded) return { label: tk("오류"), tone: "fail" };
  if (r.grounded) return { label: tk("근거 있는 답"), tone: "ok" };
  return { label: tk("기권 — 근거 없음"), tone: "abstain" };
}

function money(usd: number): string {
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(3)}`;
}

function seconds(ms: number): string {
  return `${(ms / 1000).toFixed(1)}s`;
}

function when(iso: string, locale: string): string {
  return new Date(iso).toLocaleString(locale === "en" ? "en-US" : "ko-KR", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function RunsPage() {
  const t = useT();
  const { locale } = useI18n();
  const [items, setItems] = useState<AssistantRunSummary[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<AssistantRunDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const load = useCallback(async (before: string | null) => {
    try {
      const page = await api.assistantRuns({ limit: 20, before });
      setItems((prev) => (before ? [...prev, ...page.items] : page.items));
      setNext(page.next_before);
      return page.items;
    } catch {
      setError(t("실행 기록을 불러오지 못했습니다."));
      return [];
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    // useSearchParams는 정적 렌더에 Suspense 경계를 요구한다 — 처음 한 번만 읽으면 되니 location에서 직접 읽는다
    const wanted = new URLSearchParams(window.location.search).get("run");
    void load(null).then((first) => setSelected(wanted ?? first[0]?.id ?? null));
  }, [load]);

  useEffect(() => {
    if (!selected) return;
    let alive = true;
    setDetailError(null);
    api.assistantRun(selected)
      .then((d) => alive && setDetail(d))
      .catch(() => alive && setDetailError(t("이 실행 기록을 열지 못했습니다.")));
    const url = new URL(window.location.href);
    url.searchParams.set("run", selected);
    window.history.replaceState(null, "", url);
    return () => { alive = false; };
  }, [selected, t]);

  return (
    <div className="page runs-page">
      <header className="runs-head">
        <h1>
          {t("실행 기록")}{" "}
          <InfoTip>{t("학습 도우미가 질문마다 고른 도구, 찾은 근거, 검증에서 통과·탈락한 문장, 비용과 지연을 그대로 남깁니다. 다시 열어도 모델을 부르지 않습니다.")}</InfoTip>
        </h1>
      </header>
      {error && <p className="error-text">{error}</p>}
      {!loading && !error && items.length === 0 && (
        <div className="card runs-empty">
          <p>{t("아직 기록이 없습니다. 노트북 아래 질문칸에서 질문하면 여기에 쌓입니다.")}</p>
          <Link className="btn-secondary" href="/library?ask=1">{t("질문하러 가기")}</Link>
        </div>
      )}
      {items.length > 0 && (
        <div className="runs-layout">
          <ol className="runs-list" aria-label={t("최근 실행")}>
            {items.map((r) => {
              const o = outcome(r);
              return (
                <li key={r.id}>
                  <button type="button" className={`runs-item${selected === r.id ? " active" : ""}`} onClick={() => setSelected(r.id)} aria-current={selected === r.id}>
                    <span className="runs-item-q">{r.question}</span>
                    <span className="runs-item-meta">
                      <span className={`runs-tag ${o.tone}`}>{t(o.label)}</span>
                      <span>{t("도구 {n}", { n: r.tools })}</span>
                      <span>{seconds(r.latency_ms)}</span>
                      <span>{money(r.cost_usd)}</span>
                    </span>
                    <span className="hint runs-item-time">{when(r.created_at, locale)}</span>
                  </button>
                </li>
              );
            })}
            {next && (
              <li>
                <button type="button" className="btn-ghost runs-more" onClick={() => void load(next)}>{t("더 보기")}</button>
              </li>
            )}
          </ol>
          <section className="runs-detail-wrap" aria-live="polite">
            {detailError && <p className="error-text">{detailError}</p>}
            {detail && detail.id === selected && <RunDetail key={detail.id} run={detail} />}
          </section>
        </div>
      )}
    </div>
  );
}

function RunDetail({ run }: { run: AssistantRunDetail }) {
  const t = useT();
  const o = outcome(run);
  const passed = run.response?.claims ?? [];
  const atoms = run.evidence.filter((e) => e.kind === "atom");
  const tools = run.evidence.filter((e) => e.kind !== "atom");
  return (
    <article className="card runs-detail">
      <ol className="runs-timeline">
        <li className="runs-stage">
          <span className="runs-stage-dot" aria-hidden><Icon name="user" size={14} /></span>
          <div>
            <h2>{t("입력")}</h2>
            <p className="runs-question">{run.question}</p>
          </div>
        </li>

        <li className="runs-stage">
          <span className="runs-stage-dot" aria-hidden><Icon name="sparkle" size={14} /></span>
          <div>
            <h2>{t("도구 호출")} <span className="hint">· {t("{n}걸음 · {c}회", { n: run.steps, c: run.tool_calls.length })}</span></h2>
            {run.tool_calls.length === 0 ? (
              <p className="hint">{t("도구를 부르지 않았습니다.")}</p>
            ) : (
              <ol className="runs-tools">
                {run.tool_calls.map((c, i) => (
                  <li key={i} className={c.ok ? "" : "failed"}>
                    <span className="agent-trace-step">{c.step}</span>
                    <div>
                      <div><strong>{t(TOOL_LABEL[c.tool] ?? c.tool)}</strong> <code>{formatArgs(c.arguments)}</code></div>
                      <div className="hint">
                        {c.ok ? "" : "✗ "}{c.ok ? c.summary : c.error ?? c.summary}
                        <span className="agent-trace-ms"> {c.latency_ms}ms</span>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </li>

        <li className="runs-stage">
          <span className="runs-stage-dot" aria-hidden><Icon name="book" size={14} /></span>
          <div>
            <h2>{t("근거")} <span className="hint">· {t("자료 {a} · 학습 기록 {b}", { a: atoms.length, b: tools.length })}</span></h2>
            {run.evidence.length === 0 ? (
              <p className="hint">{t("찾은 근거가 없습니다.")}</p>
            ) : (
              <ul className="runs-evidence">
                {run.evidence.map((e) => (
                  <li key={e.ref} className={e.cited ? "cited" : ""}>
                    <span className={`qa-ref static${e.kind === "atom" ? "" : " tool"}`}>{e.ref}</span>
                    <span className="runs-evidence-title">{e.kind === "atom" ? e.title : t(TOOL_LABEL[e.tool ?? ""] ?? e.tool ?? "")}</span>
                    {e.kind === "atom" && e.source_id && (
                      <Link
                        className="runs-page-link"
                        href={`/library?doc=${e.source_id}&view=reader${e.page ? `&page=${e.page}` : ""}${e.atom_id ? `&atom=${e.atom_id}` : ""}`}
                        title={e.source_filename ?? undefined}
                      >
                        {e.page ? `p.${e.page}` : t("원문")}
                      </Link>
                    )}
                    {e.cited && <span className="runs-cited">{t("인용됨")}</span>}
                    {e.kind !== "atom" && e.summary && <span className="hint runs-evidence-sum" title={e.summary}>{e.summary}</span>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </li>

        <li className="runs-stage">
          <span className="runs-stage-dot" aria-hidden><Icon name="shield" size={14} /></span>
          <div>
            <h2>{t("검증")} <span className="hint">· {t("통과 {p} · 탈락 {r}", { p: run.claims, r: run.rejected })}</span></h2>
            <ul className="runs-claims">
              {passed.map((c, i) => (
                <li key={`p${i}`} className="pass">
                  <Icon name="check" size={13} />
                  <span>{c.text}</span>
                  {c.support != null && <span className="hint">{t("지지도 {v}", { v: c.support.toFixed(2) })}</span>}
                </li>
              ))}
              {run.rejected_claims.map((c, i) => (
                <li key={`r${i}`} className="reject">
                  <Icon name="x" size={13} />
                  <span>{c.text}</span>
                  <span className="hint">
                    {t(REJECT_REASON[c.reason] ?? c.reason)}
                    {c.support != null && ` · ${t("지지도 {v}", { v: c.support.toFixed(2) })}`}
                  </span>
                </li>
              ))}
              {passed.length === 0 && run.rejected_claims.length === 0 && <li className="hint runs-claims-empty">{t("검증할 문장이 없었습니다.")}</li>}
            </ul>
          </div>
        </li>

        <li className="runs-stage">
          <span className="runs-stage-dot" aria-hidden><Icon name="check" size={14} /></span>
          <div>
            <h2>{t("출력")} <span className={`runs-tag ${o.tone}`}>{t(o.label)}</span></h2>
            {run.answer ? <p className="runs-answer">{run.answer}</p> : <p className="hint">{run.error ?? t("답이 없습니다.")}</p>}
          </div>
        </li>
      </ol>

      <dl className="runs-meta">
        <div><dt>{t("종료 사유")}</dt><dd>{t(STOP_REASON[run.stop_reason] ?? run.stop_reason)}</dd></div>
        <div><dt>{t("지연")}</dt><dd>{seconds(run.latency_ms)}</dd></div>
        <div><dt>{t("LLM 호출")}</dt><dd>{run.llm_calls}</dd></div>
        <div><dt>{t("토큰")}</dt><dd>{(run.prompt_tokens + run.completion_tokens).toLocaleString()}</dd></div>
        <div><dt>{t("비용(추정)")}</dt><dd>{money(run.cost_usd)}</dd></div>
        <div className="wide"><dt>{t("모델")}</dt><dd>{run.models.join(", ") || "—"}</dd></div>
      </dl>
    </article>
  );
}

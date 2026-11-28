"use client";

// 수업 정보(alembic 0026) — 녹음에서 뽑은 과제·시험·공지·교수님 팁·일정 변경. 노트북 왼쪽 칸, 녹음 아래.
// 누르면 그 녹음의 그 시각(마지막 언급), 마우스를 올리면 내용·근거 말, ×로 지우기(잘못 뽑힌 것). 새로고침 = 아직 안 뽑은 녹음에서 뽑기.
// 여러 번 언급된 항목은 ×N을 펼쳐 언급마다 그 녹음 위치로 간다(2026-11-17).
import { useCallback, useEffect, useState } from "react";
import { formatClock } from "@/lib/recorder";
import { Icon, type IconName } from "@/components/icon";
import { tk, useT } from "@/i18n";
import { api, ApiError, isConsentRequired } from "@/lib/api";
import type { CourseItemOut, RecordingOut } from "@/lib/types";

const KIND: Record<string, { icon: IconName; label: string }> = {
  assignment: { icon: "checklist", label: tk("과제") },
  exam: { icon: "book", label: tk("시험") },
  notice: { icon: "inbox", label: tk("공지") },
  tip: { icon: "star", label: tk("교수님 팁") },
  schedule: { icon: "calendar", label: tk("일정 변경") },
};

export function CourseInfoList({ notebookId, recs, refreshKey, onOpen }: {
  notebookId: string;
  recs: RecordingOut[];
  refreshKey: unknown;
  onOpen: (recordingId: string, tMs: number | null) => void;
}) {
  const t = useT();
  const [items, setItems] = useState<CourseItemOut[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);   // 언급 목록을 펼친 항목
  const load = useCallback(() => api.courseItems(notebookId).then(setItems, () => setItems([])), [notebookId]);
  useEffect(() => {
    void load();
  }, [load, refreshKey]);
  const pending = recs.filter((r) => r.status !== "recording" && !r.course_info_at && r.segment_count > 0);

  const extract = async () => {
    setBusy(true);
    setNotice(null);
    try {
      for (const r of pending) await api.extractCourseInfo(r.id);
    } catch (e) {
      setNotice(isConsentRequired(e) ? t("AI 처리 동의가 필요합니다")
        : e instanceof ApiError && e.status === 429 ? t("사용량 한도") : t("만들지 못했어요"));
    } finally {
      setBusy(false);
      void load();
    }
  };

  return (
    <div data-ui>
      <div className="mt-4 mb-1 flex items-center justify-between px-1">
        <span className="text-micro font-semibold text-ink-faint">{t("수업 정보")}</span>
        {pending.length > 0 && (
          <button type="button" onClick={() => void extract()} disabled={busy}
            aria-label={t("녹음에서 수업 정보 뽑기")} title={t("녹음에서 수업 정보 뽑기 ({n})", { n: pending.length })}
            className="grid size-6 place-items-center rounded-md text-ink-faint hover:bg-sunken hover:text-ink">
            <Icon name={busy ? "clock" : "repeat"} size={13} className={busy ? "animate-pulse" : undefined} />
          </button>
        )}
      </div>
      {notice && <p className="px-2 text-micro text-state-weak">{notice}</p>}
      {items.length === 0 && !notice && <p className="px-2 text-meta text-ink-faint">–</p>}
      {items.map((it) => {
        const k = KIND[it.kind] ?? KIND.notice;
        return (
          <div key={it.id}>
          <div className="group flex items-start gap-2 rounded-lg px-2 py-1.5 text-meta hover:bg-sunken">
            <button type="button" onClick={() => it.recording_id && onOpen(it.recording_id, it.t_ms)}
              title={`${t(k.label)} · ${it.detail}\n“${it.quote}”`} className="flex min-w-0 flex-1 items-start gap-2 text-left">
              <Icon name={k.icon} size={14} className="mt-0.5 flex-none text-ink-muted" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-ink">{it.title}</span>
                <span className="block truncate text-micro text-ink-faint">
                  {[it.due_date ?? it.due_text, it.said_on].filter(Boolean).join(" · ")}
                </span>
              </span>
            </button>
            {it.mentions.length > 1 && (
              <button type="button" onClick={() => setOpenId(openId === it.id ? null : it.id)} aria-expanded={openId === it.id}
                title={t("언급 {n}회 — 펼쳐서 언급마다 보기", { n: it.mentions.length })}
                className="flex-none rounded-sm px-1 text-micro text-ink-faint tabular-nums hover:bg-surface hover:text-ink">
                ×{it.mentions.length}
              </button>
            )}
            <button type="button" onClick={() => void api.deleteCourseItem(it.id).then(load)} aria-label={t("지우기")} title={t("지우기")}
              className="grid size-5 flex-none place-items-center rounded-sm text-ink-faint opacity-0 group-hover:opacity-100 hover:text-ink">
              <Icon name="x" size={11} />
            </button>
          </div>
          {openId === it.id && (
            <ol className="mb-1 ml-8 flex flex-col gap-0.5">
              {[...it.mentions].reverse().map((m, i) => (
                <li key={i}>
                  <button type="button" disabled={!m.recording_id} onClick={() => m.recording_id && onOpen(m.recording_id, m.t_ms)}
                    title={m.quote ? `“${m.quote}”` : undefined}
                    className="w-full truncate rounded-sm px-1.5 py-0.5 text-left text-micro text-ink-muted tabular-nums enabled:hover:bg-sunken enabled:hover:text-ink disabled:opacity-60">
                    {[m.said_on, m.t_ms !== null ? formatClock(m.t_ms) : null, m.page ? `p.${m.page}` : null].filter(Boolean).join(" · ") || "–"}
                  </button>
                </li>
              ))}
            </ol>
          )}
          </div>
        );
      })}
    </div>
  );
}

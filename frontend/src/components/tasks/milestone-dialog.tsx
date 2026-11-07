"use client";

// 마일스톤 만들기·고치기 — 시험·마감·일정·목표. 시험 범위 문서를 고르면 학습 보조에 준비도(새·학습 중·익숙함)가 뜬다.
import { useEffect, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { useI18n } from "@/i18n";
import { api } from "@/lib/api";
import type { ISODate } from "@/lib/dates";
import type { Milestone, MilestoneKind, SourceDocumentOut } from "@/lib/types";
import { MILESTONE_KIND_ICON, MILESTONE_KIND_LABEL } from "./shared";

interface Props {
  milestone: Milestone | null; // null = 새로 만들기
  today: ISODate;
  closing?: boolean;
  onSave: (body: Partial<Milestone>) => Promise<void>;
  onDelete?: () => Promise<void>;
  onClose: () => void;
}

const KINDS: MilestoneKind[] = ["exam", "deadline", "event", "goal"];

export function MilestoneDialog({ milestone, today, closing, onSave, onDelete, onClose }: Props) {
  const { t } = useI18n();
  const [title, setTitle] = useState(milestone?.title ?? "");
  const [kind, setKind] = useState<MilestoneKind>(milestone?.kind ?? "event");
  const [date, setDate] = useState(milestone?.date ?? today);
  const [notes, setNotes] = useState(milestone?.notes ?? "");
  const [sources, setSources] = useState<Set<string>>(new Set(milestone?.source_ids ?? []));
  const [docs, setDocs] = useState<SourceDocumentOut[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listDocuments().then((d) => setDocs(d.filter((x) => x.status === "ready")), () => setDocs([]));
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await onSave({ title: title.trim(), kind, date, notes: notes || null, source_ids: [...sources] });
      onClose();
    } catch {
      setError(t("저장하지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  return createPortal(
    <div className={`nb-modal-scrim${closing ? " is-closing" : ""}`} onClick={onClose}>
      <form className="nb-modal ms-dialog" role="dialog" aria-modal="true" aria-label={t("마일스톤")} onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <header className="nb-panel-head">
          <h2>{milestone ? t("마일스톤 고치기") : t("새 마일스톤")}</h2>
          <button type="button" className="icon-btn" aria-label={t("닫기")} onClick={onClose}>
            <Icon name="x" />
          </button>
        </header>
        <div className="ms-fields">
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("이름")} aria-label={t("이름")} autoFocus required />
          <div className="kind-pick" role="radiogroup" aria-label={t("종류")}>
            {KINDS.map((k) => (
              <button key={k} type="button" role="radio" aria-checked={kind === k} className={`kind-opt k-${k}${kind === k ? " on" : ""}`} onClick={() => setKind(k)}>
                <Icon name={MILESTONE_KIND_ICON[k]} size={14} /> {t(MILESTONE_KIND_LABEL[k])}
              </button>
            ))}
          </div>
          <label>
            {t("날짜")}
            <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
          </label>
          <fieldset className="ms-sources">
            <legend>
              {kind === "exam" ? t("시험 범위 문서") : t("관련 문서")}
              <InfoTip>{t("고르면 학습 보조에 준비도가 보입니다")}</InfoTip>
            </legend>
            {docs === null ? (
              <p className="hint">{t("불러오는 중...")}</p>
            ) : docs.length === 0 ? (
              <p className="hint">{t("처리가 끝난 문서가 없습니다.")}</p>
            ) : (
              <div className="ms-source-list">
                {docs.map((d) => (
                  <label key={d.id} className="ms-source">
                    <input
                      type="checkbox"
                      checked={sources.has(d.id)}
                      onChange={() =>
                        setSources((s) => {
                          const n = new Set(s);
                          if (n.has(d.id)) n.delete(d.id);
                          else n.add(d.id);
                          return n;
                        })
                      }
                    />
                    {d.filename.replace(/\.[^.]+$/, "")}
                  </label>
                ))}
              </div>
            )}
          </fieldset>
          <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={3} placeholder={t("메모(장소·준비물 등)")} aria-label={t("메모")} />
          {error && <p className="error-text">{error}</p>}
        </div>
        <footer className="ms-foot">
          {milestone && onDelete && (
            <button type="button" className="chip-btn danger" onClick={() => void onDelete().then(onClose)}>
              <Icon name="trash" size={14} /> {t("삭제(걸린 할 일은 남습니다)")}
            </button>
          )}
          <button type="submit" className="btn" disabled={busy || !title.trim()}>
            {busy ? t("저장 중...") : t("저장")}
          </button>
        </footer>
      </form>
    </div>,
    document.body,
  );
}

"use client";

// 노트북 밖 자료(2026-11-01) — 노트북이 생기기 전에 올린 자료. 새 화면에서는 노트북에만 올리므로 새 사용자에겐 생기지 않는다.
// 옛 서재 대신 이 작은 창에서 노트북으로 옮기거나 지운다(옛 서재는 주소로만 남는다).
import { useState } from "react";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import type { CollectionOut, SourceDocumentOut } from "@/lib/types";

export function LooseDocs({ docs, notebooks, onClose, onChanged }: {
  docs: SourceDocumentOut[]; notebooks: CollectionOut[]; onClose: () => void; onChanged: () => void;
}) {
  const t = useT();
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const act = async (id: string, fn: () => Promise<unknown>) => {
    setBusy(id);
    try {
      await fn();
      onChanged();
    } finally {
      setBusy(null);
      setConfirm(null);
    }
  };
  return (
    <div data-ui className="fixed inset-0 z-50 grid place-items-center bg-ink/20 p-4 backdrop-blur-[2px]" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={t("노트북 밖 자료")} onClick={(e) => e.stopPropagation()}
        className="flex max-h-[80vh] w-full max-w-xl flex-col overflow-hidden rounded-[14px] border border-line bg-surface shadow-[0_12px_40px_rgb(0_0_0/0.15)]">
        <div className="flex items-center gap-2 border-b border-line px-4 py-3">
          <Icon name="inbox" size={16} />
          <span className="text-ui font-semibold">{t("노트북 밖 자료")}</span>
          <button type="button" onClick={onClose} aria-label={t("닫기")} className="ml-auto grid size-8 place-items-center rounded-md text-ink-muted hover:bg-sunken">
            <Icon name="x" size={15} />
          </button>
        </div>
        <ul className="min-h-0 flex-1 overflow-y-auto">
          {docs.map((d) => (
            <li key={d.id} className="flex items-center gap-2 border-b border-line px-4 py-2.5 last:border-b-0">
              <Icon name="file" size={14} />
              <span className="min-w-0 flex-1 truncate text-meta" title={d.filename}>{d.filename}</span>
              <select defaultValue="" disabled={busy === d.id || notebooks.length === 0} aria-label={t("노트북으로 옮기기")}
                onChange={(e) => e.target.value && void act(d.id, () => api.moveDocument(d.id, e.target.value))}
                className="h-8 max-w-40 rounded-md border border-line bg-surface px-2 text-meta">
                <option value="">{t("노트북으로 옮기기")}</option>
                {notebooks.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
              </select>
              {confirm === d.id ? (
                <button type="button" onClick={() => void act(d.id, () => api.deleteDocument(d.id))}
                  className="h-8 rounded-md bg-state-weak/10 px-2.5 text-meta font-semibold text-state-weak">{t("지우기 확인")}</button>
              ) : (
                <button type="button" onClick={() => setConfirm(d.id)} aria-label={t("지우기")} title={t("지우기")}
                  className="grid size-8 place-items-center rounded-md text-ink-faint hover:bg-sunken hover:text-state-weak">
                  <Icon name="trash" size={14} />
                </button>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

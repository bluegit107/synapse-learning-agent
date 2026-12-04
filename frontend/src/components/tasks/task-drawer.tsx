"use client";

// 할 일 상세(오른쪽에서 미끄러져 나오는 판). 제목·메모는 칸을 떠날 때, 선택 항목은 고르는 즉시 저장한다(저장 버튼 없음 — Linear·Things식).
// 항목 이름 앞은 라인 아이콘(2026-10-02 사용자 피드백), 글자는 화면 언어. 닫힐 때도 같은 길로 미끄러져 나간다.
// 세컨드 브레인 연결: 개념(지금 학습 상태가 보인다)·문서·마일스톤.
import Link from "next/link";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { StateBadge } from "@/components/graph/node-inspector";
import { Icon, type IconName } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { Select } from "@/components/select";
import { tk, useI18n } from "@/i18n";
import { api } from "@/lib/api";
import type { CollectionOut, Milestone, Recurrence, SourceDocumentOut, Task, TaskInput } from "@/lib/types";
import { isImportant, STATUS_LABEL, STATUSES } from "./shared";
import { conceptHref } from "@/lib/reader-link";

const RECUR: { value: Recurrence | ""; label: string }[] = [
  { value: "", label: tk("반복 없음") },
  { value: "daily", label: tk("매일") },
  { value: "weekdays", label: tk("평일마다") },
  { value: "weekly", label: tk("매주") },
  { value: "monthly", label: tk("매월") },
];

interface Props {
  task: Task;
  milestones: Milestone[];
  closing?: boolean;
  onChange: (patch: TaskInput) => void;
  onDelete: () => void;
  onClose: () => void;
}

function Field({ icon, label, children }: { icon: IconName; label: string; children: ReactNode }) {
  return (
    <div className="dr-field">
      <span className="dr-label">
        <Icon name={icon} size={15} />
        <span>{label}</span>
      </span>
      <div className="dr-value">{children}</div>
    </div>
  );
}

export function TaskDrawer({ task, milestones, closing, onChange, onDelete, onClose }: Props) {
  const { t, locale } = useI18n();
  const [title, setTitle] = useState(task.title);
  const [notes, setNotes] = useState(task.notes ?? "");
  const [tagText, setTagText] = useState(task.tags.join(" "));
  const [step, setStep] = useState("");
  const [docs, setDocs] = useState<SourceDocumentOut[] | null>(null);
  const [conceptQuery, setConceptQuery] = useState("");
  const [concepts, setConcepts] = useState<{ id: string; label: string }[] | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [courses, setCourses] = useState<CollectionOut[]>([]);   // 과목 = 노트북(0039)
  useEffect(() => {
    api.listCollections().then(setCourses, () => setCourses([]));
  }, []);

  // 다른 할 일을 열면 입력칸을 그 할 일 값으로
  const [shown, setShown] = useState(task.id);
  if (shown !== task.id) {
    setShown(task.id);
    setTitle(task.title);
    setNotes(task.notes ?? "");
    setTagText(task.tags.join(" "));
    setConfirmDelete(false);
  }

  useEffect(() => {
    api.listDocuments().then(setDocs, () => setDocs([]));
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (e.key === "Escape" && tag !== "INPUT" && tag !== "TEXTAREA") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const conceptHits = useMemo(() => {
    const q = conceptQuery.trim().toLowerCase();
    if (!q || !concepts) return [];
    return concepts.filter((c) => c.label.toLowerCase().includes(q)).slice(0, 8);
  }, [conceptQuery, concepts]);

  function loadConcepts() {
    if (concepts === null)
      api.graph({ budget: 2000 }).then(
        (g) => setConcepts(g.nodes.map((n) => ({ id: n.id, label: n.label }))),
        () => setConcepts([]),
      );
  }

  const setChecklist = (list: Task["checklist"]) => onChange({ checklist: list });
  const important = isImportant(task.priority);

  return (
    <aside className={`task-drawer${closing ? " is-closing" : ""}`} aria-label={t("할 일 상세")}>
      <header className="drawer-head">
        <Select
          className="drawer-status"
          value={task.status}
          ariaLabel={t("상태")}
          onChange={(v) => onChange({ status: v as Task["status"] })}
          options={STATUSES.map((s) => ({ value: s, label: t(STATUS_LABEL[s]) }))}
        />
        <button
          type="button"
          className={`cm-opt star${important ? " on" : ""}`}
          aria-pressed={important}
          onClick={() => onChange({ priority: important ? 0 : 3 })}
          title={t("중요")}
        >
          <Icon name="star" filled={important} />
          <span>{t("중요")}</span>
        </button>
        <button type="button" className="icon-btn" aria-label={t("닫기")} onClick={onClose}>
          <Icon name="x" />
        </button>
      </header>

      <div className="drawer-body">
        <textarea
          className="drawer-title"
          value={title}
          rows={2}
          aria-label={t("제목")}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => title.trim() && title.trim() !== task.title && onChange({ title: title.trim() })}
          onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && (e.preventDefault(), (e.target as HTMLTextAreaElement).blur())}
        />

        <div className="drawer-fields">
          <Field icon="calendar" label={t("시작")}>
            <input type="date" value={task.start_date ?? ""} onChange={(e) => onChange({ start_date: e.target.value || null })} lang={locale} />
          </Field>
          <Field icon="flag" label={t("마감")}>
            <div className="drawer-due">
              <input type="date" value={task.due_date ?? ""} onChange={(e) => onChange({ due_date: e.target.value || null })} lang={locale} />
              <input
                type="time"
                value={task.due_time?.slice(0, 5) ?? ""}
                onChange={(e) => onChange({ due_time: e.target.value ? `${e.target.value}:00` : null })}
                aria-label={t("마감 시각")}
              />
            </div>
          </Field>
          <Field icon="repeat" label={t("반복")}>
            <Select
              value={task.recurrence ?? ""}
              ariaLabel={t("반복")}
              onChange={(v) => onChange({ recurrence: (v || null) as Recurrence | null })}
              options={RECUR.map((r) => ({ value: r.value, label: t(r.label) }))}
            />
          </Field>
          {task.recurrence && !task.due_date && (
            <p className="hint dr-note">
              <Icon name="alert" size={13} /> {t("반복하려면 마감일이 필요합니다")}
              <InfoTip>{t("반복하려면 마감일이 필요합니다 — 끝낸 날 기준으로 다음 회차를 만듭니다.")}</InfoTip>
            </p>
          )}
          <Field icon="book" label={t("과목")}>
            <Select
              value={task.collection_id ?? ""}
              ariaLabel={t("과목")}
              onChange={(v) => onChange({ collection_id: v || null })}
              options={[{ value: "", label: t("없음") }, ...courses.map((c) => ({ value: c.id, label: c.name }))]}
            />
          </Field>
          <Field icon="diamond" label={t("마일스톤")}>
            <Select
              value={task.milestone_id ?? ""}
              ariaLabel={t("마일스톤")}
              onChange={(v) => onChange({ milestone_id: v || null })}
              options={[{ value: "", label: t("없음") }, ...milestones.map((m) => ({ value: m.id, label: `${m.title} · ${m.date.slice(5)}` }))]}
            />
          </Field>
          <Field icon="filter" label={t("태그")}>
            <input
              value={tagText}
              placeholder={t("띄어쓰기로 구분")}
              onChange={(e) => setTagText(e.target.value)}
              onBlur={() => {
                const tags = tagText.split(/[\s,]+/).map((g) => g.replace(/^#/, "")).filter(Boolean);
                if (tags.join(" ") !== task.tags.join(" ")) onChange({ tags });
              }}
            />
          </Field>
        </div>

        <section className="drawer-section">
          <h4>
            <Icon name="checklist" size={15} /> {t("체크리스트")}
          </h4>
          <ul className="checklist">
            {task.checklist.map((c, i) => (
              <li key={i}>
                <input
                  type="checkbox"
                  checked={c.done}
                  aria-label={c.text}
                  onChange={() => setChecklist(task.checklist.map((x, j) => (j === i ? { ...x, done: !x.done } : x)))}
                />
                <span className={c.done ? "done" : undefined}>{c.text}</span>
                <button type="button" className="icon-btn sm" aria-label={t("단계 지우기")} onClick={() => setChecklist(task.checklist.filter((_, j) => j !== i))}>
                  <Icon name="x" size={13} />
                </button>
              </li>
            ))}
          </ul>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!step.trim()) return;
              setChecklist([...task.checklist, { text: step.trim(), done: false }]);
              setStep("");
            }}
          >
            <input value={step} onChange={(e) => setStep(e.target.value)} placeholder={t("단계 추가 (Enter)")} aria-label={t("체크리스트 단계 추가")} />
          </form>
        </section>

        <section className="drawer-section">
          <h4>
            <Icon name="link" size={15} /> {t("세컨드 브레인 연결")}
          </h4>
          <Field icon="graph" label={t("개념")}>
            {task.entity ? (
              <span className="link-val">
                <Link href={conceptHref(task.entity.id)}>{task.entity.name}</Link>
                {task.entity.state && <StateBadge state={task.entity.state} />}
                <button type="button" className="icon-btn sm" onClick={() => onChange({ entity_id: null })} aria-label={t("개념 연결 해제")}>
                  <Icon name="x" size={13} />
                </button>
              </span>
            ) : (
              <span className="link-search">
                <input value={conceptQuery} onFocus={loadConcepts} onChange={(e) => setConceptQuery(e.target.value)} placeholder={t("개념 찾기")} aria-label={t("개념 찾기")} />
                {conceptHits.length > 0 && (
                  <ul className="link-hits">
                    {conceptHits.map((c) => (
                      <li key={c.id}>
                        <button
                          type="button"
                          onClick={() => {
                            onChange({ entity_id: c.id });
                            setConceptQuery("");
                          }}
                        >
                          {c.label}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </span>
            )}
          </Field>
          <Field icon="file" label={t("문서")}>
            <Select
              value={task.source?.id ?? ""}
              ariaLabel={t("관련 문서")}
              onChange={(v) => onChange({ source_id: v || null })}
              options={[{ value: "", label: t("없음") }, ...(docs ?? []).map((d) => ({ value: d.id, label: d.filename.replace(/\.[^.]+$/, "") }))]}
            />
          </Field>
        </section>

        <section className="drawer-section">
          <h4>
            <Icon name="note" size={15} /> {t("메모")}
          </h4>
          <textarea
            className="drawer-notes"
            value={notes}
            rows={6}
            placeholder={t("메모")}
            onChange={(e) => setNotes(e.target.value)}
            onBlur={() => notes !== (task.notes ?? "") && onChange({ notes: notes || null })}
          />
        </section>

        <footer className="drawer-foot">
          <span className="hint">
            {t("만든 날 {date}", { date: new Date(task.created_at).toLocaleDateString(locale === "en" ? "en-US" : "ko-KR") })}
          </span>
          {confirmDelete ? (
            <span className="confirm-del">
              <span>{t("정말 지울까요?")}</span>
              <button type="button" className="chip-btn danger" onClick={onDelete}>
                {t("지우기")}
              </button>
              <button type="button" className="chip-btn" onClick={() => setConfirmDelete(false)}>
                {t("취소")}
              </button>
            </span>
          ) : (
            <button type="button" className="chip-btn danger" onClick={() => setConfirmDelete(true)}>
              <Icon name="trash" size={14} /> {t("할 일 삭제")}
            </button>
          )}
        </footer>
      </div>
    </aside>
  );
}

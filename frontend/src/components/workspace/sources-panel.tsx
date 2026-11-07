"use client";

import { Icon } from "@/components/icon";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { DocProgress } from "@/components/doc-progress";
import { UploadForm } from "@/components/upload-form";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import { statusText } from "@/lib/document-status";
import { usePresence } from "@/lib/presence";
import type { CollectionOut, ScopedSessionIn, SourceDocumentOut } from "@/lib/types";

// 서재 왼쪽 "자료" 패널(Gemini 노트북·NotebookLM의 소스 패널 배치). 문서 목록·처리 진행·추가를 한곳에 둔다.
// 체크 = 그래프에 그 문서의 개념만 표시(질문하기는 항상 전체 자료로 답한다 — 백엔드에 문서 한정 검색이 없다).
// 자료 묶음(폴더형): 과목·프로젝트별로 접고 펴며, 묶음 체크 = 그 묶음 문서 전부 그래프에. 자료는 끌어다 묶음에 놓거나 ⋯에서 옮긴다.
const ACTIVE = new Set(["pending", "indexing"]);
const DOC_DRAG = "application/x-synapse-doc";
const COLLAPSED_KEY = "synapse.sources.collapsed";
const NONE = "__none__";   // 미분류 묶음 키

interface Props {
  checked: Set<string> | null; // null = 전부
  onChecked: (next: Set<string> | null) => void;
  onReadyChanged: () => void; // 새로 처리 완료된 문서가 생기면 그래프를 다시 불러온다
  activeDocId: string | null; // 가운데 칸에 열린 문서(지도·원문)
  onOpenDoc: (id: string) => void; // 문서 이름 → 서재에 남은 채 가운데가 그 문서의 학습 지도로
  onQuiz: (body: ScopedSessionIn, label: string) => void; // 자료·묶음 퀴즈 — 카드가 없으면 서재가 알린다
}

function readCollapsed(): Set<string> {
  try {
    return new Set(JSON.parse(localStorage.getItem(COLLAPSED_KEY) ?? "[]") as string[]);
  } catch {
    return new Set();
  }
}

export function SourcesPanel({ checked, onChecked, onReadyChanged, activeDocId, onOpenDoc, onQuiz }: Props) {
  const t = useT();
  const [docs, setDocs] = useState<SourceDocumentOut[] | null>(null);
  const [cols, setCols] = useState<CollectionOut[]>([]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState(false);
  const [selecting, setSelecting] = useState(false);   // 체크 칸은 고르는 동안에만 보인다
  const [renaming, setRenaming] = useState<string | null>(null);
  const [menu, setMenu] = useState<string | null>(null);   // 열린 ⋯ 메뉴(문서 id 또는 "c:"+묶음 id)
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [adding, setAdding] = useState<File[] | null>(null); // null = 창 닫힘, [] = 빈 창
  const [dragOver, setDragOver] = useState(false);
  const modal = usePresence(adding !== null, 200);
  // 닫히는 동안에도 같은 내용(파일)을 보여 준다
  const [lastAdding, setLastAdding] = useState<File[]>([]);
  if (adding !== null && adding !== lastAdding) setLastAdding(adding);
  const readyCount = useRef<number | null>(null); // 처리 완료 문서 수 — 늘어나면 그래프를 다시 불러온다

  const load = useCallback(async () => {
    try {
      const [d, c] = await Promise.all([api.listDocuments(), api.listCollections().catch(() => [] as CollectionOut[])]);
      setDocs(d);
      setCols(c);
      const ready = d.filter((x) => x.status === "ready").length;
      if (readyCount.current !== null && ready > readyCount.current) onReadyChanged();
      readyCount.current = ready;
    } catch {
      setDocs((prev) => prev ?? []);
    }
  }, [onReadyChanged]);

  useEffect(() => {
    void load();
    setCollapsed(readCollapsed());
  }, [load]);
  const anyActive = docs?.some((d) => ACTIVE.has(d.status)) ?? false;
  useEffect(() => {
    if (!anyActive) return;
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [anyActive, load]);

  // Esc로 닫기 — 창 안에 포커스가 없어도(끌어다 놓아 열린 경우)
  useEffect(() => {
    if (adding === null) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setAdding(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [adding]);

  // ⋯ 메뉴는 바깥을 누르거나 Esc로 닫는다
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("click", close);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("keydown", onKey);
    };
  }, [menu]);

  function setChecked(ids: string[], on: boolean) {
    if (!docs) return;
    const all = new Set(docs.filter((d) => d.status === "ready").map((d) => d.id));
    const next = new Set(checked ?? all);
    for (const id of ids) {
      if (on) next.add(id);
      else next.delete(id);
    }
    onChecked(next.size === all.size && [...all].every((id) => next.has(id)) ? null : next);
  }

  function toggleCollapsed(key: string) {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      try {
        localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...next]));
      } catch {
        // 기억하지 못해도 지금 화면은 바뀐다
      }
      return next;
    });
  }

  async function move(docId: string, collectionId: string | null) {
    setMenu(null);
    await api.moveDocument(docId, collectionId).catch(() => undefined);
    await load();
  }

  async function deleteDocument(d: SourceDocumentOut) {
    setMenu(null);
    if (!window.confirm(t("'{name}'을(를) 지울까요? 이 자료의 원자문서·복습 카드·복습 기록과 이 자료에만 있던 개념이 함께 지워지고 되돌릴 수 없습니다.", { name: d.filename }))) return;
    try {
      await api.deleteDocument(d.id);
    } catch (e) {
      window.alert(e instanceof Error ? e.message : String(e));
    }
    if (checked?.has(d.id)) {
      const next = new Set(checked);
      next.delete(d.id);
      onChecked(next);
    }
    await load();
    onReadyChanged();
  }

  async function createCollection(name: string) {
    setCreating(false);
    if (!name.trim()) return;
    await api.createCollection(name.trim()).catch(() => undefined);
    await load();
  }

  async function renameCollection(id: string, name: string) {
    setRenaming(null);
    if (!name.trim()) return;
    await api.updateCollection(id, { name: name.trim() }).catch(() => undefined);
    await load();
  }

  async function deleteCollection(c: CollectionOut) {
    setMenu(null);
    if (!window.confirm(t("'{name}' 묶음을 지울까요? 자료는 지워지지 않고 미분류로 옮겨집니다.", { name: c.name }))) return;
    await api.deleteCollection(c.id).catch(() => undefined);
    await load();
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragOver(false);
    if (e.dataTransfer.types.includes(DOC_DRAG)) return; // 자료 옮기기는 묶음 머리가 받는다
    if (adding !== null) return; // 창이 열려 있으면 창의 영역이 받는다
    if (e.dataTransfer.files.length) setAdding([...e.dataTransfer.files]);
  }

  // 묶음 머리 = 자료를 끌어다 놓는 곳
  const dropProps = (key: string, collectionId: string | null) => ({
    onDragOver: (e: DragEvent) => {
      if (!e.dataTransfer.types.includes(DOC_DRAG)) return;
      e.preventDefault();
      e.stopPropagation();
      setDropTarget(key);
    },
    onDragLeave: () => setDropTarget((k) => (k === key ? null : k)),
    onDrop: (e: DragEvent) => {
      const id = e.dataTransfer.getData(DOC_DRAG);
      if (!id) return;
      e.preventDefault();
      e.stopPropagation();
      setDropTarget(null);
      void move(id, collectionId);
    },
  });

  const readyDocs = docs?.filter((d) => d.status === "ready") ?? [];
  const isChecked = (d: SourceDocumentOut) => d.status === "ready" && (checked === null || checked.has(d.id));

  function docRow(d: SourceDocumentOut) {
    return (
      <li
        key={d.id}
        className={`nb-source ${d.status}${activeDocId === d.id ? " active" : ""}${d.status === "ready" && !isChecked(d) ? " off" : ""}`}
        draggable={cols.length > 0}
        onContextMenu={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setMenu(d.id);
        }}
        onDragStart={(e) => {
          e.dataTransfer.setData(DOC_DRAG, d.id);
          e.dataTransfer.effectAllowed = "move";
        }}
      >
        <input
          type="checkbox"
          aria-label={t("{name} 그래프에 표시", { name: d.filename })}
          disabled={d.status !== "ready"}
          checked={isChecked(d)}
          onChange={() => setChecked([d.id], !isChecked(d))}
        />
        <div className="nb-source-body">
          <div className="nb-source-row">
            {d.status === "ready" ? (
              <button type="button" className="nb-source-name" title={t("학습 지도 열기")} onClick={() => onOpenDoc(d.id)} aria-current={activeDocId === d.id}>
                <Icon name="file" size={15} />
                <span>{d.filename.replace(/\.[^.]+$/, "")}</span>
              </button>
            ) : (
              <Link href={`/documents/${d.id}`} className="nb-source-name" title={d.filename}>
                <Icon name="file" size={15} />
                <span>{d.filename.replace(/\.[^.]+$/, "")}</span>
              </Link>
            )}
            <span className="cm-menu">
              <button
                type="button"
                className="icon-btn sm nb-source-manage"
                aria-label={t("{name} 메뉴", { name: d.filename })}
                aria-expanded={menu === d.id}
                onClick={(e) => {
                  e.stopPropagation();
                  setMenu(menu === d.id ? null : d.id);
                }}
              >
                <Icon name="more" size={14} />
              </button>
              {menu === d.id && (
                <span className="cm-pop nb-menu" role="menu" onClick={(e) => e.stopPropagation()}>
                  {d.status === "ready" && (
                    <button type="button" role="menuitem" onClick={() => { setMenu(null); onQuiz({ source_id: d.id, limit: 30 }, d.filename.replace(/\.[^.]+$/, "")); }}>
                      <span><Icon name="play" size={13} /> {t("이 자료 퀴즈")}</span>
                    </button>
                  )}
                  <Link href={`/documents/${d.id}`} role="menuitem" className="nb-menu-item">
                    <Icon name="file" size={14} /> {t("관리(목차·원자문서·처리 상태)")}
                  </Link>
                  {cols.length > 0 && <span className="nb-menu-label">{t("묶음으로 옮기기")}</span>}
                  {cols.map((c) => (
                    <button key={c.id} type="button" role="menuitem" className={d.collection_id === c.id ? "on" : undefined}
                      onClick={() => void move(d.id, c.id)}>
                      <span><Icon name="folder" size={13} /> {c.name}</span>
                      {d.collection_id === c.id && <Icon name="check" size={13} />}
                    </button>
                  ))}
                  {cols.length > 0 && (
                    <button type="button" role="menuitem" className={!d.collection_id ? "on" : undefined} onClick={() => void move(d.id, null)}>
                      <span><Icon name="folder" size={13} /> {t("미분류")}</span>
                      {!d.collection_id && <Icon name="check" size={13} />}
                    </button>
                  )}
                  {!ACTIVE.has(d.status) && (
                    <button type="button" role="menuitem" className="danger nb-menu-sep" onClick={() => void deleteDocument(d)}>
                      <span><Icon name="trash" size={13} /> {t("자료 지우기")}</span>
                    </button>
                  )}
                </span>
              )}
            </span>
          </div>
          {d.status === "awaiting_confirmation" ? (
            <Link href={`/documents/${d.id}`} className="nb-source-cta">
              {t("확인 필요 — 예상 비용 보고 계속하기")} →
            </Link>
          ) : ACTIVE.has(d.status) ? (
            <DocProgress doc={d} compact />
          ) : (
            <span className="hint">
              {d.status === "ready"
                ? t("개념 {concepts} · 원자문서 {atomics}", { concepts: d.progress.concepts, atomics: d.atomic_count })
                : statusText(d, t)}
            </span>
          )}
        </div>
      </li>
    );
  }

  function group(key: string, title: ReactNode, items: SourceDocumentOut[], collection: CollectionOut | null) {
    const open = !collapsed.has(key);
    const ready = items.filter((d) => d.status === "ready");
    const on = ready.filter(isChecked).length;
    const menuKey = collection ? `c:${collection.id}` : "";
    return (
      <li key={key} className={`nb-group${dropTarget === key ? " drop" : ""}`}>
        <div className="nb-group-head" {...dropProps(key, collection?.id ?? null)}
          onContextMenu={(e) => {
            if (!collection) return;
            e.preventDefault();
            setMenu(menuKey);
          }}>
          <button type="button" className="nb-group-toggle" aria-expanded={open} onClick={() => toggleCollapsed(key)}
            aria-label={open ? t("접기") : t("펴기")}>
            <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />
          </button>
          <input
            type="checkbox"
            aria-label={t("묶음 전체를 그래프에 표시")}
            disabled={ready.length === 0}
            checked={ready.length > 0 && on === ready.length}
            ref={(el) => {
              if (el) el.indeterminate = on > 0 && on < ready.length;
            }}
            onChange={() => setChecked(ready.map((d) => d.id), on < ready.length)}
          />
          {renaming === collection?.id && collection ? (
            <form className="nb-group-form" onSubmit={(e) => {
              e.preventDefault();
              void renameCollection(collection.id, new FormData(e.currentTarget).get("name") as string);
            }}>
              <input name="name" defaultValue={collection.name} autoFocus maxLength={80} onBlur={(e) => void renameCollection(collection.id, e.currentTarget.value)} />
            </form>
          ) : (
            <button type="button" className="nb-group-name" onClick={() => toggleCollapsed(key)}>{title}</button>
          )}
          <span className="hint nb-group-count">{items.length}</span>
          {!collection && <span className="nb-group-menu-slot" aria-hidden />}
          {collection && (
            <span className="cm-menu">
              <button type="button" className="icon-btn sm" aria-label={t("{name} 메뉴", { name: collection.name })} aria-expanded={menu === menuKey}
                onClick={(e) => {
                  e.stopPropagation();
                  setMenu(menu === menuKey ? null : menuKey);
                }}>
                <Icon name="more" size={14} />
              </button>
              {menu === menuKey && (
                <span className="cm-pop nb-menu" role="menu" onClick={(e) => e.stopPropagation()}>
                  <button type="button" role="menuitem" onClick={() => { setMenu(null); onQuiz({ collection_id: collection.id, limit: 30 }, collection.name); }}>
                    <span><Icon name="play" size={13} /> {t("묶음 퀴즈")}</span>
                  </button>
                  <button type="button" role="menuitem" onClick={() => { setMenu(null); setRenaming(collection.id); }}>
                    <span><Icon name="pencil" size={13} /> {t("이름 바꾸기")}</span>
                  </button>
                  <button type="button" role="menuitem" className="danger" onClick={() => void deleteCollection(collection)}>
                    <span><Icon name="trash" size={13} /> {t("묶음 지우기")}</span>
                  </button>
                </span>
              )}
            </span>
          )}
        </div>
        {open && (items.length > 0
          ? <ul className="nb-source-list nested">{items.map(docRow)}</ul>
          : <p className="hint nb-group-empty">{t("자료를 여기로 끌어다 놓으세요")}</p>)}
      </li>
    );
  }

  return (
    <section
      className={`nb-panel nb-sources${dragOver ? " drag" : ""}${selecting ? " selecting" : ""}`}
      aria-label={t("자료")}
      onDragOver={(e) => {
        e.preventDefault();
        if (!e.dataTransfer.types.includes(DOC_DRAG)) setDragOver(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(false);
      }}
      onDrop={onDrop}
    >
      <header className="nb-panel-head">
        <h2>{t("자료")}</h2>
        <span className="nb-head-actions">
          {readyDocs.length > 1 && (
            <button type="button" className={`icon-btn sm nb-select-toggle${checked !== null ? " filtered" : ""}`} aria-pressed={selecting}
              onClick={() => setSelecting((v) => !v)} aria-label={t("그래프에 표시할 자료 고르기")} title={t("그래프에 표시할 자료 고르기")}>
              <Icon name="filter" size={15} />
              {checked !== null && <span className="nb-select-count">{checked.size}/{readyDocs.length}</span>}
            </button>
          )}
          <button type="button" className="icon-btn sm" onClick={() => setCreating(true)} aria-label={t("묶음 만들기")} title={t("묶음 만들기")}>
            <Icon name="folder" size={15} />
          </button>
          <button type="button" className="btn-secondary nb-add" onClick={() => setAdding([])}>
            + {t("추가")}
          </button>
        </span>
      </header>

      {creating && (
        <form className="nb-group-form nb-pad" onSubmit={(e) => {
          e.preventDefault();
          void createCollection(new FormData(e.currentTarget).get("name") as string);
        }}>
          <input name="name" autoFocus maxLength={80} placeholder={t("묶음 이름 — 예: 운영체제")} onBlur={(e) => void createCollection(e.currentTarget.value)}
            onKeyDown={(e) => e.key === "Escape" && setCreating(false)} />
        </form>
      )}

      {docs === null ? (
        <p className="hint nb-pad">{t("불러오는 중...")}</p>
      ) : docs.length === 0 ? (
        <button type="button" className="nb-empty-add" onClick={() => setAdding([])}>
          <span className="dropzone-icon" aria-hidden><Icon name="upload" size={22} /></span>
          <strong>{t("첫 자료를 추가하세요")}</strong>
          <span className="hint">{t("강의 노트·교재 PDF를 올리면 개념 지도와 복습 카드가 만들어집니다")}</span>
        </button>
      ) : (
        <>
          {selecting && readyDocs.length > 1 && (
            <label className="nb-check-all">
              <input
                type="checkbox"
                checked={checked === null}
                ref={(el) => {
                  if (el) el.indeterminate = checked !== null && checked.size > 0;
                }}
                onChange={() => onChecked(checked === null ? new Set() : null)}
              />
              {t("모든 자료를 그래프에 표시")}
            </label>
          )}
          {cols.length === 0 ? (
            <ul className="nb-source-list">{docs.map(docRow)}</ul>
          ) : (
            <ul className="nb-source-list nb-groups">
              {cols.map((c) => group(c.id, <><Icon name="folder" size={15} /> {c.name}</>, docs.filter((d) => d.collection_id === c.id), c))}
              {group(NONE, <><Icon name="folder" size={15} /> {t("미분류")}</>, docs.filter((d) => !d.collection_id || !cols.some((c) => c.id === d.collection_id)), null)}
            </ul>
          )}
        </>
      )}
      {dragOver && <div className="nb-drop-hint" aria-hidden>{t("여기에 놓으면 자료로 추가됩니다")}</div>}

      {/* 창은 body로 띄운다 — 패널의 등장 애니메이션(transform) 안에서는 position: fixed가 패널 기준이 되어 창이 패널 안에 갇혔다 */}
      {modal.mounted &&
        createPortal(
        <div className={`nb-modal-scrim${modal.closing ? " is-closing" : ""}`} onClick={() => setAdding(null)}>
          <div
            className="nb-modal"
            role="dialog"
            aria-modal="true"
            aria-label={t("자료 추가")}
            onClick={(e) => e.stopPropagation()}
          >
            <header className="nb-panel-head">
              <h2>{t("자료 추가")}</h2>
              <button type="button" className="btn-ghost" aria-label={t("닫기")} onClick={() => setAdding(null)}>
                <Icon name="x" />
              </button>
            </header>
            <UploadForm navigateOnSingle={false} onUploaded={load} initialFiles={adding ?? lastAdding} />
          </div>
        </div>,
          document.body,
        )}
    </section>
  );
}

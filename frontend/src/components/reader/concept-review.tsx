"use client";

// 개념 검수 — 모델이 뽑은 골격 개념을 사람이 직접 다듬는다(HITL).
//   이름 고치기 · 설명 고치기 · 빼기/되살리기 · 다른 묶음으로 옮기기 · 확인함 · 개념 더하기(문서에 이름이 있어야 한다).
// 고칠 때마다 서버가 지도·그래프를 다시 반영한다. 머리의 채택률 = 자동 개념 중 그대로 둔 비율(성공 기준).
// 뺀 개념은 줄에 남겨 되살릴 수 있고, 빼자마자 아래에 "되돌리기"가 잠깐 뜬다. 카드·복습 기록은 지우지 않는다.
//   "추가 후보"는 처리 때 모아 둔 후보 집계로 순위만 매긴 목록이다(LLM 0) — 누를 때만 개념이 된다.
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { Select } from "@/components/select";
import { tk, useT } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { usePresence } from "@/lib/presence";
import type { ConceptReviewEdit, ConceptReviewOut, ConceptSuggestionOut, ReviewChange, ReviewConceptOut } from "@/lib/types";

const CHANGE_LABEL: Record<ReviewChange, string> = {
  added: tk("추가함"),   // "추가"는 공용 단추(Add)와 같은 키라 영어에서 "+ Added"가 됐다(디자인 검토 2026-10-14)
  removed: tk("뺌"),
  renamed: tk("이름 고침"),
  edited: tk("설명 고침"),
  moved: tk("옮김"),
};
const DEF_SOURCE: Record<ReviewConceptOut["definition_source"], string> = {
  user: tk("내 설명"),
  model: tk("검증된 정의"),
  atom: tk("원문 문장"),
  none: tk("설명 없음"),
};
const UNDO_MS = 6000;

interface Props {
  sourceId: string;
  selectedId: string | null;
  onPickConcept: (id: string) => void;
  onOpenSource: (page: number, anchor?: string | null) => void;
  onChanged: () => void; // 지도(학습 순서) 다시 받기
}

export function ConceptReview({ sourceId, selectedId, onPickConcept, onOpenSource, onChanged }: Props) {
  const t = useT();
  const [data, setData] = useState<ConceptReviewOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null); // 지금 고치는 개념 cid(또는 "add-<묶음>")
  const [undo, setUndo] = useState<{ cid: string; name: string } | null>(null);
  const undoBar = usePresence(undo !== null, 200);
  const [lastUndo, setLastUndo] = useState<{ cid: string; name: string } | null>(null); // 닫히는 동안에도 글자를 보이게
  if (undo && undo !== lastUndo) setLastUndo(undo);
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const [suggestions, setSuggestions] = useState<ConceptSuggestionOut[] | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(() => new Set()); // 이번 화면에서만 숨긴 후보(저장하지 않는다)

  const loadSuggestions = (id: string, isCancelled: () => boolean = () => false) =>
    api.conceptSuggestions(id).then(
      (list) => !isCancelled() && setSuggestions(list),
      () => !isCancelled() && setSuggestions([]), // 후보는 보조 기능 — 못 받아도 검수는 그대로
    );

  useEffect(() => {
    let cancelled = false;
    setSuggestions(null);
    setHidden(new Set());
    loadSuggestions(sourceId, () => cancelled);
    return () => {
      cancelled = true;
    };
  }, [sourceId]);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError(null);
    api.conceptReview(sourceId).then(
      (d) => !cancelled && setData(d),
      (e) =>
        !cancelled &&
        setError(e instanceof ApiError && e.status === 409 ? tRef.current(tk("학습 골격이 있는 개념 지도에서만 검수할 수 있습니다.")) : tRef.current(tk("검수 목록을 불러오지 못했습니다."))),
    );
    return () => {
      cancelled = true;
    };
  }, [sourceId]);

  useEffect(() => {
    if (!undo) return;
    const id = setTimeout(() => setUndo(null), UNDO_MS);
    return () => clearTimeout(id);
  }, [undo]);

  const failMessage = (e: unknown, adding = false) => {
    if (e instanceof ApiError && e.status === 409) return t("같은 이름의 개념이 이미 있습니다.");
    if (adding && e instanceof ApiError && e.status === 422) return t("이 자료에서 그 이름을 찾지 못했습니다 — 원문에 나오는 표기로 적어 주세요.");
    return t("고치지 못했습니다. 잠시 뒤 다시 해 주세요.");
  };

  const run = async (key: string, call: () => Promise<ConceptReviewOut>, adding = false): Promise<boolean> => {
    setBusy(key);
    setNotice(null);
    try {
      setData(await call());
      onChanged();
      loadSuggestions(sourceId); // 이름을 고치거나 빼면 후보에서 빠지는 것도 바뀐다
      return true;
    } catch (e) {
      setNotice(failMessage(e, adding));
      return false;
    } finally {
      setBusy(null);
    }
  };

  const edit = (c: ReviewConceptOut, body: ConceptReviewEdit) =>
    run(c.cid, () => api.editConcept(sourceId, c.cid, body)).then((ok) => {
      if (ok && body.action === "remove") setUndo({ cid: c.cid, name: c.name });
      if (ok && body.action === "restore" && undo?.cid === c.cid) setUndo(null);
      return ok;
    });

  if (error) return <p className="hint nb-pad">{error}</p>;
  if (!data) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;
  const s = data.stats;
  const pct = s.adoption === null ? null : Math.round(s.adoption * 100);
  const topicOptions = data.topics.map((tp) => ({ value: String(tp.index), label: `${tp.index + 1}. ${tp.title}` }));

  return (
    <div className="cr">
      <div className="cr-head">
        <div className="cr-rate">
          <span className="cr-rate-main">
            {t("자동 추출 {n}개 중 그대로 둔 것 {m}개", { n: s.total_auto, m: s.kept })}
            {pct !== null && <span className="cr-pct">{t("채택률 {p}%", { p: pct })}</span>}
          </span>
          <InfoTip>
            <p>{t("모델이 뽑은 개념을 직접 고칩니다. 고칠 때마다 학습 지도와 그래프가 바로 바뀝니다.")}</p>
            <p>{t("채택률 = 자동으로 뽑힌 개념 중 빼지도, 이름·설명을 고치지도, 옮기지도 않은 비율입니다. '확인함'은 바꾼 것이 아닙니다.")}</p>
            <p className="hint">{t("개념을 빼도 카드와 복습 기록은 지우지 않습니다 — 지도와 그래프에서만 빠집니다.")}</p>
          </InfoTip>
        </div>
        <div className="cr-tally">
          <span>{t("확인 {n}/{total}", { n: s.reviewed, total: s.total_auto })}</span>
          {s.renamed > 0 && <span>{t("이름 고침 {n}", { n: s.renamed })}</span>}
          {s.edited > 0 && <span>{t("설명 고침 {n}", { n: s.edited })}</span>}
          {s.moved > 0 && <span>{t("옮김 {n}", { n: s.moved })}</span>}
          {s.removed > 0 && <span>{t("뺌 {n}", { n: s.removed })}</span>}
          {s.added > 0 && <span>{t("추가 {n}", { n: s.added })}</span>}
        </div>
      </div>
      {notice && (
        <p className="error-text cr-notice" role="alert">
          {notice}
        </p>
      )}
      <Suggestions
        items={(suggestions ?? []).filter((x) => !hidden.has(x.name))}
        loading={suggestions === null}
        busyKey={busy}
        onAdd={(x) => run(`sug-${x.name}`, () => api.addConcept(sourceId, { name: x.name, topic: x.topic }), true)}
        onHide={(x) => setHidden((prev) => new Set(prev).add(x.name))}
        onOpenSource={onOpenSource}
      />
      {data.topics.map((tp) => (
        <section key={tp.index} className="cr-topic">
          <h3>
            <span className="lm-step">{tp.index + 1}</span>
            <span className="cr-topic-title">{tp.title}</span>
            <span className="hint">{t("개념 {n}", { n: tp.concepts.filter((c) => !c.removed).length })}</span>
          </h3>
          <ul>
            {tp.concepts.map((c) => (
              <ConceptRow
                key={c.cid}
                c={c}
                topicIndex={tp.index}
                topicOptions={topicOptions}
                busy={busy === c.cid}
                selected={!!c.entity_id && c.entity_id === selectedId}
                onPick={() => c.entity_id && onPickConcept(c.entity_id)}
                onOpenSource={onOpenSource}
                onEdit={(body) => edit(c, body)}
              />
            ))}
          </ul>
          <AddConcept busy={busy === `add-${tp.index}`} onAdd={(name, definition) => run(`add-${tp.index}`, () => api.addConcept(sourceId, { name, definition: definition || undefined, topic: tp.index }), true)} />
        </section>
      ))}
      {undoBar.mounted && lastUndo && (
        <div className={`cr-undo${undoBar.closing ? " is-closing" : ""}`} role="status">
          <span>{t("'{name}'을(를) 뺐습니다.", { name: lastUndo.name })}</span>
          <button
            type="button"
            className="chip-btn"
            disabled={busy !== null}
            onClick={() => {
              const target = data.topics.flatMap((tp) => tp.concepts).find((x) => x.cid === lastUndo.cid);
              if (target) edit(target, { action: "restore" });
            }}
          >
            <Icon name="repeat" size={13} /> {t("되돌리기")}
          </button>
        </div>
      )}
    </div>
  );
}

type Editing = "name" | "definition" | null;

function ConceptRow({
  c,
  topicIndex,
  topicOptions,
  busy,
  selected,
  onPick,
  onOpenSource,
  onEdit,
}: {
  c: ReviewConceptOut;
  topicIndex: number;
  topicOptions: { value: string; label: string }[];
  busy: boolean;
  selected: boolean;
  onPick: () => void;
  onOpenSource: (page: number, anchor?: string | null) => void;
  onEdit: (body: ConceptReviewEdit) => Promise<boolean>;
}) {
  const t = useT();
  const [editing, setEditing] = useState<Editing>(null);
  const [lastEditing, setLastEditing] = useState<Editing>(null); // 닫히는 동안에도 같은 칸을 그린다
  if (editing && editing !== lastEditing) setLastEditing(editing);
  const panel = usePresence(editing !== null, 180);
  const [value, setValue] = useState("");

  const open = (what: Exclude<Editing, null>) => {
    setValue(what === "name" ? c.name : c.definition_source === "user" ? (c.definition ?? "") : "");
    setEditing((cur) => (cur === what ? null : what));
  };
  const save = async () => {
    const body: ConceptReviewEdit =
      lastEditing === "name" ? { action: "rename", name: value.trim() } : { action: "define", definition: value.trim() };
    if (lastEditing === "name" && (!body.name || body.name === c.name)) {
      setEditing(null);
      return;
    }
    if (await onEdit(body)) setEditing(null);
  };
  const keys = (e: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if (e.key === "Escape") setEditing(null);
    if (e.key === "Enter" && (lastEditing === "name" || e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      save();
    }
  };

  const cls = ["cr-row", c.removed && "removed", c.confirmed && !c.removed && "confirmed", selected && "on", busy && "busy"].filter(Boolean).join(" ");
  return (
    <li className={cls}>
      <div className="cr-main">
        <button type="button" className="cr-name" onClick={onPick} disabled={!c.entity_id} title={c.removed ? t("뺀 개념") : t("오른쪽에 개념 보기")}>
          {c.confirmed && !c.removed && <Icon name="check" size={13} className="cr-ok" />}
          <span>{c.name}</span>
        </button>
        {c.original_name && <span className="cr-orig">{t("원래: {name}", { name: c.original_name })}</span>}
        {c.changes.map((ch) => (
          <span key={ch} className={`cr-badge cr-badge-${ch}`}>
            {t(CHANGE_LABEL[ch])}
          </span>
        ))}
        {c.page && (
          <button type="button" className="lm-page" onClick={() => onOpenSource(c.page!)} title={t("원문 {n}쪽 보기", { n: c.page })}>
            p.{c.page}
          </button>
        )}
        <span className="cr-actions">
          {c.removed ? (
            <button type="button" className="chip-btn" disabled={busy} onClick={() => onEdit({ action: "restore" })}>
              <Icon name="repeat" size={13} /> {t("되살리기")}
            </button>
          ) : (
            <>
              <button
                type="button"
                className={`icon-btn sm${c.confirmed ? " on" : ""}`}
                disabled={busy}
                aria-pressed={c.confirmed}
                title={c.confirmed ? t("확인 취소") : t("확인함 — 그대로 둬도 된다")}
                aria-label={c.confirmed ? t("확인 취소") : t("확인함")}
                onClick={() => onEdit({ action: c.confirmed ? "unconfirm" : "confirm" })}
              >
                <Icon name="check" size={14} />
              </button>
              <button type="button" className={`icon-btn sm${editing === "name" ? " on" : ""}`} disabled={busy} title={t("이름 고치기")} aria-label={t("이름 고치기")} onClick={() => open("name")}>
                <Icon name="pencil" size={14} />
              </button>
              <button type="button" className={`icon-btn sm${editing === "definition" ? " on" : ""}`} disabled={busy} title={t("설명 고치기")} aria-label={t("설명 고치기")} onClick={() => open("definition")}>
                <Icon name="note" size={14} />
              </button>
              {topicOptions.length > 1 && (
                <Select
                  className="cr-move"
                  value={String(topicIndex)}
                  ariaLabel={t("다른 묶음으로 옮기기")}
                  onChange={(v) => Number(v) !== topicIndex && onEdit({ action: "move", topic: Number(v) })}
                  options={topicOptions}
                />
              )}
              <button type="button" className="icon-btn sm cr-remove" disabled={busy} title={t("빼기")} aria-label={t("빼기")} onClick={() => onEdit({ action: "remove" })}>
                <Icon name="trash" size={14} />
              </button>
            </>
          )}
        </span>
      </div>
      {c.definition && !c.removed && (
        <p className="cr-def">
          <span className={`cr-src cr-src-${c.definition_source}`}>{t(DEF_SOURCE[c.definition_source])}</span>
          {c.definition}
        </p>
      )}
      {panel.mounted && lastEditing && (
        <div className={`cr-edit${panel.closing ? " is-closing" : ""}`}>
          {lastEditing === "name" ? (
            <input
              autoFocus
              value={value}
              maxLength={200}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={keys}
              aria-label={t("새 이름")}
            />
          ) : (
            <textarea
              autoFocus
              rows={3}
              value={value}
              maxLength={1000}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={keys}
              placeholder={t("이 개념을 내 말로 설명해 보세요. 비워 두고 저장하면 원래 설명으로 돌아갑니다.")}
              aria-label={t("내 설명")}
            />
          )}
          <div className="cr-edit-btns">
            <button type="button" className="btn-ghost" onClick={() => setEditing(null)}>
              {t("취소")}
            </button>
            <button type="button" className="btn" disabled={busy} onClick={save}>
              {t("저장")}
            </button>
          </div>
        </div>
      )}
    </li>
  );
}

function AddConcept({ busy, onAdd }: { busy: boolean; onAdd: (name: string, definition: string) => Promise<boolean> }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const form = usePresence(open, 180);
  const [name, setName] = useState("");
  const submit = async () => {
    if (!name.trim()) return;
    if (await onAdd(name.trim(), "")) {
      setName("");
      setOpen(false);
    }
  };
  return (
    <div className="cr-add">
      {!open && (
        <button type="button" className="chip-btn" onClick={() => setOpen(true)}>
          <Icon name="plus" size={13} /> {t("개념 더하기")}
        </button>
      )}
      {form.mounted && (
        <div className={`cr-edit${form.closing ? " is-closing" : ""}`}>
          <input
            autoFocus
            value={name}
            maxLength={200}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submit();
              if (e.key === "Escape") setOpen(false);
            }}
            placeholder={t("원문에 나오는 이름 그대로 (예: zombie process)")}
            aria-label={t("더할 개념 이름")}
          />
          <div className="cr-edit-btns">
            <button type="button" className="btn-ghost" onClick={() => setOpen(false)}>
              {t("취소")}
            </button>
            <button type="button" className="btn" disabled={busy || !name.trim()} onClick={submit}>
              {t("더하기")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Suggestions({
  items,
  loading,
  busyKey,
  onAdd,
  onHide,
  onOpenSource,
}: {
  items: ConceptSuggestionOut[];
  loading: boolean;
  busyKey: string | null;
  onAdd: (x: ConceptSuggestionOut) => Promise<boolean>;
  onHide: (x: ConceptSuggestionOut) => void;
  onOpenSource: (page: number, anchor?: string | null) => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const list = usePresence(open, 200);
  if (!loading && items.length === 0) return null;
  return (
    <section className="cr-sug">
      <div className="cr-sug-head">
        <button type="button" className="cr-sug-toggle" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <Icon name="sparkle" size={14} />
          <span>{t("추가 후보")}</span>
          <span className="cr-sug-n">{loading ? "…" : items.length}</span>
          <Icon name="chevron-down" size={14} className={`cr-sug-chev${open ? " open" : ""}`} />
        </button>
        <InfoTip>
          <p>{t("처리할 때 모아 둔 후보 가운데 아직 개념이 아닌 것을 자주 나오는 순서로 보여줍니다. 모델을 다시 부르지 않습니다.")}</p>
          <p className="hint">{t("이미 있는 개념·뺀 개념·이름만 다른 것·일반어는 뺐습니다. '추가'를 눌러야 개념이 됩니다.")}</p>
        </InfoTip>
      </div>
      {list.mounted && (
        <ul className={`cr-sug-list${list.closing ? " is-closing" : ""}`}>
          {items.map((x) => {
            const busy = busyKey === `sug-${x.name}`;
            return (
              <li key={x.name} className={`cr-sug-row${busy ? " busy" : ""}`} title={x.reason}>
                <span className="cr-sug-name">{x.name}</span>
                {x.in_heading && <span className="cr-badge">{t("제목에 나옴")}</span>}
                <span className="cr-sug-meta">{t("원자문서 {n}개", { n: x.atom_count })}</span>
                <span className="cr-sug-topic">→ {x.topic + 1}. {x.topic_title}</span>
                {x.page && (
                  <button type="button" className="lm-page" onClick={() => onOpenSource(x.page!)} title={t("원문 {n}쪽 보기", { n: x.page })}>
                    p.{x.page}
                  </button>
                )}
                <span className="cr-actions">
                  <button type="button" className="chip-btn" disabled={busyKey !== null} onClick={() => onAdd(x)}>
                    <Icon name="plus" size={13} /> {t("개념으로 추가")}
                  </button>
                  <button type="button" className="icon-btn sm" disabled={busy} title={t("숨기기")} aria-label={t("숨기기")} onClick={() => onHide(x)}>
                    <Icon name="x" size={14} />
                  </button>
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

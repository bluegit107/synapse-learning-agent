"use client";

// 노트북의 원문 칸 — PDF 위에 필기(InkLayer)·쪽 메모를 겹친다. 위 막대에 필기 도구(GoodNotes 툴바처럼 아이콘만).
// 녹음 중이면 '메모 받기' — 최근 녹음으로 도우미가 지금 쪽에 메모를 붙인다(보라 = 도우미, 노랑 = 내 메모).
// 지금 쪽은 녹음 조각(그때 보던 쪽)과 로비의 '이어서 하기'에 쓴다.
import dynamic from "next/dynamic";
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon, type IconName } from "@/components/icon";
import { InkLayer, type InkTool } from "@/components/app/ink-layer";
import type { ReaderTarget } from "@/components/reader/pdf-reader";
import { TextReader } from "@/components/reader/text-reader";
import { useT } from "@/i18n";
import { api, ApiError, isConsentRequired } from "@/lib/api";
import { cn } from "@/lib/cn";
import { AUTO, pickLine, placeNote as placeAgentNote, shouldAutoNote, type TextLine } from "@/lib/lecture-assist";
import { FOLLOW_KEY, formatClock, useRecorder } from "@/lib/recorder";
import type { PageNoteOut, SourceDocumentOut, TranscriptSegmentOut } from "@/lib/types";

const PdfReader = dynamic(() => import("@/components/reader/pdf-reader").then((m) => m.PdfReader), { ssr: false });

const COLORS = ["#282623", "#185FA5", "#C2372E"];
const AUTO_KEY = "synapse.lecture.autoNotes";
const NOTE_FALLBACK_Y = 0.32; // 줄을 못 찾은 도우미 메모 — 슬라이드 제목(맨 위)을 가리지 않게 쪽 위 1/3 아래 여백에서 시작

// 그 쪽의 글자 층(pdf.js .textLayer)을 줄로 묶는다 — 높이는 쪽 기준 0~1
function pageLines(page: number): TextLine[] {
  const host = document.querySelector<HTMLElement>(`.rd-sheet[data-page="${page}"]`);
  if (!host) return [];
  const box = host.getBoundingClientRect();
  const rows = new Map<number, string[]>();
  host.querySelectorAll<HTMLElement>(".textLayer span").forEach((sp) => {
    const r = sp.getBoundingClientRect();
    if (!r.height || !sp.textContent?.trim()) return;
    const top = Math.round(((r.top - box.top) / box.height) * 200) / 200; // 0.5% 단위로 같은 줄
    rows.set(top, [...(rows.get(top) ?? []), sp.textContent]);
  });
  return [...rows.entries()].sort(([a], [b]) => a - b).map(([top, parts]) => ({ top, text: parts.join(" ") }));
}
const HL_COLORS = ["#F5C542", "#7BD389", "#F28DB2"];

export function NotebookReader({ doc, notebookId, initialPage, onPage }: {
  doc: SourceDocumentOut;
  notebookId: string;
  initialPage: number | null;
  onPage: (page: number) => void;
}) {
  const t = useT();
  const rec = useRecorder();
  const [tool, setTool] = useState<InkTool>("none");
  const [color, setColor] = useState(COLORS[0]);
  const [hl, setHl] = useState(HL_COLORS[0]);
  const [lastEdited, setLastEdited] = useState<number | null>(null);
  const [undo, setUndo] = useState<{ page: number; n: number } | null>(null);
  const [notes, setNotes] = useState<PageNoteOut[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [agentError, setAgentError] = useState<string | null>(null);
  const page = useRef(initialPage ?? 1);
  const [auto, setAuto] = useState(false);
  const [follow, setFollow] = useState(false);   // '쪽 따라가기'(12-03 기본 끔) — 자료를 오가는 수업에선 맞지 않아 학생이 고른다
  const lastPenAt = useRef(0);
  const timelineNow = useRef<() => number>(() => Date.now());
  const lastNoteAtByPage = useRef<Record<number, number>>({});
  const autoTimes = useRef<number[]>([]);
  const seenSeq = useRef(0);
  const autoWas = useRef(false);
  const pendingCue = useRef<{ page: number; seq: number; timer: ReturnType<typeof setTimeout> } | null>(null);
  useEffect(() => {
    try {
      setAuto(localStorage.getItem(AUTO_KEY) === "1");
      setFollow(localStorage.getItem(FOLLOW_KEY) === "1");
    } catch {
      // 기본 = 요청할 때만
    }
  }, []);
  const [target, setTarget] = useState<ReaderTarget | null>(initialPage ? { page: initialPage, nonce: 1 } : null);
  const isPdf = doc.file_type === "pdf";

  useEffect(() => {
    api.listPageNotes(doc.id).then(setNotes, () => setNotes([]));
  }, [doc.id]);

  const [viewing, setViewing] = useState(initialPage ?? 1);   // 그리기용(page는 효과 안에서 읽는 ref)
  const handlePage = useCallback((p: number) => {
    page.current = p;
    setViewing(p);
    onPage(p);
  }, [onPage]);

  const placeNote = async (p: number, x: number, y: number) => {
    const n = await api.addPageNote({ source_id: doc.id, page: p, x: Math.min(0.8, x), y, text: t("메모") });
    setNotes((ns) => [...ns, n]);
    setEditing(n.id);
    setTool("none");
  };
  const notesRef = useRef<PageNoteOut[]>([]);
  const recordingHere = rec.status !== "idle" && rec.collectionId === notebookId && rec.recordingId;
  // 도우미 메모 받기 — 녹음 말(quote)과 가장 겹치는 슬라이드 줄 옆으로 옮겨 붙인다(못 찾으면 서버가 준 자리)
  const askAgent = useCallback(async (p: number, uptoSeq?: number, cueSeq?: number) => {
    if (!rec.recordingId) return;
    setAsking(true);
    try {
      const n = await api.suggestPageNote(rec.recordingId, doc.id, p, uptoSeq ?? null, cueSeq ?? null);
      if (!n) return;
      lastNoteAtByPage.current[p] = timelineNow.current();
      // 자리: 메모가 가리킨 슬라이드 줄(anchor) → 녹음 말(quote)과 겹치는 줄 → 못 찾으면 쪽 가운데 여백.
      // 어느 경우든 같은 쪽 메모와 겹치지 않게 비킨다(11-16 재생: 줄을 못 찾은 메모 3개가 표지 제목 위에 쌓였다)
      const lines = pageLines(p);
      let i = n.anchor ? pickLine(lines, n.anchor) : -1;
      if (i < 0) i = pickLine(lines, n.quote ?? n.text);
      const others = notesRef.current.filter((x) => x.page === p && x.id !== n.id);
      const at = placeAgentNote(i >= 0 ? lines[i].top : null, others, NOTE_FALLBACK_Y);
      const placed = { ...n, ...at };
      if (at.x !== n.x || at.y !== n.y) void api.updatePageNote(n.id, at).catch(() => undefined);
      notesRef.current = [...notesRef.current, placed];   // 재생 ×20에서 메모가 연달아 오면 다음 메모가 이 자리를 알아야 한다
      setNotes((ns) => [...ns, placed]);
      setAgentError(null);
    } catch (e) {
      // 실패를 조용히 삼키지 않는다 — 자동 메모가 동의·한도 때문에 계속 403/429여도 화면엔 아무것도 없었다(11-16 재생)
      setAgentError(isConsentRequired(e) ? t("AI 처리 동의가 필요합니다")
        : e instanceof ApiError && e.status === 429 ? t("오늘 AI 사용 한도에 닿았어요") : t("메모를 받지 못했어요"));
    } finally {
      setAsking(false);
    }
  }, [rec.recordingId, doc.id, t]);
  // 녹음이 바뀌면 자동 메모 상태를 처음부터 — 앞 녹음의 seq가 남아 새 녹음 앞부분 조각을 건너뛰었다(11-16 검토)
  useEffect(() => {
    seenSeq.current = 0;
    if (pendingCue.current) clearTimeout(pendingCue.current.timer);
    pendingCue.current = null;
    lastNoteAtByPage.current = {};
    autoTimes.current = [];
  }, [rec.recordingId]);
  useEffect(() => {
    notesRef.current = notes;
  }, [notes]);

  // 자동 메모(켰을 때만) — 새 전사 조각마다 끼어들기 규칙(lecture-assist.shouldAutoNote)을 본다. 필기 중이면 잠깐 뒤 다시.
  // 단서가 들리면 바로 부르지 않고 다음 조각까지 듣는다 — "장점은…" 뒤에 오는 설명이 메모 내용이다(실측)
  const latest = recordingHere ? rec.segments[rec.segments.length - 1] : undefined;
  // 끼어들기 규칙의 시계 — 수업처럼 재생할 때는 강의 시간(조각 끝 시각)으로 센다. 벽시계로 세면 ×20 재생에서
  // '같은 쪽 2분에 한 번'이 강의 40분이 되어 메모가 2개만 붙었다(2026-11-01 실측)
  useEffect(() => {
    timelineNow.current = rec.replay && latest ? () => latest.t_end_ms : () => Date.now();
  }, [rec.replay, latest]);
  // 이번에 새로 온 조각을 모두 본다 — ×20 재생은 한 번에 여러 조각이 오는데 마지막 것만 봐서 과제 공지(49:21)를 놓쳤다(11-16)
  const segments = recordingHere ? rec.segments : null;
  useEffect(() => {
    if (!auto || !segments) {
      autoWas.current = false;
      return;
    }
    if (!autoWas.current) { // 방금 켰다 — 이미 지나간 조각은 보지 않는다(켜자마자 앞부분 단서로 메모가 몰려 오지 않게)
      autoWas.current = true;
      seenSeq.current = Math.max(seenSeq.current, segments[segments.length - 1]?.seq ?? 0);
      return;
    }
    const fresh = segments.filter((s) => s.seq > seenSeq.current);
    if (!fresh.length) return;
    seenSeq.current = fresh[fresh.length - 1].seq;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const clockOf = (s: TranscriptSegmentOut) => (rec.replay ? s.t_end_ms : Date.now());
    const decide = (s: TranscriptSegmentOut) => {
      if (s.source_id && s.source_id !== doc.id) return;   // 다른 자료 이야기 — 이 원문에는 메모를 달지 않는다
      const p = s.page ?? page.current;   // 말로 찾은 쪽(0031)이 있으면 그 쪽에
      const now = clockOf(s);
      const penAt = now - (Date.now() - lastPenAt.current);   // 펜은 실제로 쓴 지 몇 초인지 — 같은 시계로 옮긴다
      const d = shouldAutoNote({ text: s.text, page: p, now, lastPenAt: penAt,
        lastNoteAtByPage: lastNoteAtByPage.current, recentNoteTimes: autoTimes.current });
      if (d === "note") {
        autoTimes.current = [...autoTimes.current, now].slice(-AUTO.perHour);
        lastNoteAtByPage.current[p] = now;   // 기다리는 동안 같은 쪽 단서가 또 걸리지 않게
        pendingCue.current = { page: p, seq: s.seq, timer: setTimeout(() => {
          pendingCue.current = null;
          void askAgent(p, s.seq, s.seq);
        }, AUTO.cueWaitMs) };
      } else if (d === "defer") timers.push(setTimeout(() => decide(s), AUTO.penQuietMs));
    };
    for (const s of fresh) {
      // 단서 뒤 조각이 왔다 — 기다리던 메모를 그 조각까지 듣고 부른다. 이 조각 자체의 단서도 이어서 본다(전에는 버려졌다)
      const pend = pendingCue.current;
      if (pend && s.seq > pend.seq) {
        clearTimeout(pend.timer);
        pendingCue.current = null;
        void askAgent(pend.page, s.seq, pend.seq);
      }
      decide(s);
    }
    return () => timers.forEach(clearTimeout);
  }, [auto, segments, askAgent, rec.replay, doc.id]);
  useEffect(() => () => {
    if (pendingCue.current) clearTimeout(pendingCue.current.timer);
  }, []);

  // 재생 중에는 학생이 슬라이드를 따라 넘기듯 그 조각의 쪽으로 간다 — 메모 자리 잡기에 그 쪽 글자 층이 필요하다
  // 말로 찾은 쪽이 지금 보는 쪽과 다르면 알려 준다(옮기지는 않는다 — 학생이 일부러 다른 쪽을 볼 수 있다)
  const spoken = latest && latest.page_by === "speech" && latest.source_id === doc.id && latest.page !== viewing ? latest.page : null;
  const replaying = !!rec.replay && recordingHere;
  const followPage = replaying ? latest?.page ?? null : null;
  useEffect(() => {
    if (followPage && followPage !== page.current) setTarget((tg) => ({ page: followPage, nonce: (tg?.nonce ?? 0) + 1 }));
  }, [followPage]);

  const toolBtn = (name: InkTool, icon: IconName, label: string) => (
    <button type="button" key={name} onClick={() => setTool((cur) => (cur === name ? "none" : name))} aria-pressed={tool === name}
      aria-label={label} title={label} className={cn("ink-tool", tool === name && "on")}>
      <Icon name={icon} size={16} />
    </button>
  );
  const bar = (
    <div className="ink-bar">
      {toolBtn("pen", "pencil", t("펜"))}
      {toolBtn("highlighter", "highlighter", t("형광펜"))}
      {toolBtn("eraser", "eraser", t("지우개"))}
      {toolBtn("note", "note", t("메모 붙이기"))}
      {(tool === "pen" || tool === "highlighter") && (
        <span className="ink-colors">
          {(tool === "pen" ? COLORS : HL_COLORS).map((c) => (
            <button type="button" key={c} onClick={() => (tool === "pen" ? setColor(c) : setHl(c))} aria-label={c}
              className={cn("ink-swatch", (tool === "pen" ? color : hl) === c && "on")} style={{ background: c }} />
          ))}
        </span>
      )}
      <button type="button" className="ink-tool" disabled={lastEdited === null} title={t("되돌리기")} aria-label={t("되돌리기")}
        onClick={() => lastEdited !== null && setUndo((u) => ({ page: lastEdited, n: (u?.n ?? 0) + 1 }))}>
        <Icon name="undo" size={16} />
      </button>
      {recordingHere && (
        <>
          {spoken && (
            <button type="button" className="ink-tool on" onClick={() => setTarget((tg) => ({ page: spoken, nonce: (tg?.nonce ?? 0) + 1 }))}
              title={t("지금 수업은 {n}쪽 이야기 같아요 — 눌러서 그 쪽으로", { n: spoken })}>
              {t("교수님 p.{n}", { n: spoken })}
            </button>
          )}
          <button type="button" className="ink-agent" onClick={() => void askAgent(page.current, replaying ? latest?.seq : undefined)} disabled={asking}
            title={t("최근 녹음으로 이 쪽에 메모 받기")}>
            <Icon name="sparkle" size={14} /> {asking ? "…" : formatClock(rec.elapsedMs)}
          </button>
          {agentError && <span className="text-micro text-state-weak" role="status">{agentError}</span>}
          <button type="button" className={cn("ink-tool", auto && "on")} aria-pressed={auto}
            title={t("자동 메모 — 강조하는 말이 들릴 때만, 필기 중에는 미룸")} aria-label={t("자동 메모")}
            onClick={() => setAuto((v) => {
              try {
                localStorage.setItem(AUTO_KEY, v ? "0" : "1");
              } catch {
                // 무시
              }
              return !v;
            })}>
            <Icon name="repeat" size={15} />
          </button>
          <button type="button" className={cn("ink-tool", follow && "on")} aria-pressed={follow}
            title={t("쪽 따라가기 — 교수님이 말하는 쪽을 말 내용으로 찾아 알려 줌(한 자료로 수업할 때만 켜세요)")} aria-label={t("쪽 따라가기")}
            onClick={() => setFollow((v) => {
              try {
                localStorage.setItem(FOLLOW_KEY, v ? "0" : "1");
              } catch {
                // 무시
              }
              return !v;
            })}>
            <Icon name="route" size={15} />
          </button>
        </>
      )}
    </div>
  );

  const overlay = (p: number) => (
    <>
      <InkLayer sourceId={doc.id} page={p} tool={tool} color={tool === "highlighter" ? hl : color}
        onEdited={(pg) => {
          lastPenAt.current = Date.now();
          setLastEdited(pg);
        }}
        undoSignal={undo} onPlaceNote={(pg, x, y) => void placeNote(pg, x, y)} />
      {notes.filter((n) => n.page === p).map((n) => (
        <StickyNote key={n.id} note={n} editing={editing === n.id} onEdit={() => setEditing(n.id)}
          onSave={async (text) => {
            setEditing(null);
            const u = await api.updatePageNote(n.id, { text });
            setNotes((ns) => ns.map((x) => (x.id === n.id ? u : x)));
          }}
          onMove={(x, y) => {
            setNotes((ns) => ns.map((z) => (z.id === n.id ? { ...z, x, y } : z)));
            void api.updatePageNote(n.id, { x, y });
          }}
          onDelete={async () => {
            await api.deletePageNote(n.id);
            setNotes((ns) => ns.filter((x) => x.id !== n.id));
          }} />
      ))}
    </>
  );

  if (!isPdf) return <TextReader sourceId={doc.id} target={null} />;
  return <PdfReader sourceId={doc.id} target={target} renderOverlay={overlay} onPage={handlePage} barExtra={bar} />;
}

function StickyNote({ note, editing, onEdit, onSave, onMove, onDelete }: {
  note: PageNoteOut;
  editing: boolean;
  onEdit: () => void;
  onSave: (text: string) => void;
  onMove: (x: number, y: number) => void;
  onDelete: () => void;
}) {
  const t = useT();
  const [text, setText] = useState(note.text);
  const drag = useRef<{ sx: number; sy: number; x: number; y: number; w: number; h: number } | null>(null);
  const agent = note.kind === "agent";
  return (
    <div
      className={cn("page-note", agent ? "agent" : "mine")}
      style={{ left: `${note.x * 100}%`, top: `${note.y * 100}%` }}
      onPointerDown={(e) => {
        if ((e.target as HTMLElement).closest("button,textarea")) return;
        const parent = (e.currentTarget.parentElement as HTMLElement).getBoundingClientRect();
        drag.current = { sx: e.clientX, sy: e.clientY, x: note.x, y: note.y, w: parent.width, h: parent.height };
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerUp={(e) => {
        const d = drag.current;
        drag.current = null;
        if (!d) return;
        const nx = Math.min(0.95, Math.max(0, d.x + (e.clientX - d.sx) / d.w));
        const ny = Math.min(0.97, Math.max(0, d.y + (e.clientY - d.sy) / d.h));
        if (Math.abs(nx - d.x) + Math.abs(ny - d.y) > 0.005) onMove(nx, ny);
      }}
      onDoubleClick={onEdit}
    >
      <div className="page-note-head">
        <Icon name={agent ? "sparkle" : "note"} size={12} />
        {agent && note.t_ms !== null && <span>{formatClock(note.t_ms)}</span>}
        <button type="button" onClick={onDelete} aria-label={t("메모 지우기")}><Icon name="x" size={12} /></button>
      </div>
      {editing ? (
        <textarea autoFocus value={text} onChange={(e) => setText(e.target.value)} onBlur={() => onSave(text.trim() || note.text)}
          onKeyDown={(e) => e.key === "Escape" && (e.currentTarget as HTMLTextAreaElement).blur()} rows={3} />
      ) : (
        <p>{note.text}</p>
      )}
    </div>
  );
}

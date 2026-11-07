"use client";

// 수업 녹음 — 앱 전역 하나. 노트북·로비·서재를 오가도 녹음은 계속되고, 떠 있는 작은 창(RecorderPip)이 남는다.
// 조각(CHUNK_MS)마다 MediaRecorder를 새로 시작한다 — timeslice 조각은 혼자서는 온전한 파일이 아니라 전사가 실패한다.
// 조각은 차례대로 서버로(→ STT 포트) 보내고, 그때 보던 쪽(setPage)을 같이 보낸다. 업로드가 실패한 조각은 메모리에 남겨 다시 보낸다.
// iPad 홈 화면 앱은 백그라운드로 가면 마이크가 끊긴다(WebKit 버그) — 화면을 켜 두도록(Wake Lock) 하고, 끊기면 상태로 알린다.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import type { RecordingOut, TranscriptSegmentOut } from "./types";

const CHUNK_MS = 15_000;

export type RecStatus = "idle" | "starting" | "recording" | "paused" | "error";
// 재생 — 가져온 전사를 실시간처럼 흘려보낸다. 마이크 없이 같은 화면·같은 도우미 규칙으로(속도 배수)

export interface RecorderState {
  status: RecStatus;
  recordingId: string | null;
  collectionId: string | null;
  notebookName: string;
  sourceId: string | null;
  startedAt: number | null;
  elapsedMs: number;
  level: number; // 0~1 지금 소리 크기(파형 표시)
  segments: TranscriptSegmentOut[];
  pending: number; // 아직 올리지 못한 조각 수
  error: string | null;
  replay: { speed: number; total: number } | null; // 재생 중이면 배수·전체 길이
}

interface RecorderApi extends RecorderState {
  replayRecording: (opts: { recording: RecordingOut; notebookName: string; speed: number }) => void;
  start: (opts: { collectionId: string; notebookName: string; sourceId?: string | null }) => Promise<void>;
  pause: () => void;
  resume: () => void;
  stop: () => Promise<void>;
  setPage: (page: number | null) => void;
  setSource: (sourceId: string | null) => void;
}

const IDLE: RecorderState = {
  status: "idle", recordingId: null, collectionId: null, notebookName: "", sourceId: null, startedAt: null,
  elapsedMs: 0, level: 0, segments: [], pending: 0, error: null, replay: null,
};

const Ctx = createContext<RecorderApi | null>(null);

export function useRecorder(): RecorderApi {
  const v = useContext(Ctx);
  if (!v) throw new Error("RecorderProvider missing");
  return v;
}

type Clock = { base: number; since: number; running: boolean };

// 녹음 시각(ms) = 쌓인 시간 + (돌고 있으면 since부터 지금까지) — 멈춘 동안은 세지 않는다
function clockNow(c: Clock): number {
  return c.running ? c.base + performance.now() - c.since : c.base;
}

function pickMime(): string {
  if (typeof MediaRecorder === "undefined") return "";
  for (const m of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"]) if (MediaRecorder.isTypeSupported(m)) return m;
  return "";
}

export function RecorderProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<RecorderState>(IDLE);
  const stream = useRef<MediaStream | null>(null);
  const rec = useRef<MediaRecorder | null>(null);
  const chunkStart = useRef(0); // 이 조각이 시작된 녹음 시각(ms)
  const clock = useRef<Clock>({ base: 0, since: 0, running: false });
  const page = useRef<number | null>(null);
  const idRef = useRef<string | null>(null);
  const queue = useRef<{ blob: Blob; t0: number; t1: number; page: number | null }[]>([]);
  const sending = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const audioCtx = useRef<AudioContext | null>(null);
  const wake = useRef<{ release: () => Promise<void> } | null>(null);
  const nextRef = useRef<() => void>(() => undefined);
  const replayRef = useRef<{ segs: TranscriptSegmentOut[]; i: number; t: number; speed: number; total: number; running: boolean } | null>(null);

  const now = useCallback(() => clockNow(clock.current), []);

  const flush = useCallback(async () => {
    if (sending.current || !idRef.current) return;
    sending.current = true;
    try {
      while (queue.current.length && idRef.current) {
        const c = queue.current[0];
        try {
          const seg = await api.addRecordingChunk(idRef.current, c.blob, c.t0, c.t1, c.page);
          queue.current.shift();
          setState((s) => ({ ...s, pending: queue.current.length, segments: seg ? [...s.segments, seg] : s.segments }));
        } catch {
          break; // 연결이 돌아오면 다음 조각과 함께 다시 보낸다
        }
      }
    } finally {
      sending.current = false;
    }
  }, []);

  // 조각 하나를 시작한다 — 끝나면(stop) 파일 하나가 되어 큐로, 녹음 중이면 곧바로 다음 조각
  const nextChunk = useCallback(() => {
    const s = stream.current;
    if (!s) return;
    const mime = pickMime();
    const r = new MediaRecorder(s, mime ? { mimeType: mime } : undefined);
    const parts: Blob[] = [];
    const t0 = now();
    chunkStart.current = t0;
    r.ondataavailable = (e) => e.data.size && parts.push(e.data);
    r.onstop = () => {
      const blob = new Blob(parts, { type: r.mimeType || mime || "audio/webm" });
      if (blob.size > 0) {
        queue.current.push({ blob, t0, t1: now(), page: page.current });
        setState((st) => ({ ...st, pending: queue.current.length }));
        void flush();
      }
      if (rec.current === r && clock.current.running) nextRef.current(); // 다음 조각(자기 자신을 부른다 — ref로)
    };
    rec.current = r;
    r.start();
    timer.current = setTimeout(() => r.state !== "inactive" && r.stop(), CHUNK_MS);
  }, [flush, now]);

  useEffect(() => {
    nextRef.current = nextChunk;
  }, [nextChunk]);

  // 경과 시간·소리 크기 표시(4번/초)
  useEffect(() => {
    if (state.status !== "recording" && state.status !== "paused") return;
    const analyser = audioCtx.current && stream.current ? audioCtx.current.createAnalyser() : null;
    if (analyser && stream.current) {
      analyser.fftSize = 256;
      audioCtx.current!.createMediaStreamSource(stream.current).connect(analyser);
    }
    const buf = new Uint8Array(analyser?.frequencyBinCount ?? 0);
    const id = setInterval(() => {
      let level = 0;
      if (analyser && clock.current.running) {
        analyser.getByteTimeDomainData(buf);
        let peak = 0;
        for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
        level = Math.min(1, peak / 64);
      }
      setState((s) => ({ ...s, elapsedMs: now(), level }));
    }, 250);
    return () => clearInterval(id);
  }, [state.status, now]);

  const start = useCallback<RecorderApi["start"]>(async ({ collectionId, notebookName, sourceId }) => {
    if (rec.current) return;
    setState({ ...IDLE, status: "starting", collectionId, notebookName, sourceId: sourceId ?? null });
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      const r = await api.startRecording({ collection_id: collectionId, source_id: sourceId ?? null });
      stream.current = s;
      idRef.current = r.id;
      audioCtx.current = new AudioContext();
      clock.current = { base: 0, since: performance.now(), running: true };
      try {
        wake.current = await (navigator as Navigator & { wakeLock?: { request: (t: "screen") => Promise<{ release: () => Promise<void> }> } })
          .wakeLock?.request("screen") ?? null;
      } catch {
        wake.current = null; // 화면 켜 두기를 못 하면 그냥 녹음한다
      }
      s.getAudioTracks()[0]?.addEventListener("ended", () =>
        setState((st) => ({ ...st, status: "error", error: "mic-ended" })));
      setState((st) => ({ ...st, status: "recording", recordingId: r.id, startedAt: Date.now() }));
      nextChunk();
    } catch (e) {
      setState({ ...IDLE, status: "error", error: e instanceof DOMException ? e.name : "start-failed" });
    }
  }, [nextChunk]);

  // 재생 — 4번/초 가상 시계를 배수만큼 돌리며, 끝난 조각을 차례로 segments에 넣는다(녹음과 같은 자리)
  useEffect(() => {
    if (!state.replay) return;
    const id = setInterval(() => {
      const r = replayRef.current;
      if (!r || !r.running) return;
      r.t += 250 * r.speed;
      const fresh: TranscriptSegmentOut[] = [];
      while (r.i < r.segs.length && r.segs[r.i].t_end_ms <= r.t) fresh.push(r.segs[r.i++]);
      setState((s) => ({ ...s, elapsedMs: Math.min(r.t, r.total), segments: fresh.length ? [...s.segments, ...fresh] : s.segments,
        status: r.i >= r.segs.length && r.t >= r.total ? "paused" : s.status }));
      if (r.i >= r.segs.length && r.t >= r.total) r.running = false;
    }, 250);
    return () => clearInterval(id);
  }, [state.replay]);

  const replayRecording = useCallback<RecorderApi["replayRecording"]>(({ recording, notebookName, speed }) => {
    if (rec.current) return; // 진짜 녹음 중에는 재생하지 않는다
    replayRef.current = { segs: recording.segments, i: 0, t: 0, speed, total: recording.duration_ms, running: true };
    setState({ ...IDLE, status: "recording", recordingId: recording.id, collectionId: recording.collection_id, notebookName,
      sourceId: recording.source_id, startedAt: Date.now(), replay: { speed, total: recording.duration_ms } });
  }, []);

  const pause = useCallback(() => {
    if (replayRef.current) {
      replayRef.current.running = false;
      setState((s) => ({ ...s, status: "paused" }));
      return;
    }
    if (!clock.current.running) return;
    clock.current = { base: now(), since: 0, running: false };
    if (timer.current) clearTimeout(timer.current);
    if (rec.current?.state === "recording") rec.current.stop(); // 멈추기 전까지를 한 조각으로
    setState((s) => ({ ...s, status: "paused", level: 0 }));
  }, [now]);

  const resume = useCallback(() => {
    if (replayRef.current) {
      replayRef.current.running = true;
      setState((s) => ({ ...s, status: "recording" }));
      return;
    }
    if (clock.current.running || !stream.current) return;
    clock.current = { base: clock.current.base, since: performance.now(), running: true };
    setState((s) => ({ ...s, status: "recording" }));
    nextChunk();
  }, [nextChunk]);

  const stop = useCallback(async () => {
    if (replayRef.current) {
      replayRef.current = null;
      setState(IDLE);
      return;
    }
    const id = idRef.current;
    const total = now();
    clock.current = { base: total, since: 0, running: false };
    if (timer.current) clearTimeout(timer.current);
    const r = rec.current;
    rec.current = null;
    if (r && r.state !== "inactive") {
      await new Promise<void>((done) => {
        const prev = r.onstop;
        r.onstop = (e) => {
          prev?.call(r, e);
          done();
        };
        r.stop();
      });
    }
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    void audioCtx.current?.close();
    audioCtx.current = null;
    void wake.current?.release();
    await flush();
    if (id) await api.stopRecording(id, total).catch(() => undefined);
    idRef.current = null;
    setState(IDLE);
  }, [flush, now]);

  const setPage = useCallback((p: number | null) => {
    page.current = p;
  }, []);
  const setSource = useCallback((sourceId: string | null) => setState((s) => (s.sourceId === sourceId ? s : { ...s, sourceId })), []);

  const value = useMemo<RecorderApi>(() => ({ ...state, start, pause, resume, stop, setPage, setSource, replayRecording }),
    [state, start, pause, resume, stop, setPage, setSource, replayRecording]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function formatClock(ms: number): string {
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

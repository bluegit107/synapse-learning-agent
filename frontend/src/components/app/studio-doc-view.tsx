"use client";

// 스튜디오 결과물 보기(-7) — 학습 가이드·브리핑(글), 인포그래픽(카드 판, 인쇄), 오디오 개요(두 목소리 대화), 영상 개요(슬라이드 + 내레이션).
// 오디오 개요는 서버가 합성한 mp3(11-30, OpenRouter)를 틀고, mp3가 없으면(옛 결과물·합성 끔) 브라우저 음성 합성으로 읽는다.
// 영상 개요의 소리는 아직 브라우저 음성 합성 — 기기에 있는 한국어 목소리를 쓴다.
// 모든 자료 문장은 인용 검증을 통과한 것이고 원문 쪽(p.N)으로 간다. 검증에서 빠진 수는 ⓘ에 그대로 보인다.
import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { MathText } from "@/components/math-text";
import { useT } from "@/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { StudioDocOut, StudioLineOut } from "@/lib/types";

type OpenSource = (sourceId: string, page: number | null) => void;

function PageLink({ line, onOpenSource }: { line: StudioLineOut; onOpenSource?: OpenSource }) {
  if (!line.source_id || !line.page || !onOpenSource) return null;
  return (
    <button type="button" onClick={() => onOpenSource(line.source_id!, line.page)} className="ml-1 border-0 bg-transparent p-0 align-baseline text-micro text-ink-faint underline hover:text-ink">
      p.{line.page}
    </button>
  );
}

export function StudioDocView({ docId, onOpenSource }: { docId: string; onOpenSource?: OpenSource }) {
  const t = useT();
  const [doc, setDoc] = useState<StudioDocOut | null | "error">(null);
  useEffect(() => {
    setDoc(null);
    api.getStudioDoc(docId).then(setDoc, () => setDoc("error"));
  }, [docId]);
  if (doc === null) return <p className="hint nb-pad">{t("불러오는 중...")}</p>;
  if (doc === "error" || !doc.sections) return <p className="hint nb-pad">{t("불러오지 못했어요.")}</p>;
  const sections = doc.sections;
  const downloadDocx = async () => {
    const bytes = await api.studioDocx(doc.id);
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${doc.title}.docx`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <div className="studio-doc mx-auto max-w-reading px-6 py-8">
      <header data-ui className="mb-6 flex items-center gap-2">
        <h2 className="min-w-0 flex-1 font-serif text-title">{doc.title}</h2>
        <InfoTip label={t("근거 검증")}>
          <p>{t("자료 문장은 모두 원문과 대조를 통과한 것입니다. 통과하지 못해 뺀 문장: {n}", { n: doc.dropped })}</p>
        </InfoTip>
        {(doc.kind === "guide" || doc.kind === "briefing") && (
          <button type="button" onClick={() => void downloadDocx()} aria-label={t("Word로 내려받기")} title={t("Word로 내려받기")}
            className="mock-noprint grid size-8 place-items-center rounded-md bg-sunken hover:bg-line"><Icon name="upload" size={15} className="rotate-180" /></button>
        )}
        <button type="button" onClick={() => window.print()} aria-label={t("인쇄")} title={t("인쇄")}
          className="mock-noprint grid size-8 place-items-center rounded-md bg-sunken hover:bg-line"><Icon name="file" size={15} /></button>
      </header>
      {doc.kind === "infographic" && doc.assets?.includes("poster.svg") ? (
        <PosterView doc={doc} sections={sections} onOpenSource={onOpenSource} />
      ) : doc.kind === "infographic" ? (
        <Infographic sections={sections} onOpenSource={onOpenSource} />
      ) : doc.kind === "audio" ? (
        doc.audio_seconds && doc.audio_starts ? (
          <Mp3Player docId={doc.id} title={doc.title} seconds={doc.audio_seconds} starts={doc.audio_starts}
            lines={sections.flatMap((s) => s.lines)} onOpenSource={onOpenSource} />
        ) : (
          <AudioPlayer lines={sections.flatMap((s) => s.lines)} onOpenSource={onOpenSource} />
        )
      ) : (doc.kind === "slides" || doc.kind === "video") && doc.slide_count ? (
        <DeckView doc={doc} />
      ) : doc.kind === "video" ? (
        <SlidePlayer slides={sections} onOpenSource={onOpenSource} />
      ) : (
        sections.map((s) => (
          <section key={s.heading} className="mb-8">
            <h3 className="mb-3 text-heading font-semibold">{s.heading}</h3>
            <ul className="flex flex-col gap-2.5">
              {s.lines.map((ln, i) => (
                <li key={i} className="text-body leading-relaxed">
                  {ln.label && <span className="mr-1.5 font-semibold"><MathText text={ln.label} /></span>}
                  <MathText text={ln.text} />
                  <PageLink line={ln} onOpenSource={onOpenSource} />
                </li>
              ))}
            </ul>
          </section>
        ))
      )}
    </div>
  );
}

function Infographic({ sections, onOpenSource }: { sections: NonNullable<StudioDocOut["sections"]>; onOpenSource?: OpenSource }) {
  return (
    <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(220px,1fr))]">
      {sections.map((s, i) => (
        <section key={i} className="relative rounded-[16px] bg-accent-soft p-5">
          <span className="mb-3 grid size-8 place-items-center rounded-full bg-accent text-ui font-semibold text-on-accent tabular-nums">{i + 1}</span>
          <h3 className="mb-2 text-heading font-semibold leading-snug">{s.heading}</h3>
          <ul className="flex flex-col gap-1.5">
            {s.lines.map((ln, k) => (
              <li key={k} className="text-ui text-ink">
                {ln.text}
                <PageLink line={ln} onOpenSource={onOpenSource} />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

// --- 음성 합성 -------------------------------------------------------------------------------------------

function useKoreanVoices(): SpeechSynthesisVoice[] {
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  useEffect(() => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const load = () => setVoices(window.speechSynthesis.getVoices().filter((v) => v.lang.toLowerCase().startsWith("ko")));
    load();
    window.speechSynthesis.addEventListener("voiceschanged", load);
    return () => {
      window.speechSynthesis.removeEventListener("voiceschanged", load);
      window.speechSynthesis.cancel();
    };
  }, []);
  return voices;
}

/** 줄 목록을 차례로 읽는다. speaker B는 다른 목소리(없으면 높낮이만 다르게). */
function useReader(texts: { text: string; speaker?: string | null }[], rate: number, onLine?: (i: number) => void) {
  const voices = useKoreanVoices();
  const [at, setAt] = useState(-1);
  const [playing, setPlaying] = useState(false);
  const stopped = useRef(true);
  // 다 읽으면 다음 줄 — 자기 자신을 부르므로 ref에 둔다(렌더마다 최신 목소리·속도)
  const speakRef = useRef<(i: number) => void>(() => undefined);
  useEffect(() => {
    speakRef.current = (i: number) => {
      if (i >= texts.length || stopped.current) {
        setPlaying(false);
        setAt(-1);
        return;
      }
      setAt(i);
      onLine?.(i);
      const u = new SpeechSynthesisUtterance(texts[i].text);
      u.lang = "ko-KR";
      u.rate = rate;
      const b = texts[i].speaker === "B";
      const v = voices.length > 1 ? voices[b ? 1 : 0] : voices[0];
      if (v) u.voice = v;
      if (b && voices.length <= 1) u.pitch = 1.35;
      u.onend = () => speakRef.current(i + 1);
      window.speechSynthesis.speak(u);
    };
  }, [texts, rate, voices, onLine]);
  const speak = (i: number) => speakRef.current(i);
  const play = (from = Math.max(0, at)) => {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    stopped.current = false;
    setPlaying(true);
    speak(from);
  };
  const stop = () => {
    stopped.current = true;
    window.speechSynthesis?.cancel();
    setPlaying(false);
  };
  useEffect(() => () => {
    stopped.current = true;
    window.speechSynthesis?.cancel();
  }, []);
  const supported = typeof window !== "undefined" && "speechSynthesis" in window;
  return { at, playing, play, stop, supported, hasKorean: voices.length > 0 };
}

const RATES = [1, 1.25, 1.5];

function Controls({ playing, onPlay, onStop, rate, setRate, extra }: {
  playing: boolean; onPlay: () => void; onStop: () => void; rate: number; setRate: (r: number) => void; extra?: React.ReactNode;
}) {
  const t = useT();
  return (
    <div data-ui className="mock-noprint mb-5 flex items-center gap-3 rounded-[20px] bg-surface px-4 py-3">
      <button type="button" onClick={playing ? onStop : onPlay} aria-label={playing ? t("멈춤") : t("재생")}
        className="grid size-10 place-items-center rounded-full bg-accent text-on-accent"><Icon name={playing ? "pause" : "play"} size={18} /></button>
      {extra}
      <div className="ml-auto flex rounded-md bg-sunken p-0.5">
        {RATES.map((r) => (
          <button key={r} type="button" onClick={() => setRate(r)}
            className={cn("rounded-[5px] px-2 py-0.5 text-meta tabular-nums", rate === r ? "bg-surface text-ink" : "text-ink-muted")}>{r}×</button>
        ))}
      </div>
    </div>
  );
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

// 합성 음성 mp3(11-30, OpenRouter qwen3-tts) — 두 목소리. 재생 위치에 맞춰 대사 줄을 밝히고, 줄을 누르면 그 줄로 간다. mp3로 내려받기.
function Mp3Player({ docId, title, seconds, starts, lines, onOpenSource }: {
  docId: string; title: string; seconds: number; starts: number[]; lines: StudioLineOut[]; onOpenSource?: OpenSource;
}) {
  const t = useT();
  const ref = useRef<HTMLAudioElement>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [rate, setRate] = useState(1);
  useEffect(() => {
    let u: string | null = null;
    api.studioAudio(docId).then((b) => {
      u = URL.createObjectURL(new Blob([b], { type: "audio/mpeg" }));
      setUrl(u);
    }, () => setFailed(true));
    return () => {
      if (u) URL.revokeObjectURL(u);
    };
  }, [docId]);
  useEffect(() => {
    if (ref.current) ref.current.playbackRate = rate;
  }, [rate, url]);
  let at = -1;
  for (let i = 0; i < starts.length && starts[i] <= now; i++) at = i;
  const seek = (s: number) => {
    const a = ref.current;
    if (!a) return;
    a.currentTime = s;
    void a.play();
  };
  const download = () => {
    if (!url) return;
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title}.mp3`;
    a.click();
  };
  if (failed) return <AudioPlayer lines={lines} onOpenSource={onOpenSource} />;
  return (
    <>
      {url && (
        <audio ref={ref} src={url} preload="auto" onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} />
      )}
      <Controls playing={playing} onPlay={() => void ref.current?.play()} onStop={() => ref.current?.pause()} rate={rate} setRate={setRate}
        extra={(
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <span className="text-meta text-ink-muted tabular-nums">{clock(now)}</span>
            <input type="range" min={0} max={seconds} step={0.5} value={now} disabled={!url} aria-label={t("재생 위치")}
              onChange={(e) => seek(Number(e.target.value))} className="min-w-0 flex-1 accent-[var(--syn-action)]" />
            <span className="text-meta text-ink-muted tabular-nums">{clock(seconds)}</span>
            <button type="button" onClick={download} disabled={!url} aria-label={t("mp3로 내려받기")} title={t("mp3로 내려받기")}
              className="grid size-8 flex-none place-items-center rounded-md bg-sunken hover:bg-line disabled:opacity-40">
              <Icon name="upload" size={15} className="rotate-180" />
            </button>
          </div>
        )} />
      <ol className="flex flex-col gap-2">
        {lines.map((ln, i) => (
          <li key={i} className={cn("flex gap-3 rounded-lg px-3 py-2", at === i && "bg-accent-soft")}>
            <button type="button" onClick={() => seek(starts[i] ?? 0)} aria-label={t("여기서부터 재생")}
              className={cn("grid size-7 flex-none place-items-center rounded-full text-micro font-semibold text-on-accent",
                ln.speaker === "B" ? "bg-state-learning" : "bg-accent")}>{ln.speaker ?? "·"}</button>
            <p className="min-w-0 flex-1 text-body">
              {ln.text}
              <PageLink line={ln} onOpenSource={onOpenSource} />
            </p>
          </li>
        ))}
      </ol>
    </>
  );
}

function AudioPlayer({ lines, onOpenSource }: { lines: StudioLineOut[]; onOpenSource?: OpenSource }) {
  const t = useT();
  const [rate, setRate] = useState(1);
  const r = useReader(lines, rate);
  return (
    <>
      {r.supported ? (
        <Controls playing={r.playing} onPlay={() => r.play()} onStop={r.stop} rate={rate} setRate={setRate}
          extra={<span className="text-meta text-ink-muted tabular-nums">{r.at >= 0 ? `${r.at + 1} / ${lines.length}` : t("대화 {n}줄", { n: lines.length })}</span>} />
      ) : (
        <p className="hint mb-4">{t("이 브라우저는 소리 읽기를 지원하지 않습니다 — 대본으로 보세요.")}</p>
      )}
      {r.supported && !r.hasKorean && <p className="hint mb-4">{t("기기에 한국어 목소리가 없어 기본 목소리로 읽습니다.")}</p>}
      <ol className="flex flex-col gap-2">
        {lines.map((ln, i) => (
          <li key={i} className={cn("flex gap-3 rounded-lg px-3 py-2", r.at === i && "bg-accent-soft")}>
            <button type="button" onClick={() => r.play(i)} aria-label={t("여기서부터 재생")}
              className={cn("grid size-7 flex-none place-items-center rounded-full text-micro font-semibold text-on-accent",
                ln.speaker === "B" ? "bg-state-learning" : "bg-accent")}>{ln.speaker ?? "·"}</button>
            <p className="min-w-0 flex-1 text-body">
              {ln.text}
              <PageLink line={ln} onOpenSource={onOpenSource} />
            </p>
          </li>
        ))}
      </ol>
    </>
  );
}

/** 인증이 필요한 파일을 받아 object URL로(주소에 토큰을 싣지 않는다). */
function useBlobUrl(load: (() => Promise<ArrayBuffer>) | null, type: string, key: string): string | null | "error" {
  const [url, setUrl] = useState<string | null | "error">(null);
  const loadRef = useRef(load);
  useEffect(() => {
    loadRef.current = load;
  });
  useEffect(() => {
    let u: string | null = null;
    let live = true;
    setUrl(null);
    loadRef.current?.().then((b) => {
      u = URL.createObjectURL(new Blob([b], { type }));
      if (live) setUrl(u);
    }, () => live && setUrl("error"));
    return () => {
      live = false;
      if (u) URL.revokeObjectURL(u);
    };
  }, [key, type]);
  return url;
}

const ASSET_LABEL: Record<string, string> = { "deck.pdf": "PDF", "deck.pptx": "PPTX", "video.mp4": "MP4", "poster.png": "PNG", "poster.svg": "SVG" };
const ASSET_TYPE: Record<string, string> = {
  "poster.png": "image/png", "poster.svg": "image/svg+xml",
  "deck.pdf": "application/pdf", "deck.pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "video.mp4": "video/mp4",
};

async function downloadAsset(doc: StudioDocOut, name: string) {
  const b = await api.studioAsset(doc.id, name);
  const url = URL.createObjectURL(new Blob([b], { type: ASSET_TYPE[name] }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${doc.title}.${name.split(".")[1]}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function AssetButtons({ doc }: { doc: StudioDocOut }) {
  return (
    <span className="flex gap-1">
      {(doc.assets ?? []).map((name) => (
        <button key={name} type="button" onClick={() => void downloadAsset(doc, name)}
          className="flex h-8 items-center gap-1.5 rounded-md bg-sunken px-2.5 text-meta hover:bg-line">
          <Icon name="upload" size={13} className="rotate-180" /> {ASSET_LABEL[name] ?? name}
        </button>
      ))}
    </span>
  );
}

// 인포그래픽 포스터(11-30, 3단계) — 서버가 그린 세로 SVG 한 장. PNG·SVG 내려받기, 아래에 칸별 근거(원문 쪽 링크)를 접어 둔다.
function PosterView({ doc, sections, onOpenSource }: {
  doc: StudioDocOut; sections: NonNullable<StudioDocOut["sections"]>; onOpenSource?: OpenSource;
}) {
  const t = useT();
  const poster = useBlobUrl(() => api.studioAsset(doc.id, "poster.svg"), "image/svg+xml", `${doc.id}:poster`);
  return (
    <>
      <div data-ui className="mock-noprint mb-3 flex justify-end"><AssetButtons doc={doc} /></div>
      <div className="overflow-hidden rounded-[16px] bg-surface shadow-[0_2px_12px_rgb(0_0_0/0.06)]">
        {poster && poster !== "error" ? (
          // eslint-disable-next-line @next/next/no-img-element -- 인증 받은 blob URL(Next 이미지 최적화 대상이 아님)
          <img src={poster} alt={doc.title} className="w-full" />
        ) : (
          <p className="hint nb-pad">{poster === "error" ? t("불러오지 못했어요.") : t("불러오는 중...")}</p>
        )}
      </div>
      <details className="mock-noprint mt-4 rounded-xl bg-sunken px-4 py-3">
        <summary className="cursor-pointer text-meta text-ink-muted">{t("칸별 근거 보기")}</summary>
        {sections.map((s) => (
          <section key={s.heading} className="mt-3">
            <h4 className="mb-1 text-meta font-semibold">{s.heading}</h4>
            <ul className="flex flex-col gap-1">
              {s.lines.map((ln, i) => (
                <li key={i} className="text-meta">
                  {ln.label && <span className="mr-1 font-semibold">{ln.label}</span>}
                  {ln.text}<PageLink line={ln} onOpenSource={onOpenSource} />
                </li>
              ))}
            </ul>
          </section>
        ))}
      </details>
    </>
  );
}

// 슬라이드 덱·영상(11-30, 벡터 템플릿) — 서버가 그린 SVG 장을 넘겨 보고(←/→), 발표자 노트(내레이션)를 아래에. PDF·PPTX·MP4 내려받기.
// 영상이면 위에 mp4 플레이어 — 재생 위치에 맞춰 아래 장이 따라간다.
function DeckView({ doc }: { doc: StudioDocOut }) {
  const t = useT();
  const n = doc.slide_count ?? 0;
  const [i, setI] = useState(0);
  const slide = useBlobUrl(() => api.studioSlide(doc.id, i + 1), "image/svg+xml", `${doc.id}:${i}`);
  const hasVideo = doc.assets?.includes("video.mp4");
  const video = useBlobUrl(hasVideo ? () => api.studioAsset(doc.id, "video.mp4") : null, "video/mp4", `${doc.id}:video`);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") setI((x) => Math.min(n - 1, x + 1));
      if (e.key === "ArrowLeft") setI((x) => Math.max(0, x - 1));
    };
    el.addEventListener("keydown", onKey);
    return () => el.removeEventListener("keydown", onKey);
  }, [n]);
  const follow = (sec: number) => {
    const st = doc.audio_starts ?? [];
    let k = 0;
    while (k + 1 < st.length && st[k + 1] <= sec) k++;
    setI(k);
  };
  const note = doc.slides?.[i]?.narration;
  return (
    <div ref={box} tabIndex={-1} className="outline-none">
      {hasVideo && (
        <div className="mb-5 overflow-hidden rounded-[16px] bg-ink">
          {video && video !== "error" ? (
            <video src={video} controls className="aspect-video w-full" onTimeUpdate={(e) => follow(e.currentTarget.currentTime)} />
          ) : (
            <p className="hint grid aspect-video place-items-center text-surface">{video === "error" ? t("불러오지 못했어요.") : t("불러오는 중...")}</p>
          )}
        </div>
      )}
      <div className="relative aspect-video overflow-hidden rounded-[16px] bg-surface shadow-[0_2px_12px_rgb(0_0_0/0.06)]">
        {slide && slide !== "error" && (
          // eslint-disable-next-line @next/next/no-img-element -- 인증 받은 blob URL(Next 이미지 최적화 대상이 아님)
          <img src={slide} alt={doc.slides?.[i]?.heading ?? ""} className="size-full object-contain" />
        )}
        <button type="button" onClick={() => setI(Math.max(0, i - 1))} disabled={i === 0} aria-label={t("이전")}
          className="mock-noprint absolute top-1/2 left-2 grid size-9 -translate-y-1/2 place-items-center rounded-full bg-surface/80 hover:bg-surface disabled:opacity-0">
          <Icon name="chevron-left" size={18} /></button>
        <button type="button" onClick={() => setI(Math.min(n - 1, i + 1))} disabled={i === n - 1} aria-label={t("다음")}
          className="mock-noprint absolute top-1/2 right-2 grid size-9 -translate-y-1/2 place-items-center rounded-full bg-surface/80 hover:bg-surface disabled:opacity-0">
          <Icon name="chevron-right" size={18} /></button>
      </div>
      <div data-ui className="mock-noprint mt-3 flex flex-wrap items-center gap-2">
        <span className="text-meta text-ink-muted tabular-nums">{i + 1} / {n}</span>
        <div className="flex gap-1">
          {Array.from({ length: n }, (_, k) => (
            <button key={k} type="button" onClick={() => setI(k)} aria-label={t("{n}번째 장", { n: k + 1 })}
              className={cn("h-1.5 rounded-full transition-all", k === i ? "w-6 bg-accent" : "w-1.5 bg-line hover:bg-ink-faint")} />
          ))}
        </div>
        <span className="ml-auto"><AssetButtons doc={doc} /></span>
      </div>
      {note && (
        <div className="mt-4 rounded-xl bg-sunken px-4 py-3">
          <div className="mb-1 text-micro text-ink-faint">{doc.kind === "video" ? t("내레이션") : t("발표자 노트")}</div>
          <p className="text-body leading-relaxed">{note}</p>
        </div>
      )}
    </div>
  );
}

function SlidePlayer({ slides, onOpenSource }: { slides: NonNullable<StudioDocOut["sections"]>; onOpenSource?: OpenSource }) {
  const t = useT();
  const [i, setI] = useState(0);
  const [rate, setRate] = useState(1);
  // 슬라이드마다 내레이션 한 줄: 제목 + 글머리 — 다 읽으면 다음 슬라이드로
  const texts = slides.map((s) => ({ text: [s.heading, ...s.lines.map((l) => l.text)].join(". ") }));
  const r = useReader(texts, rate, setI);
  const s = slides[i];
  return (
    <>
      <div className="relative aspect-video overflow-hidden rounded-[16px] bg-surface p-[6%]">
        <span className="absolute top-4 right-5 text-meta text-ink-faint tabular-nums">{i + 1} / {slides.length}</span>
        <h3 className="mb-[4%] font-serif text-[clamp(18px,3.2vw,32px)] font-semibold leading-tight">{s.heading}</h3>
        <ul className="flex flex-col gap-[2.5%]">
          {s.lines.map((ln, k) => (
            <li key={k} className="flex gap-2 text-[clamp(13px,1.8vw,19px)] leading-snug">
              <span className="mt-[0.45em] size-2 flex-none rounded-full bg-accent" />
              <span>{ln.text}<PageLink line={ln} onOpenSource={onOpenSource} /></span>
            </li>
          ))}
        </ul>
        <div className="absolute inset-x-0 bottom-0 h-1 bg-sunken"><div className="h-full bg-accent" style={{ width: `${((i + 1) / slides.length) * 100}%` }} /></div>
      </div>
      <div className="mt-4">
        {r.supported ? (
          <Controls playing={r.playing} onPlay={() => r.play(i)} onStop={r.stop} rate={rate} setRate={setRate}
            extra={(
              <span className="flex items-center gap-1">
                <button type="button" disabled={i === 0} onClick={() => { r.stop(); setI(i - 1); }} aria-label={t("이전")} className="grid size-8 place-items-center rounded-md hover:bg-sunken disabled:opacity-30"><Icon name="chevron-left" size={16} /></button>
                <button type="button" disabled={i === slides.length - 1} onClick={() => { r.stop(); setI(i + 1); }} aria-label={t("다음")} className="grid size-8 place-items-center rounded-md hover:bg-sunken disabled:opacity-30"><Icon name="chevron-right" size={16} /></button>
              </span>
            )} />
        ) : (
          <p className="hint">{t("이 브라우저는 소리 읽기를 지원하지 않습니다 — 대본으로 보세요.")}</p>
        )}
      </div>
    </>
  );
}

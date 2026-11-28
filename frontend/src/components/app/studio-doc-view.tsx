"use client";

// 스튜디오 결과물 보기(-7) — 학습 가이드·브리핑(글), 인포그래픽(카드 판, 인쇄), 오디오 개요(두 목소리 대화), 영상 개요(슬라이드 + 내레이션).
// 소리는 브라우저 음성 합성(speechSynthesis)으로 읽는다 — 서버 TTS·추가 비용 없음, 기기에 있는 한국어 목소리를 쓴다.
// 모든 자료 문장은 인용 검증을 통과한 것이고 원문 쪽(p.N)으로 간다. 검증에서 빠진 수는 ⓘ에 그대로 보인다.
import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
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
  return (
    <div className="studio-doc mx-auto max-w-reading px-6 py-8">
      <header data-ui className="mb-6 flex items-center gap-2">
        <h2 className="min-w-0 flex-1 font-serif text-title">{doc.title}</h2>
        <InfoTip label={t("근거 검증")}>
          <p>{t("자료 문장은 모두 원문과 대조를 통과한 것입니다. 통과하지 못해 뺀 문장: {n}", { n: doc.dropped })}</p>
        </InfoTip>
        <button type="button" onClick={() => window.print()} aria-label={t("인쇄")} title={t("인쇄")}
          className="mock-noprint grid size-8 place-items-center rounded-md border border-line hover:bg-sunken"><Icon name="file" size={15} /></button>
      </header>
      {doc.kind === "infographic" ? (
        <Infographic sections={sections} onOpenSource={onOpenSource} />
      ) : doc.kind === "audio" ? (
        <AudioPlayer lines={sections.flatMap((s) => s.lines)} onOpenSource={onOpenSource} />
      ) : doc.kind === "video" ? (
        <SlidePlayer slides={sections} onOpenSource={onOpenSource} />
      ) : (
        sections.map((s) => (
          <section key={s.heading} className="mb-8">
            <h3 className="mb-3 text-heading font-semibold">{s.heading}</h3>
            <ul className="flex flex-col gap-2.5">
              {s.lines.map((ln, i) => (
                <li key={i} className="text-body leading-relaxed">
                  {ln.label && <span className="mr-1.5 font-semibold">{ln.label}</span>}
                  {ln.text}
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
        <section key={i} className="relative rounded-[16px] border border-line bg-accent-soft p-5">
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
    <div data-ui className="mock-noprint mb-5 flex items-center gap-3 rounded-xl border border-line bg-surface px-4 py-3">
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
      <div className="relative aspect-video overflow-hidden rounded-[16px] border border-line bg-surface p-[6%]">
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

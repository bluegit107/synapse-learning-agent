"use client";

// 원문 PDF 뷰어 — PDF.js(Apache-2.0). 화면에 보이는 쪽만 그리고(연속 스크롤),
// 텍스트 레이어로 선택·찾기가 된다. 인용·개념·목차에서 "p.12"를 누르면 그 쪽으로 가서 원문 조각을 잠깐 밝힌다.
// pdf.js는 무거워서 이 컴포넌트가 처음 열릴 때만 불러온다(노트북 첫 로드에 넣지 않는다).
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { Icon } from "@/components/icon";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";

export interface ReaderTarget {
  page: number; // 1-기준
  anchor?: string | null;
  pageEnd?: number | null; // page에서 조각을 못 찾으면 여기까지 찾는다(1-기준)
  nonce: number; // 같은 쪽을 다시 눌러도 다시 간다
}

type PdfJs = typeof import("pdfjs-dist");
let pdfjsPromise: Promise<PdfJs> | null = null;

function loadPdfJs(): Promise<PdfJs> {
  // legacy 빌드 — 기본 빌드(pdfjs-dist 6)는 아주 새 JS(Map.getOrInsertComputed)를 써서 그보다 오래된 브라우저(조금 지난 Chrome·Safari,
  // 헤드리스 점검 브라우저)에서는 쪽이 하나도 안 그려졌다(2026-11-01 실측: 원문이 빈 흰 쪽). 같은 API, 넓은 브라우저 지원
  pdfjsPromise ??= (import("pdfjs-dist/legacy/build/pdf.mjs") as Promise<PdfJs>).then((pdfjs) => {
    // Turbopack이 워커를 별도 청크로 묶는다(node_modules/next/dist/docs — new Worker(new URL(...)))
    pdfjs.GlobalWorkerOptions.workerPort = new Worker(new URL("pdfjs-dist/legacy/build/pdf.worker.min.mjs", import.meta.url), {
      type: "module",
    });
    return pdfjs;
  });
  return pdfjsPromise;
}

const MIN_SCALE = 0.5;
const MAX_SCALE = 3;
const HIGHLIGHT_MS = 2600;
const PIN_MS = 1500;

// 텍스트 레이어는 조각(span) 사이 공백이 원문과 다를 때가 많다 — 공백을 다 빼고 비교한다
const squash = (s: string) => s.replace(/\s+/g, "").toLowerCase();

// 노트북 수업 화면이 쓰는 확장 — 없으면 예전과 같다:
//   renderOverlay(쪽) = 그 쪽 위에 겹쳐 그릴 것(필기·메모 층, 쪽 크기 기준 0~1 좌표) · onPage = 지금 보는 쪽 · barExtra = 위 막대 오른쪽 도구
export function PdfReader({
  sourceId, target, renderOverlay, onPage, barExtra,
}: {
  sourceId: string;
  target: ReaderTarget | null;
  renderOverlay?: (page: number) => ReactNode;
  onPage?: (page: number) => void;
  barExtra?: ReactNode;
}) {
  const t = useT();
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const scrollRef = useRef<HTMLDivElement>(null);
  const pageRefs = useRef<(HTMLDivElement | null)[]>([]);
  const rendered = useRef<Map<number, number>>(new Map()); // 쪽 → 그린 배율
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [pdfjs, setPdfjs] = useState<PdfJs | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [base, setBase] = useState<{ w: number; h: number } | null>(null); // 1배율 첫 쪽 크기
  const [scale, setScale] = useState<number | null>(null);
  const [current, setCurrent] = useState(1);
  const [pageInput, setPageInput] = useState("1");
  const onPageRef = useRef(onPage);
  useEffect(() => {
    onPageRef.current = onPage;
  }, [onPage]);

  // 문서 열기
  useEffect(() => {
    let cancelled = false;
    let task: { destroy: () => Promise<void> } | null = null; // pdf.js 6: 정리는 loading task가 한다
    setDoc(null);
    setError(null);
    setScale(null);
    rendered.current.clear();
    Promise.all([loadPdfJs(), api.documentFile(sourceId)])
      .then(async ([lib, bytes]) => {
        if (cancelled) return;
        const loading = lib.getDocument({ data: new Uint8Array(bytes) });
        task = loading;
        const d = await loading.promise;
        if (cancelled) return;
        const first = await d.getPage(1);
        const vp = first.getViewport({ scale: 1 });
        setPdfjs(lib);
        setBase({ w: vp.width, h: vp.height });
        setDoc(d);
      })
      .catch(() => !cancelled && setError(tRef.current(tk("원문을 열지 못했습니다."))));
    return () => {
      cancelled = true;
      void task?.destroy();
    };
  }, [sourceId]);   // t를 넣으면 언어를 바꿀 때마다 PDF를 다시 받는다(코드 리뷰 2026-10-12)

  // 처음엔 칸 너비에 맞춘다
  const fitWidth = useCallback(() => {
    const el = scrollRef.current;
    if (!el || !base) return;
    const w = el.clientWidth - 48;
    setScale(Math.min(MAX_SCALE, Math.max(MIN_SCALE, w / base.w)));
  }, [base]);
  useEffect(() => {
    if (base && scale === null) fitWidth();
  }, [base, scale, fitWidth]);

  // 원문 조각 찾기 — 앞 18자만 찾던 것을 조각 전체 → 앞·가운데·끝 토막 순으로. 텍스트 레이어와 파서의 공백·불릿이
  // 달라도 공백을 뺀 문자열로 비교한다. 찾은 위치에서 조각 길이만큼의 span들을 돌려준다.
  const findHit = useCallback((pageNo: number, anchor: string): HTMLSpanElement[] | null => {
    const host = pageRefs.current[pageNo - 1];
    if (!host) return null;
    const want = squash(anchor).slice(0, 80);
    if (want.length < 4) return null;
    const spans = Array.from(host.querySelectorAll<HTMLSpanElement>(".textLayer span"));
    // 앵커가 여러 조각(span)에 걸치므로 이어 붙인 문자열에서 찾고, 걸친 조각들을 밝힌다
    let joined = "";
    const starts: number[] = [];
    for (const sp of spans) {
      starts.push(joined.length);
      joined += squash(sp.textContent ?? "");
    }
    const frag = Math.min(24, want.length);
    const mid = Math.max(0, Math.floor(want.length / 2) - frag / 2);
    const tries: [string, number][] = [
      [want, 0],
      [want.slice(0, frag), 0],
      [want.slice(mid, mid + frag), mid],
      [want.slice(-frag), want.length - frag],
    ];
    for (const [needle, offset] of tries) {
      if (needle.length < Math.min(8, want.length)) continue;
      const i = joined.indexOf(needle);
      if (i < 0) continue;
      const at = Math.max(0, i - offset);
      const end = at + want.length;
      const hit = spans.filter((_, k) => starts[k] < end && (starts[k + 1] ?? joined.length) > at);
      if (hit.length) return hit;
    }
    return null;
  }, []);

  // 찾은 조각을 가운데로 — 위쪽 쪽들이 늦게 그려지며 높이가 바뀌어도 잠깐 그 자리를 지킨다(사용자가 스크롤하면 놓는다)
  const pin = useRef<{ el: HTMLElement; until: number } | null>(null);
  const flash = useCallback((hit: HTMLSpanElement[]) => {
    hit.forEach((sp) => sp.classList.add("rd-hl"));
    hit[0].scrollIntoView({ block: "center", behavior: "instant" });
    pin.current = { el: hit[0], until: Date.now() + PIN_MS };
    setTimeout(() => hit.forEach((sp) => sp.classList.remove("rd-hl")), HIGHLIGHT_MS);
  }, []);

  const inflight = useRef<Map<number, Promise<void>>>(new Map());
  const renderPage = useCallback(
    (pageNo: number): Promise<void> => {
      if (!doc || !pdfjs || scale === null) return Promise.resolve();
      if (rendered.current.get(pageNo) === scale) return inflight.current.get(pageNo) ?? Promise.resolve();
      rendered.current.set(pageNo, scale);
      const job = (async () => {
        const host = pageRefs.current[pageNo - 1];
        if (!host) return;
        const page = await doc.getPage(pageNo);
        const vp = page.getViewport({ scale });
        const dpr = window.devicePixelRatio || 1;
        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(vp.width * dpr);
        canvas.height = Math.floor(vp.height * dpr);
        canvas.style.width = `${vp.width}px`;
        canvas.style.height = `${vp.height}px`;
        const layer = document.createElement("div");
        layer.className = "textLayer";
        host.style.setProperty("--scale-factor", String(scale));
        host.style.setProperty("--total-scale-factor", String(scale));
        try {
          await page.render({
            canvas,
            viewport: vp,
            transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined,
          }).promise;
        } catch {
          rendered.current.delete(pageNo);   // 실패한 쪽은 다음에 다시 그린다 — 예전엔 '그림'으로 표시돼 빈칸으로 남았다
          return;
        }
        if (rendered.current.get(pageNo) !== scale) return; // 그리는 사이 배율이 바뀌었다
        host.replaceChildren(canvas, layer);
        await new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: layer, viewport: vp }).render();
        host.classList.add("ready");
      })();
      inflight.current.set(pageNo, job);
      return job;
    },
    [doc, pdfjs, scale],
  );

  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !doc || !base || scale === null) return;
    const release = () => {
      pin.current = null;
    };
    const ro = new ResizeObserver(() => {
      const p = pin.current;
      if (p && Date.now() < p.until) p.el.scrollIntoView({ block: "center", behavior: "instant" });
    });
    pageRefs.current.forEach((el) => el && ro.observe(el));
    root.addEventListener("wheel", release, { passive: true });
    root.addEventListener("touchstart", release, { passive: true });
    root.addEventListener("pointerdown", release);
    root.addEventListener("keydown", release);
    return () => {
      ro.disconnect();
      root.removeEventListener("wheel", release);
      root.removeEventListener("touchstart", release);
      root.removeEventListener("pointerdown", release);
      root.removeEventListener("keydown", release);
    };
  }, [doc, base, scale]);

  // 보이는 쪽만 그린다 + 지금 쪽 번호
  useEffect(() => {
    const root = scrollRef.current;
    if (!doc || !root || scale === null) return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          const n = Number((e.target as HTMLElement).dataset.page);
          if (e.isIntersecting) void renderPage(n);
        }
      },
      { root, rootMargin: "800px 0px" },
    );
    const spy = new IntersectionObserver(
      (entries) => {
        const top = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (top) {
          const n = Number((top.target as HTMLElement).dataset.page);
          setCurrent(n);
          setPageInput(String(n));
          onPageRef.current?.(n);
        }
      },
      { root, threshold: 0.5 },
    );
    pageRefs.current.forEach((el) => {
      if (el) {
        io.observe(el);
        spy.observe(el);
      }
    });
    return () => {
      io.disconnect();
      spy.disconnect();
    };
  }, [doc, scale, renderPage]);

  const job = useRef(0);
  const goTo = useCallback(
    async (pageNo: number, anchor?: string | null, pageEnd?: number | null) => {
      if (!doc) return;
      const clamp = (p: number) => Math.min(doc.numPages, Math.max(1, Math.round(p)));
      const n = clamp(pageNo);
      const host = pageRefs.current[n - 1];
      if (!host) return;
      const mine = ++job.current;
      pin.current = null;
      // 멀리 뛸 때는 바로 — 부드럽게 굴리면 지나가는 쪽들이 그려지며 높이가 바뀌어 덜 간다
      host.scrollIntoView({ block: "start", behavior: "instant" });
      if (!anchor) {
        void renderPage(n);
        return;
      }
      // 그 쪽에 없으면 범위 끝(page_end)까지 — 슬라이드 묶음 청크는 여러 쪽에 걸친다
      for (let p = n; p <= clamp(Math.max(n, pageEnd ?? n)); p++) {
        await renderPage(p);
        if (mine !== job.current) return; // 그사이 다른 곳으로 옮겼다
        const hit = findHit(p, anchor);
        if (hit) {
          flash(hit);
          return;
        }
      }
      pin.current = { el: host, until: Date.now() + PIN_MS }; // 못 찾으면 그 쪽 머리에 머문다
    },
    [doc, renderPage, findHit, flash],
  );

  // 바깥에서 "이 쪽으로"
  useEffect(() => {
    if (target && doc && scale !== null) void goTo(target.page, target.anchor, target.pageEnd);
  }, [target, doc, scale, goTo]);

  const zoom = (f: number) => setScale((s) => (s === null ? s : Math.min(MAX_SCALE, Math.max(MIN_SCALE, +(s * f).toFixed(2)))));

  if (error) return <p className="error-text nb-pad">{error}</p>;
  const pages = doc?.numPages ?? 0;
  return (
    <div className="rd-pdf">
      <div className="rd-bar">
        <form
          className="rd-page"
          onSubmit={(e) => {
            e.preventDefault();
            goTo(Number(pageInput) || current);
          }}
        >
          <input
            value={pageInput}
            onChange={(e) => setPageInput(e.target.value.replace(/\D/g, ""))}
            aria-label={t("쪽 번호")}
            inputMode="numeric"
          />
          <span className="hint">/ {pages || "–"}</span>
        </form>
        <span className="rd-bar-gap" />
        <button type="button" className="icon-btn" onClick={() => zoom(1 / 1.15)} aria-label={t("축소")} title={t("축소")}>
          <Icon name="minus" />
        </button>
        <span className="rd-zoom hint">{scale ? `${Math.round(scale * 100)}%` : ""}</span>
        <button type="button" className="icon-btn" onClick={() => zoom(1.15)} aria-label={t("확대")} title={t("확대")}>
          <Icon name="plus" />
        </button>
        <button type="button" className="icon-btn" onClick={fitWidth} aria-label={t("너비 맞춤")} title={t("너비 맞춤")}>
          <Icon name="maximize" />
        </button>
        {barExtra}
      </div>
      <div className="rd-scroll" ref={scrollRef}>
        {!doc || !base || scale === null ? (
          <p className="hint nb-pad">{t("원문을 여는 중...")}</p>
        ) : (
          Array.from({ length: pages }, (_, i) => (
            <div key={i} className="rd-sheet-wrap" style={{ width: base.w * scale, minHeight: base.h * scale }}>
              <div
                ref={(el) => {
                  pageRefs.current[i] = el;
                }}
                data-page={i + 1}
                className="rd-sheet"
                style={{ width: base.w * scale, minHeight: base.h * scale }}
                aria-label={t("{n}쪽@@page", { n: i + 1 })}
              />
              {renderOverlay?.(i + 1)}
            </div>
          ))
        )}
      </div>
    </div>
  );
}

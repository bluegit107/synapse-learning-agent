"use client";

import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { useConsented } from "@/components/consent-notice";
import { api, ApiError, isConsentRequired } from "@/lib/api";
import { useProcessing } from "@/lib/processing";
import { type T, useT } from "@/i18n";

// 업로드 폼 — /upload 페이지와 노트북의 '자료 추가' 창이 같이 쓴다. 제약은 올리기 전에 알리고, 어긋나면 올리기 전에 거부한다 — 올린 뒤 에러는 늦다.
// 백엔드 제약과 같아야 한다: app/core/parsing.SUPPORTED_TYPES, app/api/documents.MAX_UPLOAD_BYTES
const EXTENSIONS = ["pdf", "docx", "txt", "md", "markdown"];
const MAX_BYTES = 20 * 1024 * 1024;
// 끌어오는 중에는 파일 이름을 볼 수 없고 MIME만 보인다. 비어 있으면(.md 등) 놓은 뒤 확장자로 판단한다
const MIME_OK = new Set([
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "text/plain",
  "text/markdown",
  "text/x-markdown",
  "",
]);

type ItemState =
  | { kind: "queued" }
  | { kind: "uploading"; fraction: number }
  | { kind: "done"; sourceId: string; duplicate: boolean }
  | { kind: "rejected"; reason: string }
  | { kind: "failed"; reason: string };

interface Item {
  key: string;
  file: File;
  state: ItemState;
}

const mb = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)}MB`; // 한도 근처(20.0 vs 20.03)가 같아 보이지 않게 한 자리까지

// 노트북 자료 올리기도 같은 검사를 쓴다(11-28 회귀 점검 — 노트북 업로드가 실패를 보이지 않던 것)
export function precheck(file: File, t: T): string | null {
  const ext = file.name.includes(".") ? file.name.split(".").pop()!.toLowerCase() : "";
  if (!EXTENSIONS.includes(ext)) return t("지원하지 않는 형식입니다(.{ext}) — PDF·DOCX·TXT·MD만 올릴 수 있습니다", { ext: ext || "?" });
  if (file.size > MAX_BYTES) {
    return t("{size} — 한도 20MB를 넘습니다. 교재처럼 큰 PDF는 장(chapter) 단위로 나눠 올려 주세요", { size: mb(file.size) });
  }
  if (file.size === 0) return t("빈 파일입니다");
  return null;
}

export function uploadFailReason(err: unknown, t: T): string {
  return isConsentRequired(err)
    ? t("AI 처리 동의가 필요합니다")
    : err instanceof ApiError && err.status !== 0
      ? err.message
      : t("올리지 못했습니다(네트워크)");
}

interface Props {
  navigateOnSingle?: boolean; // 파일 하나를 새로 올리면 그 문서의 목차·비용 확인 화면으로 간다(페이지). 창에서는 머문다
  onUploaded?: () => void; // 한 파일이 올라갈 때마다 — 자료 목록 새로고침용
  initialFiles?: File[]; // 자료 패널에 끌어다 놓은 파일 — 창이 열리자마자 올린다
}

export function UploadForm({ navigateOnSingle = true, onUploaded, initialFiles }: Props) {
  const t = useT();
  const router = useRouter();
  const pathname = usePathname();
  const consented = useConsented();
  const { refresh } = useProcessing();
  const fileRef = useRef<HTMLInputElement>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [drag, setDrag] = useState<"none" | "ok" | "bad">("none");
  const running = useRef(false);

  const busy = items.some((i) => i.state.kind === "uploading" || i.state.kind === "queued");

  // 올리는 중에 탭을 닫으면 브라우저가 한 번 묻는다("업로드 중 이탈"). 화면 이동은 괜찮다 — 전송은 계속된다
  useEffect(() => {
    if (!busy) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [busy]);

  const update = (key: string, state: ItemState) =>
    setItems((all) => all.map((i) => (i.key === key ? { ...i, state } : i)));

  // 한 번에 하나씩 올린다 — 서버 처리 큐도 문서 단위로 돈다. 올리는 중에 더 추가하거나 다시 시도하면 줄 뒤에 붙는다
  const queue = useRef<{ item: Item; openAfter: boolean }[]>([]);
  async function drain() {
    if (running.current) return;
    running.current = true;
    while (queue.current.length) {
      const { item, openAfter } = queue.current.shift()!;
      update(item.key, { kind: "uploading", fraction: 0 });
      try {
        const res = await api.uploadDocumentWithProgress(item.file, (fraction) => update(item.key, { kind: "uploading", fraction }));
        update(item.key, { kind: "done", sourceId: res.source_id, duplicate: res.deduplicated });
        refresh(); // 처리 완료 알림·배지가 이 문서를 지켜보게
        onUploaded?.();
        // 파일 하나만 새로 올렸으면 이전처럼 그 문서의 목차·비용 확인 화면으로 간다
        if (navigateOnSingle && openAfter && !res.deduplicated && !queue.current.length) router.push(`/documents/${res.source_id}`);
      } catch (err) {
        const reason = uploadFailReason(err, t);
        update(item.key, { kind: "failed", reason });
      }
    }
    running.current = false;
  }

  function enqueue(list: Item[], openAfter: boolean) {
    for (const item of list) {
      update(item.key, { kind: "queued" });
      queue.current.push({ item, openAfter });
    }
    drain();
  }

  function addFiles(files: FileList | File[]) {
    const fresh: Item[] = [...files].map((file, i) => {
      const reason = precheck(file, t);
      return {
        key: `${file.name}-${file.size}-${file.lastModified}-${Date.now()}-${i}`,
        file,
        state: reason ? { kind: "rejected", reason } : { kind: "queued" },
      };
    });
    setItems((all) => [...all.filter((i) => i.state.kind !== "rejected"), ...fresh]);
    const accepted = fresh.filter((i) => i.state.kind === "queued");
    if (accepted.length) enqueue(accepted, fresh.length === 1 && !running.current);
  }

  // 동의 전에는 올릴 수 없다 — 하지만 영역은 반응해야 한다. 이전에는 조용히 비활성이라 "드래그·클릭이 안 된다"로 보였다
  const askConsent = () => router.push(`/consent?next=${encodeURIComponent(pathname)}`);

  // 패널에 놓은 파일은 한 번만 넘겨받는다
  const took = useRef(false);
  useEffect(() => {
    if (took.current || !initialFiles?.length) return;
    took.current = true;
    if (consented) addFiles(initialFiles);
    // addFiles는 렌더마다 새로 만들어지지만 여기서는 처음 한 번만 부른다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialFiles, consented]);

  function onDragOver(e: DragEvent) {
    e.preventDefault();
    e.stopPropagation(); // React 이벤트는 포털을 거쳐도 부모(자료 칸)로 올라간다 — 같은 파일이 두 번 올라갔다
    if (!consented) return setDrag("bad");
    const types = [...e.dataTransfer.items].filter((it) => it.kind === "file").map((it) => it.type);
    setDrag(types.length && types.every((type) => MIME_OK.has(type)) ? "ok" : "bad");
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    e.stopPropagation();
    setDrag("none");
    if (!consented) return askConsent();
    if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files);
  }

  return (
    <>
      <div
        className={`dropzone${drag === "ok" ? " over" : ""}${drag === "bad" ? " reject" : ""}`}
        onDragOver={onDragOver}
        onDragLeave={() => setDrag("none")}
        onDrop={onDrop}
        onClick={() => (consented ? fileRef.current?.click() : askConsent())}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key !== "Enter" && e.key !== " ") return;
          e.preventDefault();
          if (consented) fileRef.current?.click();
          else askConsent();
        }}
      >
        {/* 가운데 버튼 = 이 컴퓨터의 파일 선택 창(<input type=file> — 브라우저가 OS 파일 탐색기를 연다) */}
        <span className="dropzone-icon" aria-hidden><Icon name="upload" size={22} /></span>
        <p className="dropzone-title">
          {!consented
            ? t("먼저 AI 처리 동의가 필요합니다 — 눌러서 내용 확인")
            : drag === "bad"
              ? t("지원하지 않는 형식이 섞여 있습니다")
              : t("파일을 여기에 끌어다 놓거나 눌러서 고르세요")}
        </p>
        <p className="hint">
          {t("PDF · DOCX · TXT · MD · 파일당 최대 20MB · 여러 개 한 번에")}
          {/* 처리 순서 안내는 툴팁으로(화면 글은 최소) */}
          <InfoTip>{t("올리면 먼저 목차(원문 구조)를 확인하고 예상 비용을 보여줍니다(비용 없음). 확인을 누르면 핵심 개념 추출 → 관계·카드 생성이 진행되고, 끝난 부분부터 바로 볼 수 있습니다. 다른 화면으로 가도 처리는 계속되고, 끝나면 알려드립니다.")}</InfoTip>
        </p>
        <input
          ref={fileRef}
          type="file"
          multiple
          hidden
          accept=".pdf,.docx,.txt,.md,.markdown"
          onChange={(e) => {
            if (e.target.files?.length) addFiles(e.target.files);
            e.target.value = ""; // 같은 파일을 다시 고를 수 있게
          }}
        />
      </div>

      {items.length > 0 && (
        <ul className="upload-list">
          {items.map((it) => (
            <UploadRow key={it.key} item={it} onRetry={() => enqueue([it], false)} />
          ))}
        </ul>
      )}

    </>
  );
}

function UploadRow({ item, onRetry }: { item: Item; onRetry: () => void }) {
  const t = useT();
  const s = item.state;
  return (
    <li className={`upload-item ${s.kind}`}>
      <div className="upload-item-head">
        <span className="upload-name">{item.file.name}</span>
        <span className="hint">{mb(item.file.size)}</span>
      </div>
      {s.kind === "uploading" && (
        <div className="doc-progress-bar" role="progressbar" aria-valuenow={Math.round(s.fraction * 100)} aria-label={t("업로드 진행률")}>
          <span style={{ width: `${Math.max(3, s.fraction * 100)}%` }} />
        </div>
      )}
      <p className={s.kind === "rejected" || s.kind === "failed" ? "upload-note bad" : "upload-note hint"}>
        {s.kind === "queued" && t("차례를 기다리는 중")}
        {s.kind === "uploading" && (s.fraction < 1 ? t("올리는 중 {pct}%", { pct: Math.round(s.fraction * 100) }) : t("서버에 저장하는 중"))}
        {s.kind === "done" &&
          (s.duplicate ? (
            <>
              {t("이미 처리된 문서입니다")} · <Link href={`/documents/${s.sourceId}`}>{t("기존 문서로 이동")}</Link>
            </>
          ) : (
            <>
              {t("올렸습니다 — 목차를 확인하는 중")} · <Link href={`/documents/${s.sourceId}`}>{t("문서 보기")}</Link>
            </>
          ))}
        {(s.kind === "rejected" || s.kind === "failed") && s.reason}
        {s.kind === "failed" && (
          <button type="button" className="btn-ghost" onClick={onRetry}>
            {t("다시 시도")}
          </button>
        )}
      </p>
    </li>
  );
}


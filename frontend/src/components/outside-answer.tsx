"use client";

// 자료 밖 보충 — 문서 근거 답(QAAnswer) 아래의 두 번째 블록. 섞이지 않게 모양부터 다르다:
// 옅은 바탕·점선 테두리·"자료 밖" 머리, 접을 수 있다. 일반 설명은 번호가 없고(근거로 세지 않음), 웹은 W번호 → 아래 링크.
// 출처 칩·링크 목록은 Perplexity의 답 출처 표시를 따른다.
// 새 화면([data-ui])에서는 ui-reset이 legacy 클래스의 여백·테두리를 지우므로 같은 모양을 유틸리티로도 준다(12-05: 글이 칸 끝에 붙었다).
import { Icon } from "@/components/icon";
import { InfoTip } from "@/components/info-tip";
import { useT } from "@/i18n";
import type { SupplementOut, WebSourceOut } from "@/lib/types";

function host(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function OutsideAnswer({ supplement, webSources }: { supplement: SupplementOut[]; webSources: WebSourceOut[] }) {
  const t = useT();
  if (supplement.length === 0) return null;
  const web = supplement.some((s) => s.kind === "web");
  const number = new Map(webSources.map((w, i) => [w.ref, i + 1]));
  return (
    <details className="qa-outside mt-3.5 rounded-lg border border-dashed border-line-strong bg-sunken px-5 pt-3.5 pb-4" open>
      <summary className="qa-outside-head flex items-center gap-1.5">
        <Icon name={web ? "globe" : "lightbulb"} size={14} />
        <span>{web ? t("자료 밖 · 웹") : t("자료 밖 · 일반 설명")}</span>
        <InfoTip label={t("자료 밖 보충")}>
          <p>{web ? t("올린 자료가 아니라 웹 검색 결과에서 가져온 내용입니다. 문장마다 검색 발췌와 대조했습니다.") : t("올린 자료가 아니라 일반적인 지식으로 덧붙인 설명입니다. 근거 번호가 없고, 시험 범위와 다를 수 있습니다.")}</p>
        </InfoTip>
      </summary>
      <p className="qa-outside-text mt-2.5 leading-[1.75]">
        {supplement.map((s, i) => (
          <span key={i}>
            {s.text}
            {s.refs.map((r) =>
              number.has(r) ? (
                <a key={r} href={`#web-${number.get(r)}`} className="qa-ref web ml-[3px] inline-grid h-[18px] min-w-[18px] place-items-center rounded-full border border-line-strong px-1" aria-label={t("웹 출처 {n}", { n: number.get(r) ?? "" })}>
                  {number.get(r)}
                </a>
              ) : null,
            )}{" "}
          </span>
        ))}
      </p>
      {webSources.length > 0 && (
        <ol className="qa-web-sources mt-3 grid gap-2 border-t border-line pt-2.5">
          {webSources.map((w, i) => (
            <li key={w.ref} id={`web-${i + 1}`}>
              <span className="qa-ref web static mt-[3px] inline-grid h-[18px] min-w-[18px] flex-none place-items-center rounded-full border border-line-strong px-1">{i + 1}</span>
              <a href={w.url} target="_blank" rel="noopener noreferrer" title={w.snippet}>
                <span className="qa-web-title">{w.title}</span>
                <span className="qa-web-host">{host(w.url)}</span>
              </a>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}

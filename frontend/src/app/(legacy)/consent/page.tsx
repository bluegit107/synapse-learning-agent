"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { RequireAuth } from "@/components/require-auth";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { tk, useI18n } from "@/i18n";
import { safeNext } from "@/lib/safe-next";

// AI 처리 동의. 동의 기록은 append-only이고(consents) 문구 버전이 바뀌면 다시 받는다.
// 서버가 전부 로컬 모델이면(consent.local) "이 서버 밖으로 나가지 않는다" 문구 — 버전도 따로라서, 나중에 외부 AI 서비스로
// 바뀌면 이 동의는 효력이 없고 외부 전송 문구로 다시 받는다(2026-10-14: 온프레미스인데 "OpenRouter(미국)로 보냄"이 보이던 것).
function ConsentForm() {
  const { t, locale } = useI18n();
  const { consent, refreshConsent } = useAuth();
  const router = useRouter();
  const [next, setNext] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const n = new URLSearchParams(window.location.search).get("next");
    const safe = safeNext(n, window.location.origin);
    if (safe) setNext(safe);
  }, []);

  if (!consent) return <p className="hint">{t("불러오는 중...")}</p>;

  async function answer(granted: boolean) {
    if (!consent) return;
    setBusy(true);
    setError(null);
    try {
      await api.setConsent(granted, consent.required_version);
      await refreshConsent();
      if (granted && next) router.replace(next);
    } catch {
      setError(tk("저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요."));
    } finally {
      setBusy(false);
    }
  }

  const items = (
    <ul>
      <li>{t("문서 본문 조각(개념 정리·카드·퀴즈·모의고사·학습 자료를 만들고 인용을 확인하는 데 필요한 부분만)")}</li>
      <li>{t("질문하기에 입력한 질문과, 답을 만들기 위해 찾은 문서 조각")}</li>
      <li>{t("검색용 임베딩을 만들 문서 조각")}</li>
      <li>{t("수업 녹음 음성 — 글로 옮기는 데만 씁니다. 음성 파일은 이 서버에 남기지 않습니다")}</li>
      <li>{t("모의고사를 만들 때 올린 족보의 글과 출제 경향 메모 — 족보 파일은 저장하지 않습니다")}</li>
      <li>{t("자료 밖 보충이 필요할 때 질문에서 만든 웹 검색어")}</li>
    </ul>
  );

  return (
    <div className="consent-doc">
      {consent.local ? (
        <>
          <p>
            {t("Synapse는 올린 문서에서 핵심 개념·관계·복습 카드를 만들고 질문에 답하기 위해 문서 내용과 질문을 AI 모델로 처리합니다. 이 서버는 로컬 모델로 설정되어 있어 문서와 질문이 이 서버 밖의 AI 서비스로 나가지 않습니다. 동의하지 않으면 이 기능들은 꺼지고, 이미 만든 문서·카드의 열람과 복습만 할 수 있습니다.")}
          </p>
          <h2>{t("처리하는 것")}</h2>
          {items}
          <h2>{t("처리하는 곳")}</h2>
          <ul>
            <li>{t("이 서버가 지정한 로컬 모델 서버 — 외부 AI 서비스로 보내지 않습니다")}</li>
            <li>{t("서버 설정이 외부 AI 서비스로 바뀌면 이 동의는 효력이 없고, 그때 무엇을 어디로 보내는지 다시 안내합니다")}</li>
          </ul>
          <h2>{t("철회")}</h2>
          <p>
            {t("언제든 이 화면에서 철회할 수 있습니다. 철회하면 AI 처리 기능이 꺼지고 진행 중이던 문서 처리도 확인 대기로 돌아갑니다. 자세한 내용은")}{" "}
            <Link href="/privacy">{t("개인정보 처리 안내")}</Link>
            {t("를 보세요.")}
          </p>
        </>
      ) : (
        <>
          <p>
            {t("Synapse는 올린 문서에서 핵심 개념·관계·복습 카드를 만들고 질문에 답하기 위해, 문서 내용 일부와 질문을 외부 AI 서비스로 보냅니다. 동의하지 않으면 이 기능들은 꺼지고, 이미 만든 문서·카드의 열람과 복습만 할 수 있습니다.")}
          </p>
          <h2>{t("보내는 것")}</h2>
          {items}
          <p className="hint">{t("이메일·이름 같은 계정 정보는 보내지 않습니다.")}</p>
          <h2>{t("받는 곳")}</h2>
          <ul>
            <li>{t("OpenRouter(미국) — 요청을 AI 모델 제공사로 전달하는 중계 서비스")}</li>
            <li>{t("OpenRouter가 연결하는 모델 제공사 — 요청을 처리하는 데만 쓰입니다")}</li>
          </ul>
          <p className="hint">{t("기능을 쓸 때마다 암호화된 연결(HTTPS)로 보냅니다. 받는 곳의 보관은 각 회사의 정책을 따르고, Synapse는 돌려받은 결과만 저장합니다.")}</p>
          <h2>{t("철회")}</h2>
          <p>
            {t("언제든 이 화면에서 철회할 수 있습니다. 철회하면 진행 중이던 문서 처리도 외부로 보내기 전에 멈추고 확인 대기로 돌아갑니다. 이미 보낸 요청은 되돌릴 수 없습니다. 자세한 내용은")}{" "}
            <Link href="/privacy">{t("개인정보 처리 안내")}</Link>
            {t("를 보세요.")}
          </p>
        </>
      )}
      <p className="hint">
        {t("안내 버전 {version} · 현재 상태: {state}", {
          version: consent.required_version,
          state: consent.granted ? t("동의함") : t("동의하지 않음"),
        })}
        {consent.created_at &&
          " " +
            t("({date} 기록)", {
              date: new Date(consent.created_at).toLocaleString(locale === "en" ? "en-US" : "ko-KR"),
            })}
      </p>
      <div className="consent-actions">
        {consent.granted ? (
          <>
            {next && (
              <Link className="btn" href={next}>
                {t("돌아가기")}
              </Link>
            )}
            <button type="button" className="btn-secondary" disabled={busy} onClick={() => answer(false)}>
              {t("동의 철회")}
            </button>
          </>
        ) : (
          <button type="button" className="btn" disabled={busy} onClick={() => answer(true)}>
            {busy ? t("저장 중...") : t("동의하고 계속하기")}
          </button>
        )}
      </div>
      {error && <p className="error-text" role="alert">{t(error)}</p>}
    </div>
  );
}

function ConsentTitle() {
  const { t } = useI18n();
  const { consent } = useAuth();
  return <h1>{consent?.local ? t("AI 처리 동의") : t("외부 AI 전송 동의")}</h1>;
}

export default function ConsentPage() {
  return (
    <RequireAuth>
      <ConsentTitle />
      <ConsentForm />
    </RequireAuth>
  );
}

"use client";

// 설정(2026-10-25) — 옛 계정 시트(위 막대 오른쪽)를 화면으로 옮겼다: 화면 언어·밝기 · 계정 · 기록과 안내.
// 시트는 글자 길이에 따라 줄이 깨졌다 — 여기서는 한 줄 = 이름(왼쪽) + 조작(오른쪽)으로 고정한다.
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { ReactNode } from "react";
import { Icon, type IconName } from "@/components/icon";
import { UsageSection } from "@/components/settings/usage-section";
import { Segmented } from "@/components/ui/tabs";
import { tk, useI18n } from "@/i18n";
import { useAuth } from "@/lib/auth-context";
import { useTheme, type ThemePref } from "@/lib/theme";

const THEME_LABEL: Record<ThemePref, string> = { system: tk("자동"), light: tk("밝게"), dark: tk("어둡게") };

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-micro font-medium text-ink-faint">{title}</h2>
      <div className="divide-y divide-line rounded-lg border border-line bg-surface">{children}</div>
    </section>
  );
}

function Row({ label, children }: { label: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex min-h-14 items-center justify-between gap-4 px-5 py-3">
      <span className="min-w-0 truncate text-ui">{label}</span>
      <span className="shrink-0">{children}</span>
    </div>
  );
}

function LinkRow({ href, icon, label }: { href: string; icon: IconName; label: string }) {
  return (
    <Link href={href} className="flex min-h-14 items-center gap-3 px-5 py-3 text-ui text-ink no-underline transition-colors hover:bg-sunken/60">
      <Icon name={icon} size={16} className="text-ink-muted" />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      <Icon name="chevron-right" size={16} className="text-ink-faint" />
    </Link>
  );
}

export default function SettingsPage() {
  const { locale, setLocale, t } = useI18n();
  const [theme, setTheme] = useTheme();
  const { user, logout } = useAuth();
  const router = useRouter();

  return (
    <div data-ui className="mx-auto max-w-reading space-y-10 py-6">
      <h1 className="font-serif text-display">{t("설정")}</h1>

      <Group title={t("화면")}>
        <Row label={t("언어")}>
          <Segmented label={t("언어")} value={locale} onChange={setLocale}
            options={[{ value: "ko", label: "한국어" }, { value: "en", label: "English" }]} />{/* i18n-ignore 언어 이름은 그 언어로 */}
        </Row>
        <Row label={t("밝기")}>
          <Segmented label={t("밝기")} value={theme} onChange={setTheme}
            options={(["system", "light", "dark"] as const).map((p) => ({ value: p, label: t(THEME_LABEL[p]) }))} />
        </Row>
      </Group>

      {user && (
        <Group title={t("계정")}>
          <Row label={user.display_name ?? user.email}>
            <span className="text-meta text-ink-muted">{user.display_name ? user.email : null}</span>
          </Row>
          <LinkRow href="/consent" icon="shield" label={t("AI 처리 동의")} />
          <button
            type="button"
            className="flex min-h-14 w-full items-center gap-3 px-5 py-3 text-left text-ui text-ink transition-colors hover:bg-sunken/60"
            onClick={async () => {
              await logout();
              router.replace("/login");
            }}
          >
            <Icon name="logout" size={16} className="text-ink-muted" />
            {t("로그아웃")}
          </button>
        </Group>
      )}

      <Group title={t("사용량")}>
        <UsageSection />
      </Group>

      <Group title={t("기록과 안내")}>
        {/* 실행 기록 — 학습 도우미가 질문마다 한 일(도구·근거·검증·비용) — 로비·노트북 대화도 여기 남는다 */}
        <LinkRow href="/runs" icon="timeline" label={t("실행 기록")} />
        <LinkRow href="/privacy" icon="file" label={t("개인정보 처리 안내")} />
      </Group>
    </div>
  );
}

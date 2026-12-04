"use client";

// 위 막대 — 새 껍데기와 옛 화면이 같은 막대를 쓴다(일관성, 2026-10-31). 지시를 그대로 잇는다:
// 가운데 기준 폭(양끝에 붙이지 않음) · 라인 아이콘 탭(로비·복습) · 선택 표시가 미끄러짐 · 복습 배지 · 밝기 토글 · 설정 버튼 · 로고 호버 회전.
// 서재·목표 탭은 뺐다(2026-10-31): 배우는 길·그래프는 노트북 안, 노트북 밖 자료(/library)·일정(/tasks)은 로비에서 들어간다.
// 복습 탭도 뺐다(2026-11-01): 전체 복습은 오른쪽 복습 단추(배지 = 지금 복습할 카드) → 오늘 복습·전체 기록, 노트북 안 복습 탭은 그 노트북 현황.
//   탭이 로비 하나뿐이라 탭 줄 대신 로고가 로비로 간다.
// 일정 탭을 더했다(2026-11-30 관리자): 로비 아래 일정 + 수업 시간표 → /schedule(로비 옆).
// 노트북처럼 넓은 작업 화면은 wide(양끝까지) + 경로(노트북 이름)·화면별 도구(녹음 등)를 받는다. 문장형 안내 없이 툴팁만.
import { LayoutGroup, MotionConfig, motion } from "motion/react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { Icon, type IconName } from "@/components/icon";
import { Tooltip, TooltipProvider } from "@/components/ui/overlay";
import { tk, useT } from "@/i18n";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { cn } from "@/lib/cn";
import { useProcessing } from "@/lib/processing";
import { setThemePref, useIsDark } from "@/lib/theme";

const TABS: { href: string; label: string; icon: IconName }[] = [
  { href: "/", label: tk("로비"), icon: "home" },
  { href: "/schedule", label: tk("일정"), icon: "calendar" },
];

function activeTab(pathname: string): string | null {
  if (pathname === "/" || pathname.startsWith("/n/")) return "/";
  if (pathname.startsWith("/review")) return "/review";
  if (pathname.startsWith("/schedule") || pathname.startsWith("/tasks")) return "/schedule";
  if (["/consent", "/privacy", "/login", "/register", "/settings", "/runs"].some((p) => pathname.startsWith(p))) return null;
  return "/";   // 서재(/library)·자료 관리는 로비에서 들어가는 화면
}

export function IconButton({ label, onClick, href, active, children }: {
  label: string; onClick?: () => void; href?: string; active?: boolean; children: ReactNode;
}) {
  const cls = cn("grid size-9 place-items-center rounded-md transition-colors hover:bg-sunken hover:text-ink",
    active ? "bg-sunken text-ink" : "text-ink-muted");
  return (
    <Tooltip content={label}>
      {href ? (
        <Link href={href} aria-label={label} className={cls}>{children}</Link>
      ) : (
        <button type="button" onClick={onClick} aria-label={label} aria-pressed={active} className={cls}>{children}</button>
      )}
    </Tooltip>
  );
}

export function AppBar({ crumbs, actions, wide = false }: { crumbs?: ReactNode; actions?: ReactNode; wide?: boolean }) {
  const t = useT();
  const dark = useIsDark();
  const pathname = usePathname();
  const { user } = useAuth();
  const { processing } = useProcessing();
  const [due, setDue] = useState(0);
  useEffect(() => {
    if (!user) return;
    api.dueCards(500).then((c) => setDue(c.length), () => setDue(0));
  }, [user, pathname]);   // 화면을 옮길 때마다 다시 센다(복습을 마치고 돌아오면 줄어 있게)
  if (!user) return null;
  const current = activeTab(pathname);
  const compact = !!crumbs; // 노트북처럼 경로가 있으면 탭 글자는 넓은 화면에서만

  return (
    <MotionConfig reducedMotion="user">
      <TooltipProvider>
        <header data-ui className="sticky top-0 z-30 h-16 bg-paper/85 backdrop-blur-md [view-transition-name:syn-nav]">
          <div className={cn("flex h-full items-center gap-3", wide ? "px-4" : "mx-auto max-w-page px-4 sm:px-6")}>
            <Link href="/" className="group flex flex-none items-center gap-2" aria-label={t("로비")}>
              <span aria-hidden className="size-6 transition-transform duration-(--dur-slow) ease-soft group-hover:rotate-45"
                style={{ background: "var(--syn-brand-mark) center / contain no-repeat" }} />
              <span className={cn("font-serif text-heading tracking-tight", compact ? "hidden xl:inline" : "hidden sm:inline")}>Synapse</span>
            </Link>
            <LayoutGroup id="appbar">
              <nav className="flex items-center gap-0.5" aria-label={t("주 메뉴")}>
                {TABS.map((l) => {
                  const active = current === l.href;
                  const badge = l.href === "/" ? processing : l.href === "/review" ? due : 0;
                  return (
                    <Link key={l.href} href={l.href} aria-current={active ? "page" : undefined} title={t(l.label)}
                      className={cn("relative flex h-9 items-center gap-2 rounded-full px-3 text-ui transition-colors duration-(--dur-fast) ease-soft",
                        active ? "text-ink" : "text-ink-muted hover:text-ink")}>
                      {active && (
                        <motion.span layoutId="appbar-active" transition={{ type: "spring", stiffness: 500, damping: 40 }}
                          className="absolute inset-0 rounded-full bg-surface shadow-[0_1px_3px_rgb(0_0_0/0.08)]" />
                      )}
                      <span className="relative flex items-center gap-2">
                        <Icon name={l.icon} size={16} />
                        <span className={compact ? "hidden 2xl:inline" : "hidden md:inline"}>{t(l.label)}</span>
                        {badge > 0 && (
                          <span className={cn("grid h-[18px] min-w-[18px] place-items-center rounded-full px-1 text-[11px] font-semibold tabular-nums",
                            l.href === "/review" ? "bg-state-due text-on-accent" : "bg-sunken text-ink-muted")}
                            title={l.href === "/review" ? t("복습할 카드 {n}장", { n: badge }) : t("처리 중인 문서 {n}개", { n: badge })}>
                            {badge > 99 ? "99+" : badge}
                          </span>
                        )}
                      </span>
                    </Link>
                  );
                })}
              </nav>
            </LayoutGroup>
            {crumbs && <div className="flex min-w-0 items-center gap-2 border-l border-line pl-3 text-ui text-ink-muted">{crumbs}</div>}
            <div className="ml-auto flex flex-none items-center gap-1">
              {actions}
              <Tooltip content={due > 0 ? t("복습할 카드 {n}장", { n: due }) : t("복습")}>
                <Link href="/review" aria-label={t("복습")} aria-current={pathname.startsWith("/review") ? "page" : undefined}
                  className={cn("flex h-9 items-center gap-1.5 rounded-md px-2 text-ink-muted transition-colors hover:bg-sunken hover:text-ink",
                    pathname.startsWith("/review") && "bg-sunken text-ink")}>
                  <Icon name="repeat" size={17} />
                  {due > 0 && (
                    <span className="grid h-[18px] min-w-[18px] place-items-center rounded-full bg-state-due px-1 text-[11px] font-semibold text-on-accent tabular-nums">
                      {due > 99 ? "99+" : due}
                    </span>
                  )}
                </Link>
              </Tooltip>
              <IconButton label={dark ? t("밝게") : t("어둡게")} onClick={() => setThemePref(dark ? "light" : "dark")}>
                <Icon name={dark ? "sun" : "moon"} size={17} />
              </IconButton>
              <IconButton label={t("설정")} href="/settings" active={pathname.startsWith("/settings")}><Icon name="settings" size={17} /></IconButton>
            </div>
          </div>
        </header>
      </TooltipProvider>
    </MotionConfig>
  );
}

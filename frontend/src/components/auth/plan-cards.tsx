"use client";

// 요금제 카드 — 로그인 화면(고르기만)과 코드 입력 화면(고르면 계정에 남김)이 같이 쓴다. 정보는 lib/plans.ts.
// 지금 열려 있는 것은 Beta(이용 코드)뿐이다. Plus·Pro는 '준비 중' — 고르면 관심 표시로만 남는다(결제 없음).
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { PLANS, type PlanId } from "@/lib/plans";

export function PlanCards({ value, onChange, className }: { value: PlanId; onChange: (id: PlanId) => void; className?: string }) {
  const t = useT();
  return (
    <div data-ui role="radiogroup" aria-label={t("요금제")} className={cn("grid gap-3 sm:grid-cols-3", className)}>
      {PLANS.map((p, i) => {
        const on = value === p.id;
        return (
          <button
            key={p.id}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => onChange(p.id)}
            style={{ animationDelay: `${60 * i}ms` }}
            className={cn(
              "group flex animate-pop-in flex-col rounded-lg border bg-surface p-4 text-left transition-[border-color,transform,box-shadow] duration-(--dur-base) ease-soft",
              "hover:-translate-y-0.5 hover:border-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus",
              on ? "border-accent shadow-lift" : "border-line",
            )}
          >
            <span className="flex items-center gap-2">
              <span className={cn("grid size-7 place-items-center rounded-md", on ? "bg-accent-soft text-accent" : "bg-sunken text-ink-muted")}>
                <Icon name={p.icon} size={15} />
              </span>
              <span className="text-ui font-semibold text-ink">{p.name}</span>
              <span className={cn("ml-auto rounded-full px-2 py-0.5 text-micro", p.available ? "bg-accent-soft text-accent" : "bg-sunken text-ink-muted")}>
                {t(p.tag)}
              </span>
            </span>
            <span className="mt-3 flex items-baseline gap-1">
              <span className="font-serif text-title text-ink tabular-nums">{p.price}</span>
              {p.period && <span className="text-meta text-ink-muted">/ {t(p.period)}</span>}
            </span>
            <ul className="mt-3 flex flex-col gap-1.5">
              {p.features.map((f) => (
                <li key={f} className="flex items-start gap-1.5 text-meta text-ink-muted">
                  <Icon name="check" size={13} className={cn("mt-[3px] flex-none", on ? "text-accent" : "text-ink-faint")} />
                  <span>{t(f)}</span>
                </li>
              ))}
            </ul>
            <span className={cn("mt-4 flex items-center gap-1.5 text-meta", on ? "text-accent" : "text-ink-faint")}>
              <span className={cn("grid size-4 place-items-center rounded-full border", on ? "border-accent bg-accent text-on-accent" : "border-line-strong")}>
                {on && <Icon name="check" size={10} />}
              </span>
              {on ? t("선택됨") : t("선택")}
            </span>
          </button>
        );
      })}
    </div>
  );
}

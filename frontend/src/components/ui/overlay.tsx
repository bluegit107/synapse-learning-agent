"use client";

// 위에 뜨는 것들: 시트(옆·아래)·대화상자·팝오버·툴팁. 그림자는 여기서만 쓴다.
// Radix가 포털로 body에 그리므로 내용 상자에 data-ui를 직접 단다(새 화면 초기화를 받게).
// 열림·닫힘 움직임은 CSS 키프레임(theme.css) — Radix가 닫힘 애니메이션이 끝날 때까지 기다린다.
import { Dialog, Popover as RxPopover, Tooltip as RxTooltip } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { Icon } from "@/components/icon";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";

const overlay = "fixed inset-0 z-40 bg-ink/20 backdrop-blur-[2px] data-[state=open]:animate-fade-in data-[state=closed]:animate-fade-out";

/** 옆(오른쪽)이나 아래에서 올라오는 시트 — 업로드·설정·근거 보기처럼 맥락을 잃지 않고 잠깐 여는 일 */
export function Sheet({ open, onOpenChange, title, description, side = "right", children, footer, trigger }: {
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  side?: "right" | "bottom";
  children: ReactNode;
  footer?: ReactNode;
  trigger?: ReactNode;
}) {
  const t = useT();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {trigger && <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>}
      <Dialog.Portal>
        <Dialog.Overlay className={overlay} />
        <Dialog.Content
          data-ui
          className={cn(
            "fixed z-50 flex flex-col bg-surface shadow-lift outline-none",
            side === "right"
              ? "inset-y-0 right-0 w-full max-w-md border-l border-line data-[state=open]:animate-sheet-in-right data-[state=closed]:animate-sheet-out-right"
              : "inset-x-0 bottom-0 max-h-[85vh] rounded-t-xl border-t border-line data-[state=open]:animate-sheet-in-bottom data-[state=closed]:animate-sheet-out-bottom",
          )}
        >
          <header className="flex items-start justify-between gap-4 border-b border-line px-6 py-5">
            <div className="space-y-1">
              <Dialog.Title className="font-serif text-heading">{title}</Dialog.Title>
              {description
                ? <Dialog.Description className="text-meta text-ink-muted">{description}</Dialog.Description>
                : <Dialog.Description className="sr-only">{title}</Dialog.Description>}
            </div>
            <Dialog.Close className="-mr-2 grid size-8 place-items-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink" aria-label={t("닫기")}>
              <Icon name="x" size={18} />
            </Dialog.Close>
          </header>
          <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
          {footer && <footer className="flex justify-end gap-2 border-t border-line px-6 py-4">{footer}</footer>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** 가운데 대화상자 — 되돌릴 수 없는 확인처럼 짧은 결정만 */
export function Modal({ open, onOpenChange, title, description, children, footer }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer: ReactNode;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className={overlay} />
        <Dialog.Content
          data-ui
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-[calc(100%-2rem)] max-w-sm -translate-x-1/2 -translate-y-1/2",
            "rounded-xl border border-line bg-surface p-6 shadow-lift outline-none",
            "data-[state=open]:animate-pop-in data-[state=closed]:animate-pop-out",
          )}
        >
          <Dialog.Title className="font-serif text-heading">{title}</Dialog.Title>
          {description
            ? <Dialog.Description className="mt-2 text-ui text-ink-muted">{description}</Dialog.Description>
            : <Dialog.Description className="sr-only">{title}</Dialog.Description>}
          {children && <div className="mt-4">{children}</div>}
          <div className="mt-6 flex justify-end gap-2">{footer}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function Popover({ trigger, children, align = "center", className }: {
  trigger: ReactNode;
  children: ReactNode;
  align?: "start" | "center" | "end";
  className?: string;
}) {
  return (
    <RxPopover.Root>
      <RxPopover.Trigger asChild>{trigger}</RxPopover.Trigger>
      <RxPopover.Portal>
        <RxPopover.Content
          data-ui
          align={align}
          sideOffset={8}
          className={cn(
            "z-50 w-72 rounded-lg border border-line bg-surface p-4 shadow-pop outline-none",
            "data-[state=open]:animate-pop-in data-[state=closed]:animate-pop-out",
            className,
          )}
        >
          {children}
        </RxPopover.Content>
      </RxPopover.Portal>
    </RxPopover.Root>
  );
}

export function TooltipProvider({ children }: { children: ReactNode }) {
  return <RxTooltip.Provider delayDuration={350} skipDelayDuration={150}>{children}</RxTooltip.Provider>;
}

export function Tooltip({ content, children, side = "top" }: {
  content: ReactNode;
  children: ReactNode;
  side?: ComponentProps<typeof RxTooltip.Content>["side"];
}) {
  return (
    <RxTooltip.Root>
      <RxTooltip.Trigger asChild>{children}</RxTooltip.Trigger>
      <RxTooltip.Portal>
        <RxTooltip.Content
          data-ui
          side={side}
          sideOffset={6}
          className="z-50 max-w-60 rounded-md bg-ink px-2.5 py-1.5 text-meta text-paper shadow-pop data-[state=delayed-open]:animate-fade-in data-[state=closed]:animate-fade-out"
        >
          {content}
        </RxTooltip.Content>
      </RxTooltip.Portal>
    </RxTooltip.Root>
  );
}

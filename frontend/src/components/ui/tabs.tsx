"use client";

// 보기 전환 두 가지.
//  - Segmented: 같은 내용을 다르게 보기(문서 지도 | 내 이해 | 겹쳐 보기). 선택 표시가 미끄러져 옮겨 간다.
//  - Tabs: 다른 내용으로 넘어가기(경로 | 지도). 밑줄 표시가 미끄러진다.
// 둘 다 Radix(키보드 화살표·aria)를 쓰고, 표시 막대만 motion layoutId로 움직인다.
import { LayoutGroup, motion } from "motion/react";
import { Tabs as RxTabs, ToggleGroup } from "radix-ui";
import { useId, type ReactNode } from "react";
import { cn } from "@/lib/cn";

const spring = { type: "spring", stiffness: 520, damping: 40, mass: 0.8 } as const;

export interface SegmentOption<V extends string> {
  value: V;
  label: ReactNode;
}

export function Segmented<V extends string>({ value, onChange, options, label, className }: {
  value: V;
  onChange: (v: V) => void;
  options: SegmentOption<V>[];
  label: string;
  className?: string;
}) {
  const group = useId();
  return (
    <LayoutGroup id={group}>
      <ToggleGroup.Root
        type="single"
        value={value}
        onValueChange={(v) => v && onChange(v as V)}
        aria-label={label}
        className={cn("inline-flex rounded-md border border-line bg-sunken p-0.5", className)}
      >
        {options.map((o) => (
          <ToggleGroup.Item
            key={o.value}
            value={o.value}
            className={cn(
              "relative h-8 rounded-[7px] px-3 text-meta font-medium text-ink-muted outline-none",
              "transition-colors duration-(--dur-fast) ease-soft hover:text-ink data-[state=on]:text-ink",
              "focus-visible:ring-2 focus-visible:ring-focus",
            )}
          >
            {value === o.value && (
              <motion.span layoutId="seg" transition={spring} className="absolute inset-0 rounded-[7px] border border-line bg-surface" />
            )}
            <span className="relative">{o.label}</span>
          </ToggleGroup.Item>
        ))}
      </ToggleGroup.Root>
    </LayoutGroup>
  );
}

export function Tabs<V extends string>({ value, onChange, options, label, className }: {
  value: V;
  onChange: (v: V) => void;
  options: SegmentOption<V>[];
  label: string;
  className?: string;
}) {
  const group = useId();
  return (
    <LayoutGroup id={group}>
      <RxTabs.Root value={value} onValueChange={(v) => onChange(v as V)}>
        <RxTabs.List aria-label={label} className={cn("flex gap-6 border-b border-line", className)}>
          {options.map((o) => (
            <RxTabs.Trigger
              key={o.value}
              value={o.value}
              className={cn(
                "relative -mb-px pb-2.5 pt-1 text-ui text-ink-muted outline-none",
                "transition-colors duration-(--dur-fast) ease-soft hover:text-ink data-[state=active]:text-ink",
                "focus-visible:text-ink",
              )}
            >
              {o.label}
              {value === o.value && (
                <motion.span layoutId="tab" transition={spring} className="absolute inset-x-0 -bottom-px h-0.5 rounded-full bg-accent" />
              )}
            </RxTabs.Trigger>
          ))}
        </RxTabs.List>
      </RxTabs.Root>
    </LayoutGroup>
  );
}

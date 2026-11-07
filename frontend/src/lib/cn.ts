// 클래스 합치기 — 뒤에 온 유틸리티가 같은 속성의 앞 것을 이긴다(tailwind-merge). 부품의 기본 클래스를 호출부가 덮어쓸 때 쓴다.
// 우리 테마의 이름(글 크기 text-body·폭 max-w-reading 등)을 알려 줘야 text-body(크기)와 text-ink(색)를 서로 지우지 않는다.
import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

const merge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["display", "title", "heading", "body", "ui", "meta", "micro"],
      container: ["reading", "page"],
      radius: ["sm", "md", "lg", "xl"],
    },
  },
});

export function cn(...inputs: ClassValue[]): string {
  return merge(clsx(inputs));
}

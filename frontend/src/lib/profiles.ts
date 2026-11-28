// 자료 유형 = 공부 방식(11-28 v2, 백엔드 core/profiles) — 이름과 설명. 판별은 백엔드가 결정적 신호로 하고, 틀리면 여기서 바꾼다.
// 공부 방식에 따라 개념 뽑기 지시·모의고사 기본 문항 구성이 달라지고, 언어형은 표현 목록으로 정리한다.
import { tk } from "@/i18n";
import type { DocProfile } from "./types";

export const PROFILES: DocProfile[] = ["concept", "procedure", "memorize", "language"];

export const PROFILE_LABEL: Record<DocProfile, string> = {
  concept: tk("이해형"),
  procedure: tk("풀이·절차형"),
  memorize: tk("암기형"),
  language: tk("언어형"),
};

export const PROFILE_HINT: Record<DocProfile, string> = {
  concept: tk("원리·기전·원인과 결과·비교를 이해하는 자료 — 경제·생물·개념 위주 강의"),
  procedure: tk("식·유도·계산이나 알고리즘·코드의 단계를 따라가 적용하는 자료 — 수학·물리·시스템 프로그래밍"),
  memorize: tk("용어·구조·분류·연대를 정확히 기억하는 자료 — 해부·약리·역사"),
  language: tk("표현과 어휘를 외워 꺼내 쓰는 자료 — 외국어"),
};

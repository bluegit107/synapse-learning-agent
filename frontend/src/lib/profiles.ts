// 자료 유형(학습 도메인 프로필) — 이름과 설명. 판별은 백엔드(core/profiles)가 결정적 신호로 한다.
import { tk } from "@/i18n";
import type { DocProfile } from "./types";

export const PROFILES: DocProfile[] = ["theory", "engineering", "quantitative", "history", "language"];

export const PROFILE_LABEL: Record<DocProfile, string> = {
  theory: tk("이론·개념형"),
  engineering: tk("공학·절차형"),
  quantitative: tk("수리형"),
  history: tk("역사·지리형"),
  language: tk("언어 습득형"),
};

export const PROFILE_HINT: Record<DocProfile, string> = {
  theory: tk("생물·경제·사회과학처럼 기전과 원인-결과를 이해하는 자료"),
  engineering: tk("CS·공학처럼 구성요소와 절차를 익히는 자료"),
  quantitative: tk("물리·수학처럼 식과 유도, 적용 조건을 익히는 자료"),
  history: tk("역사·지리처럼 사건·시대·장소와 인과를 익히는 자료"),
  language: tk("외국어처럼 표현과 어휘를 외워 꺼내 쓰는 자료"),
};

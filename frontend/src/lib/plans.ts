// 요금제 표시 정보 — 로그인·코드 입력 화면의 요금제 카드가 쓴다. 이름·가격·문구는 이 파일만 고치면 된다.
// 결제는 아직 붙지 않았다: 지금 실제로 열리는 것은 베타(이용 코드)뿐이고, Plus·Pro는 "준비 중"으로 관심만 받는다
// (고른 값은 계정의 requested_plan에 남는다 — backend user_settings, alembic 0030).
import { tk } from "@/i18n";
import type { IconName } from "@/components/icon";

export type { PlanId } from "./plan-choice";
import type { PlanId } from "./plan-choice";

export interface Plan {
  id: PlanId;
  name: string;
  price: string; // 표시용 — 확정 전 예정가
  period: string | null;
  tag: string;
  icon: IconName;
  available: boolean; // false = 준비 중(결제 미연결)
  features: string[];
}

export const PLANS: Plan[] = [
  {
    id: "beta",
    name: "Beta",
    price: "₩0",
    period: null,
    tag: tk("이용 코드"),
    icon: "sparkle",
    available: true,
    features: [tk("노트북 · 자료 처리"), tk("수업 녹음 · 필기"), tk("근거 답 · 퀴즈 · 복습"), tk("AI 사용량 기본 한도")],
  },
  {
    id: "plus",
    name: "Plus",
    price: "₩9,900",
    period: tk("월"),
    tag: tk("준비 중"),
    icon: "layers",
    available: false,
    features: [tk("Beta의 모든 기능"), tk("AI 사용량 5배"), tk("긴 녹음 전사")],
  },
  {
    id: "pro",
    name: "Pro",
    price: "₩19,900",
    period: tk("월"),
    tag: tk("준비 중"),
    icon: "star",
    available: false,
    features: [tk("Plus의 모든 기능"), tk("AI 사용량 20배"), tk("우선 처리")],
  },
];

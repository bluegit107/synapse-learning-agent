// 노트북 아이콘(2026-11-30 관리자: "첫 글자 대신 라인 아이콘, 자동이 비싸면 사용자가 고치게") — 노트북에 색은 쓰지 않는다.
// 자동 = 이름 키워드 규칙(LLM 없음, 비용 0). 맞는 규칙이 없으면 책. 사용자가 고르면 collections.icon(alembic 0040)에 저장한다.
import type { IconName } from "@/components/icon";

/** 고를 수 있는 아이콘 — 고르는 창의 순서 그대로. */
export const NOTEBOOK_ICONS: IconName[] = [
  "book", "graduation", "cpu", "code", "brain", "sigma", "calculator", "atom", "flask", "dna", "leaf",
  "stethoscope", "heart", "landmark", "languages", "pen", "scale", "briefcase", "chart", "palette", "music",
  "globe", "lightbulb", "target",
];

// 위에서부터 먼저 맞는 규칙. 한국어 과목명과 영어 과목명 둘 다.
const RULES: [RegExp, IconName][] = [
  [/딥러닝|머신러닝|기계학습|인공지능|신경망|\bai\b|deep learning|machine learning|neural/i, "brain"],   // i18n-ignore
  [/프로그래밍|코딩|알고리즘|자료구조|소프트웨어|웹|파이썬|자바|programming|algorithm|software|python|java/i, "code"],   // i18n-ignore
  [/운영체제|컴퓨터|시스템|네트워크|데이터베이스|아키텍처|회로|operating system|computer|network|database|architecture/i, "cpu"],   // i18n-ignore
  [/통계|확률|statistic|probability/i, "chart"],   // i18n-ignore
  [/미적분|선형대수|대수|해석학|수학|기하|이산|calculus|algebra|math|geometry/i, "sigma"],   // i18n-ignore
  [/회계|재무|계산|accounting|finance/i, "calculator"],   // i18n-ignore
  [/물리|역학|양자|전자기|physics|mechanics|quantum/i, "atom"],   // i18n-ignore
  [/화학|약리|약학|chemistry|pharmac/i, "flask"],   // i18n-ignore
  [/유전|분자|생화학|genetic|molecular|biochem/i, "dna"],   // i18n-ignore
  [/생물|생명|생태|환경|biology|ecology|environment/i, "leaf"],   // i18n-ignore
  [/해부|진료|임상|의학|간호|치의|의대|치대|anatomy|clinical|medicine|nursing|dental/i, "stethoscope"],   // i18n-ignore
  [/생리|심장|physiology|cardio/i, "heart"],   // i18n-ignore
  [/역사|한국사|세계사|고고|history/i, "landmark"],   // i18n-ignore
  [/영어|일본어|중국어|독일어|프랑스어|스페인어|언어|회화|문법|토익|토플|english|japanese|chinese|language|grammar|toeic|toefl/i, "languages"],   // i18n-ignore
  [/문학|글쓰기|작문|국어|논술|literature|writing/i, "pen"],   // i18n-ignore
  [/법|행정|정책|law|legal|policy/i, "scale"],   // i18n-ignore
  [/경영|경제|마케팅|창업|business|economics|marketing/i, "briefcase"],   // i18n-ignore
  [/디자인|미술|예술|design|\bart\b/i, "palette"],   // i18n-ignore
  [/음악|music/i, "music"],   // i18n-ignore
  [/지리|국제|외교|geography|international/i, "globe"],   // i18n-ignore
];

export function guessNotebookIcon(name: string): IconName {
  return RULES.find(([re]) => re.test(name))?.[1] ?? "book";
}

/** 저장된 아이콘(아는 이름일 때만) → 없으면 이름으로 고른 것. */
export function notebookIcon(col: { name: string; icon?: string | null }): IconName {
  return col.icon && (NOTEBOOK_ICONS as string[]).includes(col.icon) ? (col.icon as IconName) : guessNotebookIcon(col.name);
}

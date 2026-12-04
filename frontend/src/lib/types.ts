// 백엔드 계약(backend/app/schemas.py)을 그대로 옮긴 타입.
// 백엔드가 schemas.py를 바꾸면 이 파일도 같이 바꾼다(절차).

export type CardType = "recall" | "cloze" | "mcq";
//: 4종 → 7종 (IS_A 분류 / SEQUENCE 과정·순서 / USED_FOR 용도)
export type DocProfile = "concept" | "procedure" | "memorize" | "language"; // 공부 방식(11-28 v2)
// CAUSES·LOCATED_IN: 학습 골격 관계 — 원인 → 결과, 장소
export type Predicate = "REQUIRES" | "RELATED_TO" | "PART_OF" | "CONTRADICTS" | "IS_A" | "SEQUENCE" | "USED_FOR" | "CAUSES" | "LOCATED_IN";
export type EntityType = "concept" | "person" | "event" | "organization";
export type CohortKind = "weak" | "isolated" | "healthy";

// 이용 권한(alembic 0030) — 계정은 누구나 만들지만 코드를 등록한 계정만 기능을 쓴다. required=false면 게이트가 꺼진 환경(개발)
export interface AccessOut {
  required: boolean;
  active: boolean;
  plan: string | null;
  expires_at: string | null;
}

export interface UserOut {
  id: string;
  email: string;
  display_name: string | null;
  locale?: "ko" | "en"; // 화면 언어 — 프로필에서 바꾼다
  access?: AccessOut;
  requested_plan?: "beta" | "plus" | "pro" | null; // 고른 요금제(결제 전 관심 표시)
  is_admin?: boolean; // 관리 화면 링크(ADMIN_EMAILS, -8)
}

export interface AuthProvidersOut {
  google: boolean;
  password: boolean; // 개발 환경에서만 true
  registration?: boolean; // false = 공개 시연 — 회원가입 링크를 숨긴다
  access_codes?: boolean; // true = 가입 뒤 이용 코드를 등록해야 기능을 쓴다
}

export interface ConsentOut {
  kind: "llm_third_party";
  granted: boolean; // 현재 문구 버전 기준으로 유효한 동의인가
  version: string | null;
  required_version: string;
  created_at: string | null;
  local?: boolean; // 이 서버의 AI 처리가 전부 로컬 모델(외부 전송 0)
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export interface UploadResponse {
  source_id: string;
  deduplicated: boolean;
  status: string;
}

//: pending → (구조 파싱) → awaiting_confirmation → indexing(stage: concepts → relations) → ready
export type DocumentStatus = "pending" | "awaiting_confirmation" | "indexing" | "ready" | "failed" | "cancelled";
export type DocumentStage = "structure" | "concepts" | "relations" | "done";

export interface SourceProgressOut {
  stage: DocumentStage | null;
  chunks_total: number;
  chunks_done: number;
  concepts: number;
  map_done?: boolean; // 개념 지도를 반영했다 — 그 뒤로 카드 수가 정해진다
  cards_total: number;
  cards_done: number;
  sections_total?: number; // 개념 지도 절 수 — 절이 끝날 때마다 sections_done·concepts_found·recent_concepts가 는다
  sections_done?: number;
  concepts_found?: number;
  recent_concepts?: string[];
  enrich?: "running" | "done" | "stopped" | null; // 'ready' 뒤 카드·설명 채우기(DECISIONS 0054)
  explain_total?: number;
  explain_done?: number;
  spent_usd?: number; // 처리 중 실제 누적 비용(런타임 상한용) — 추정치가 아니다
  pages_total?: number; // 쪽 비전 전사 대상 쪽 수(그림·수식·깨진 쪽)
  pages_done?: number;
  fraction?: number | null; // 0~1 시간 가중 진행률(과거 처리 속도 기반, 백엔드 계산)
  eta_seconds?: number | null; // 남은 시간 추정(초)
}

// 문서 프로필(core/doc_profile) — 분야·수준·대상·가르치는 방식·학습 목표·용어집. 이후 생성 프롬프트에 들어간다
export interface DocumentBrief {
  field: string;
  level: "intro" | "intermediate" | "advanced";
  audience: string;
  persona: string;
  goals: string[];
  glossary: { term: string; gloss: string }[];
}

// 과금 전 비용 추정(core/cost.CostPlan) — 추정치이지 청구 금액이 아니다
export interface CostEstimate {
  chunks: number;
  atoms: number;
  concepts: number; // 개념 지도 개념 수 어림
  cards: number; // 카드 수 어림(개념 × 1.6) — 카드는 'ready' 뒤에 만든다
  usd: number;
  breakdown: Record<string, number>;
  fits_cap: boolean;
  cap_usd: number | null;
  vision_pages?: number; // 이미지로 다시 읽을 쪽 수(쪽 진단)
}

export interface SourceDocumentOut {
  id: string;
  filename: string;
  status: DocumentStatus | string;
  lang: string | null;
  created_at: string;
  atomic_count: number;
  error: string | null;
  progress: SourceProgressOut;
  estimate: CostEstimate | null;
  warning: string | null; // scanned_suspect | over_cap | over_cap_confirmed | cost_cap_reached | cost_cap_confirmed
  section_count: number;
  file_type?: string | null; // pdf면 PDF 뷰어, 그 외 텍스트 뷰어
  page_count?: number | null;
  profile?: DocProfile | null; // 자료 유형
  profile_confidence?: number | null;
  profile_source?: "auto" | "user" | null;
  collection_id?: string | null;   // 자료 묶음(폴더형) — null = 미분류
  week?: number | null;            // 노트북 안 주차
  position?: number | null;        // 노트북 안에서 끌어 정한 순서(0027) — 없으면 올린 순서
  doc_profile?: DocumentBrief | null; // 문서 프로필(문서 처리 v2 ②) — 처리 중 한 번 만든다
}

export interface CollectionOut {
  id: string;
  name: string;
  position: number;
  doc_count: number;
  icon?: string | null; // 라인 아이콘(0040) — 없으면 lib/notebook-icon이 이름으로 고른다
}

export interface SectionNodeOut {
  id: string;
  title: string;
  level: number;
  order: number;
  atomic_count: number;
  concept_count: number;
  page?: number | null; // 원문 쪽(1-기준)
  children: SectionNodeOut[];
}

export interface DocumentStructureOut {
  source_id: string;
  filename: string;
  status: string;
  progress: SourceProgressOut;
  sections: SectionNodeOut[];
}

export interface RelationReviewOut {
  id: string;
  subject_id: string;
  subject: string;
  object_id: string;
  object: string;
  predicate: Predicate;
  direction_check: string;
  evidence_atomic_id: string | null;
}

// 원자문서의 원문 위치(DECISIONS 0054 — 원자문서는 화면에 보이지 않는 내부 색인). 옛 주소 /open?atom=을 노트북 원문 쪽으로 옮길 때만
export interface AtomicLocationOut {
  id: string;
  title: string;
  source_id: string;
  source_filename: string | null;
  page?: number | null; // 원문 쪽(1-기준)
  anchor_text?: string | null;
}

export interface QAClaimOut {
  text: string;
  source_ids: string[];
}

export interface QASourceOut {
  id: string; // 원자문서
  title: string;
  source_id: string;
  source_filename: string;
  section_path: string[];
  entity_id: string | null; // 이 근거의 대표 개념 — 그래프에서 보기
  page?: number | null; // 원문 쪽(1-기준) — "p.12" → 원문 뷰어
  anchor_text?: string | null;
  page_end?: number | null; // 뷰어가 page에서 못 찾으면 여기까지 찾는다(학습 도우미 답)
}


// 학습 도우미 에이전트 — 도구로 근거를 모으고, 인용 검증을 지난 문장만 답한다
export interface AssistantClaimOut {
  text: string;
  source_ids: string[];
  tool_refs: string[]; // T1… 학습 기록(도구 관찰) 근거 — trace의 ref와 같다
  support?: number | null; // 인용 검증 유사도 — 화면에는 수치를 보이지 않는다(실행 기록용)
  confidence?: "high" | "medium" | null; // 확신도 점 두 단계
}

export interface AssistantStepOut {
  step: number;
  ref: string; // T1 또는 S1,S2(자료 검색) — 실패한 호출은 ""
  tool: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  summary: string;
  latency_ms: number;
}

export interface AssistantResponse {
  answer: string;
  grounded: boolean;
  rejected_count: number;
  claims: AssistantClaimOut[];
  sources: QASourceOut[];
  trace: AssistantStepOut[];
  steps: number;
  // cancelled(사용자 중단) · deadline(시간 상한) · budget(호출 수 상한) — 모은 근거로 낸 부분 답
  stop_reason: "done" | "max_steps" | "error" | "fallback" | "cancelled" | "deadline" | "budget" | string;
  proposals: PlanSuggestion[]; // 이번 실행에서 에이전트가 낸 제안(승인 대기)
  run_id?: string | null; // = tool_calls.session_id(실행 기록 묶음)
  llm_calls?: number;
  session_id?: string | null; // 질문 세션(질문칸의 대화) — 다음 질문에 그대로 보내면 같은 대화로 묶인다(B1)
  // 자료 밖 보충 — 문서 근거(claims)와 섞지 않는 두 번째 블록
  outside?: "none" | "general" | "web" | string;
  supplement?: SupplementOut[];
  web_sources?: WebSourceOut[];
  // 로비가 개념 질문을 노트북으로 넘김 — '그 노트북에서 묻기' 버튼
  notebook_suggestion?: { collection_id: string; name: string; question: string } | null;
  // 이번 5시간 창의 상위 모델 질문을 다 써서 빠른 모델로 답했다 — 답 위에 한 줄
  light_model?: boolean;
  light_resets_at?: string | null;
}

// 자료 밖 보충 문장 — general(일반 설명, 근거로 세지 않음) | web(W번호 발췌와 대조해 통과)
export interface SupplementOut {
  text: string;
  kind: "general" | "web";
  refs: string[]; // W1…
  support?: number | null;
}

export interface WebSourceOut {
  ref: string;
  title: string;
  url: string;
  snippet: string;
}

// 실행 기록 — 질문 1건 = 한 행. 다시 열기는 LLM 호출 없이 저장된 응답을 그대로 그린다
export interface AssistantRunSummary {
  id: string;
  session_id: string | null;
  question: string;
  grounded: boolean;
  stop_reason: string;
  claims: number;
  rejected: number;
  tools: number;
  llm_calls: number;
  cost_usd: number;
  latency_ms: number;
  created_at: string;
}

export interface AssistantRunPage {
  items: AssistantRunSummary[];
  next_before: string | null;
}

export interface AssistantToolCall {
  step: number;
  tool: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  error: string | null;
  summary: string | null;
  latency_ms: number;
}

export interface AssistantEvidence {
  ref: string;
  kind: "atom" | "tool" | string;
  step: number | null;
  tool: string | null;
  atom_id: string | null;
  title: string | null;
  source_id: string | null;
  source_filename: string | null;
  page: number | null; // 1-기준
  summary: string | null;
  cited: boolean;
}

export interface AssistantRejected {
  text: string;
  refs: string[];
  reason: string; // unknown_ref | no_ref | numbers_mismatch | weak_support | unknown_source | no_citation
  support: number | null;
}

export interface AssistantRunDetail extends AssistantRunSummary {
  answer: string | null;
  steps: number;
  models: string[];
  prompt_tokens: number;
  completion_tokens: number;
  error: string | null;
  tool_calls: AssistantToolCall[];
  evidence: AssistantEvidence[];
  rejected_claims: AssistantRejected[];
  response: AssistantResponse | null;
}

export interface AssistantSession {
  id: string;
  title: string;
  runs: number;
  created_at: string;
  updated_at: string;
}

// 제안 큐(0040) — 에이전트는 적재만, 사용자가 추가·무시
export interface PlanOp {
  op: string;
  target: string;
  title: string;
  due_date: string | null;
  notes: string | null;
  source: TaskLink | null;
  entity: TaskLink | null;
  milestone: TaskLink | null;
}

export interface PlanSuggestion {
  id: string;
  kind: string;
  status: "pending" | "applied" | "dismissed" | "expired";
  ops: PlanOp[];
  reason: Record<string, unknown>;
  created_at: string;
  decided_at: string | null;
  task_ids: string[];
}

export interface CardDue {
  id: string;
  question: string;
  answer: string;
  card_type: CardType;
  distractors: string[] | null;
  due: string;
  retrievability: number | null;
  intervals: Record<string, number>; // 평가(1~4)별 다음 간격(초) — 버튼에 표시
  context: string | null; // 카드가 묻는 개념 이름(DECISIONS 0054) — 개념이 없는 카드(언어 표현)는 근거 원자문서 제목
  // 근거 보기 — 노트북(collection_id)의 원본 문서(source_id) 그 쪽(page, 1-기준)
  source_id: string | null;
  page: number | null;
  collection_id: string | null;
  //: 표시용 기계번역(미검증). 있으면 UI는 반드시 "기계번역, 미검증"을 함께 보여준다
  display_translation: {
    lang: string;
    question: string;
    answer: string;
    distractors: string[] | null;
  } | null;
  feedback?: "up" | "down" | null; // 이 카드에 남긴 👍/👎
}

export interface CohortOut {
  community: number;
  kind: CohortKind;
  label: string;
  size: number;
  card_count: number;
  avg_fragility: number;
  weak_card_count: number;
  isolated_count: number;
  priority: number;
  computed_at: string;
  // 주제별 학습 진척(카드 단위): 새 / 학습 중 / 익숙함(FSRS 안정도 ≥ 21일)
  new_card_count?: number;
  learning_card_count?: number;
  mature_card_count?: number;
}

export interface IsolatedNodeOut {
  entity_id: string;
  name: string;
  pagerank: number;
  atomic_ids: string[];
}

export interface ReviewSessionOut {
  session_id: string;
  source: "cohort" | "due" | "isolated" | "scoped";
  card_ids: string[];
}

// 복습 허브 — 범위 퀴즈. 범위는 겹쳐 좁힌다(문서 ∧ 개념 = 그 문서의 그 단원)
export interface ScopedSessionIn {
  source_id?: string | null;
  collection_id?: string | null;
  entity_ids?: string[] | null;
  due_only?: boolean;
  limit?: number;
}

// 카드 상태 분포 — 그래프와 같은 기준(새 카드·취약·학습 중·익숙함). due_now = 지금 복습할 카드
export interface CardBucketsOut {
  total: number;
  new: number;
  weak: number;
  learning: number;
  mature: number;
  due_now: number;
}

export interface DocumentReviewStatsOut extends CardBucketsOut {
  source_id: string;
  filename: string;
  collection_id: string | null;
  reviews: number;
  correct: number;
  // 카드 품질 측정값 — 처음 푼 판단의 정답 수 · 👍/👎 · 👎 이유별 수
  first_tries: number;
  first_correct: number;
  thumbs_up: number;
  thumbs_down: number;
  down_reasons: Partial<Record<FeedbackReason, number>>;
}

export type FeedbackReason = "too_easy" | "too_hard" | "ambiguous" | "off_material";

// 복습 허브의 측정값 — 실제 복습 기록과 FSRS 예정일만(예측 점수·확률 없음)
export interface ReviewHubStatsOut {
  days: number;
  total_reviews: number;
  total_correct: number;
  period_reviews: number;
  period_correct: number;
  reviewed_today: number;
  streak: number;
  daily: { date: string; total: number; correct: number }[];
  cards: CardBucketsOut;
  forecast: { date: string; count: number }[];
  documents: DocumentReviewStatsOut[];
  missed: { entity_id: string; name: string; misses: number; total: number }[];
}

export interface MergeSuggestionOut {
  id: string;
  entity_a: { id: string; name: string | null };
  entity_b: { id: string; name: string | null };
  similarity: number;
  llm_verdict: string | null;
  created_at: string;
}

export interface TagStatOut {
  tag: string;
  total: number;
  correct: number;
  accuracy: number;
}

// --- 그래프 탐색 뷰 ---
export type NodeState = "weak" | "due" | "learning" | "mastered" | "unlearned" | "isolated"; // learning = 복습했지만 아직 성숙 전

export interface GraphNode {
  id: string;
  label: string;
  kind: "entity" | "atomic";
  pagerank: number;
  community: number;
  fragility: number | null;
  degree: number;
  state: NodeState;
  card_count: number;
  prereq_depth: number | null;
  category: string | null;
  source_ids: string[];
  // 품질 신호(2026-10-07) — 측정값만, 판정은 디버그 패널의 임계값
  mention_count?: number;
  doc_count?: number;
  code_like?: boolean;
}

export interface GraphEdge {
  source: string;
  target: string;
  predicate: Predicate;
  cross_cluster: boolean;
  confidence?: number; // LLM 관계 확신도
  support?: number; // 양 끝 개념이 같은 원자문서에 함께 나온 횟수
  tier?: "strict" | "relaxed" | null; // 학습 골격 간선 등급 — relaxed는 '넓게 보기'에서만
}

export interface GraphClusterOut {
  community: number;
  label: string;
  size: number;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
  categories: string[];
  sources: { id: string; filename: string }[];
  clusters: GraphClusterOut[];
  total_nodes: number;
  sampled: boolean;
  budget: number;
  computed_at: string | null;
}

export interface GraphNeighborOut {
  id: string;
  name: string;
  state: NodeState;
  fragility: number | null;
  cross_cluster: boolean;
  weaker_than_self: boolean;
}

// 개념의 쉬운 설명 — doc은 자료 근거(쪽으로), general은 자료 밖 일반 설명
export interface ExplainSentenceOut {
  kind: "doc" | "general";
  text: string;
  atomic_id: string | null;
  source_id: string | null;
  page: number | null;
}

export interface ConceptExplainOut {
  entity_id: string;
  lang: string;
  sentences: ExplainSentenceOut[];
  created_at: string;
}

export interface GraphNodeDetailOut {
  id: string;
  name: string;
  community: number;
  cluster_label: string;
  state: NodeState;
  fragility: number | null;
  card_count: number;
  due_card_count: number;
  reviews_total: number;     // 이 개념 카드를 실제로 푼 횟수(측정값)
  reviews_correct: number;   // 그중 '좋음'·'쉬움'으로 맞힌 횟수
  pagerank: number;
  degree: number;
  prerequisites: GraphNeighborOut[];
  dependents: GraphNeighborOut[];
  parents: GraphNeighborOut[];
  children: GraphNeighborOut[];
  related: GraphNeighborOut[];
  contradicts: GraphNeighborOut[];
  kinds: GraphNeighborOut[];
  instances: GraphNeighborOut[];
  next_steps: GraphNeighborOut[];
  prev_steps: GraphNeighborOut[];
  used_for: GraphNeighborOut[];
  uses: GraphNeighborOut[];
  atomics: { id: string; title: string; source_id: string; page?: number | null; anchor_text?: string | null }[];
  computed_at: string | null;
  // 핵심 설명 — 이 개념을 직접 설명하는 원자문서 첫 1~2문장(LLM 생성 아님)
  explanation?: string | null;
  explanation_kind?: string | null;
  explanation_atomic_id?: string | null;
}

// 복습 세션이 건드린 개념의 현재 학습 상태(그래프와 같은 규칙) — 세션 전후 비교
export interface ConceptLearningOut {
  id: string;
  name: string;
  state: NodeState;
  fragility: number | null;
  card_count: number;
}

// --- 할 일·마일스톤·학습 보조 ---
export type TaskStatus = "backlog" | "todo" | "doing" | "done";
export type Recurrence = "daily" | "weekdays" | "weekly" | "monthly";
export type MilestoneKind = "exam" | "deadline" | "event" | "goal";

export interface ChecklistItem {
  text: string;
  done: boolean;
}

export interface TaskLink {
  id: string;
  name: string;
  state?: NodeState | null;
}

export interface Task {
  id: string;
  title: string;
  notes: string | null;
  status: TaskStatus;
  priority: number; // 0 없음 · 1 낮음 · 2 보통 · 3 높음 · 4 긴급
  start_date: string | null; // YYYY-MM-DD(현지 날짜)
  due_date: string | null;
  due_time: string | null; // HH:MM:SS
  position: number;
  tags: string[];
  checklist: ChecklistItem[];
  recurrence: Recurrence | null;
  milestone_id: string | null;
  collection_id?: string | null; // 과목(노트북, 0039) — 마일스톤에 걸면 그 마일스톤의 과목
  source: TaskLink | null;
  entity: TaskLink | null;
  completed_at: string | null;
  created_at: string;
  spawned_id?: string | null;
  origin?: "user" | "agent"; // agent = 에이전트 제안을 승인해서 생김
}

export type TaskInput = Partial<Omit<Task, "id" | "source" | "entity" | "completed_at" | "created_at" | "spawned_id" | "origin">> & {
  source_id?: string | null;
  entity_id?: string | null;
};

export interface Milestone {
  id: string;
  title: string;
  kind: MilestoneKind;
  date: string;
  start_time?: string | null; // HH:MM — 스터디·동아리처럼 시각이 있는 일정(0039)
  notes: string | null;
  source_ids: string[];
  collection_id?: string | null; // 과목(노트북, 0039)
  task_total: number;
  task_done: number;
}

export interface Readiness {
  milestone_id: string;
  title: string;
  kind: MilestoneKind;
  date: string;
  days_left: number;
  total: number;
  mature: number;
  learning: number;
  new: number;
  weak: number;
  per_day: number | null;
}

export interface LearningAssist {
  today: string;
  due_today: number;
  forecast: { date: string; count: number }[];
  milestones: Readiness[];
  weak_topics: { community: number; label: string; weak_card_count: number }[];
}

// --- 원문 뷰어·문서별 학습 지도 ---
export interface DocumentTextOut {
  source_id: string;
  filename: string;
  file_type: string;
  text: string;
}

export interface MapConceptOut {
  id: string;
  name: string;
  state: NodeState | null;
  explanation: string | null;
  explanation_kind: string | null;
  atomic_id: string | null;
  page: number | null;
  anchor_text: string | null;
  requires: string[];
  children: MapConceptOut[];
  importance?: "core" | "support" | null; // 학습 골격이 있을 때만
  kind?: string | null;
}

export interface MapGroupOut {
  key: number;
  label: string;
  prior: boolean; // 다른 자료에서 이어지는 선수 지식 묶음
  concepts: MapConceptOut[];
}

export interface DocumentMapOut {
  source_id: string;
  filename: string;
  file_type: string;
  status: string;
  page_count: number | null;
  warning: string | null;
  concept_count: number;
  profile?: DocProfile | null;
  profile_source?: "auto" | "user" | null;
  top_concepts: { id: string; name: string }[];
  groups: MapGroupOut[];
  skeleton?: boolean; // 학습 골격 — groups가 골격 주제(가르치는 순서)
  summary?: string | null; // 이 문서가 가르치는 것 한 문장
  background?: string[]; // 배경 지식 — 노드가 아니다
  // 라우터가 고른 워크플로: concepts(개념 지도) | expressions(언어 습득형 — 단원별 표현 목록)
  mode?: "concepts" | "expressions";
  workflow?: "concepts" | "expressions" | null;
  expressions?: MapExpressionUnitOut[];
}

export interface MapExpressionOut {
  text: string; // 원문 대조 검증 통과(대상 언어 그대로)
  gloss: string; // 모델이 쓴 뜻 — 검증 대상 아님(화면에 표시)
  kind: "expression" | "pattern" | "vocab" | string;
  importance: "core" | "support" | string;
  example: string | null;
  atomic_id: string | null;
  page: number | null;
  anchor_text: string | null;
}

export interface MapExpressionUnitOut {
  title: string;
  items: MapExpressionOut[];
}

// --- 개념 검수 — 사람이 골격 개념을 고친다(HITL) ---
export type ReviewAction = "rename" | "define" | "remove" | "restore" | "move" | "confirm" | "unconfirm";
export type ReviewChange = "added" | "removed" | "renamed" | "edited" | "moved";

export interface ReviewConceptOut {
  cid: string;
  name: string;
  original_name: string | null;
  definition: string | null;
  definition_source: "user" | "model" | "atom" | "none";
  kind: string | null;
  importance: string | null;
  origin: "auto" | "user";
  removed: boolean;
  confirmed: boolean;
  changes: ReviewChange[];
  entity_id: string | null;
  page: number | null;
}

export interface ReviewTopicOut {
  index: number;
  title: string;
  concepts: ReviewConceptOut[];
}

export interface ReviewStatsOut {
  total_auto: number;
  kept: number;
  renamed: number;
  edited: number;
  moved: number;
  removed: number;
  added: number;
  confirmed: number;
  reviewed: number;
  adoption: number | null;
}

export interface ConceptReviewOut {
  source_id: string;
  reviewed_at: string | null;
  topics: ReviewTopicOut[];
  stats: ReviewStatsOut;
}

// 개념 추가 후보(GET /documents/{id}/review/suggestions) — 추가는 사람이 누를 때만
export interface ConceptSuggestionOut {
  name: string;
  reason: string;
  score: number;
  atom_count: number;
  in_heading: boolean;
  topic: number;
  topic_title: string;
  atomic_id: string;
  page: number | null;
}

export interface ConceptReviewEdit {
  action: ReviewAction;
  name?: string;
  definition?: string;
  topic?: number;
}

// --- 노트북 수업 화면(alembic 0024) ---
export interface TranscriptSegmentOut {
  id: string;
  seq: number;
  t_start_ms: number;
  t_end_ms: number;
  text: string;
  page: number | null;              // 이 조각이 가리키는 쪽(1-기준)
  source_id?: string | null;        // 그 쪽의 자료(0031 — 이전 조각은 녹음의 자료)
  page_by?: "speech" | "view" | null; // speech = 말 내용으로 찾은 쪽 · view = 학생이 보던 쪽
  lang?: "ko" | "en" | "mixed" | null; // 글자 비율로 본 조각 언어(12-03)
}

export interface RecordingOut {
  id: string;
  collection_id: string | null;
  source_id: string | null;
  title: string;
  status: "recording" | "stopped" | string;
  duration_ms: number;
  started_at: string;
  ended_at: string | null;
  segment_count: number;
  segments: TranscriptSegmentOut[];
  course_info_at?: string | null; // 수업 정보를 뽑은 때(비면 아직)
}

// 수업 정보(alembic 0026) — 녹음에서 뽑은 과제·시험·공지·교수님 팁·일정 변경
export interface CourseItemOut {
  id: string;
  collection_id: string;
  kind: "assignment" | "exam" | "notice" | "tip" | "schedule" | string;
  title: string;
  detail: string;
  due_text: string | null;
  due_date: string | null;
  quote: string;
  origin: string;
  recording_id: string | null;
  t_ms: number | null;
  page: number | null;
  said_on: string | null;
  updates: number;
  mentions: CourseMentionOut[];   // 언급된 때마다(오래된 것부터, 마지막 = 지금 내용의 근거)
}

export interface CourseMentionOut {
  recording_id: string | null;   // 2026-11-17 전에 고쳐진 항목의 옛 언급은 없다
  t_ms: number | null;
  page: number | null;
  said_on: string | null;
  quote: string;
}

// 필기 획 — 좌표는 쪽 크기 기준 0~1, 세 번째 값은 펜 압력
export interface InkStroke {
  tool: "pen" | "highlighter";
  color: string;
  size: number;
  points: [number, number, number][];
}

export interface PageNoteOut {
  id: string;
  source_id: string;
  page: number;
  x: number;
  y: number;
  text: string;
  kind: "user" | "agent" | string;
  recording_id: string | null;
  t_ms: number | null;
  quote?: string | null; // 도우미 메모가 근거로 삼은 녹음 말 — 슬라이드 줄 맞추기용
  anchor?: string | null; // 도우미 메모가 가리킨 슬라이드 줄(서버가 슬라이드에 있는 것만 넘긴다) — quote보다 먼저
}

// 스튜디오 퀴즈(alembic 0025) — 누르면 만든다, FSRS 카드와 따로
export interface QuizItemOut {
  id: string;
  question: string;
  choices: string[];
  answer_index: number;
  explanation: string;
  rationales?: string[]; // 보기마다 맞고 틀린 이유(0041) — 예전 문항은 빈 목록
  hint?: string | null;
  source_id: string;
  page: number | null;
  reused: boolean;
}

export interface QuizOut {
  id: string;
  collection_id: string | null;
  title: string;
  focus: "all" | "weak";
  created_at: string;
  n: number;
  reused: number;
  last_correct: number | null;
  last_total: number | null;
  attempts: number;
  items: QuizItemOut[];
}

// 사용량 한도 — 5시간 창 + 주 한도, %와 초기화 시각만
export interface UsageLimitsOut {
  enabled: boolean;
  window_pct: number;
  window_resets_at: string | null;
  week_pct: number;
  week_resets_at: string | null;
  blocked: boolean;
  unit_pct: Record<string, number>;
  window_usd: number; // 5시간 창 한도 — 문서 처리 확인 창이 '이 자료 ≈ n%'를 센다
  judge_questions_used: number; // 이번 5시간 창에서 상위 모델로 답한 질문 수
  judge_questions_cap: number; // 0 = 상한 없음
}

// 사용량 요약(GET /usage, 0.6) — 설정 › 사용량
export interface UsageOut {
  days: number;
  calls: number;
  cost_usd: number;
  unpriced_calls: number;
  assistant_runs: number;
  by_purpose: { key: string; calls: number; cost_usd: number; prompt_tokens: number; completion_tokens: number }[];
  by_day: { day: string; calls: number; cost_usd: number }[];
  by_source: { source_id: string; filename: string | null; calls: number; cost_usd: number }[];
}

// --- 모의고사(alembic 0035, P0-3) — 족보·출제 경향 메모(선택)로 분석한 스타일대로 만든 시험지 ---
export type MockKind = "mcq" | "short" | "essay";
export interface MockExamStyle {
  mcq: number;
  short: number;
  essay: number;
  difficulty: "easy" | "medium" | "hard";
  tips: string[];
  emphasis: string[];
}
export interface MockExamItemOut {
  id: string;
  kind: MockKind;
  question: string;
  choices: string[];
  answer_index: number | null;
  answer: string;
  accept: string[];
  rubric: string[];
  explanation: string;
  source_id: string | null;
  page: number | null;
  entity_ids: string[];
}
export interface MockExamOut {
  id: string;
  collection_id: string | null;
  title: string;
  style: MockExamStyle;
  hint: string | null;
  from_past: boolean;
  time_limit_min: number | null;
  created_at: string;
  n: number;
  attempts: number;
  last_score: number | null;
  items?: MockExamItemOut[];
}
export interface MockAttemptOut {
  score: number;
  total: number;
  results: { item_id: string; score: number; auto: boolean }[];
}

// --- 수업 시간표(alembic 0036) — weekday 0 = 월요일, 시각 "HH:MM" ---
export interface ClassSlot {
  id: string;
  collection_id: string;
  weekday: number;
  start: string;
  end: string;
  location?: string | null;
  professor?: string | null;
}

/** 에브리타임식 수업 하나(0039) — 노트북 + 요일·시각 여러 칸. collection_id가 없으면 name으로 노트북을 만든다. */
export interface CourseIn {
  collection_id?: string | null;
  name?: string | null;
  professor?: string | null;
  times: { weekday: number; start: string; end: string; location?: string | null }[];
}

// --- 스튜디오 결과물(alembic 0037, -7) — 줄은 인용 검증 통과분, 오디오 연결 말만 근거 없음 ---
export type StudioDocKind = "guide" | "briefing" | "infographic" | "audio" | "video" | "slides";
export interface StudioLineOut {
  text: string;
  label: string | null;
  speaker: string | null;
  source_id: string | null;
  page: number | null;
}
export interface StudioDocOut {
  id: string;
  collection_id: string;
  kind: StudioDocKind;
  title: string;
  created_at: string;
  dropped: number;
  sections?: { heading: string; lines: StudioLineOut[] }[] | null;
  audio_seconds?: number | null;   // 합성한 mp3 길이(오디오 개요) — 없으면 브라우저 음성으로 읽는다
  audio_starts?: number[] | null;  // 대사 줄마다(영상은 장마다) 시작 초
  slide_count?: number | null;     // 슬라이드·영상 — 장 수(그림은 /studio/{id}/slides/{n})
  slides?: StudioSlide[] | null;
  assets?: string[];               // deck.pdf · deck.pptx · video.mp4
}

export interface StudioSlide {
  layout: "title" | "agenda" | "summary" | "bullets" | "flow" | "compare" | "stat";
  heading: string;
  narration?: string;
  points: { text: string; label?: string | null }[];
}

// --- 관리 화면(-8, 읽기 전용) — 이메일은 가려서 온다 ---
export interface AdminCostRow { key: string; usd: number; calls: number }
export interface AdminOverviewOut {
  generated_at: string;
  environment: string;
  llm_provider: string;
  models: Record<string, string>;
  users: { total: number; new_7d: number; active_7d: number; with_access: number };
  codes: { issued: number; used: number; revoked: number };
  cost_today: number;
  cost_7d: number;
  cost_30d: number;
  daily_cap: number;
  by_agent_today: AdminCostRow[];
  days: { day: string; usd: number }[];
  top_users_7d: AdminCostRow[];
  llm_failed_24h: number;
  runs_failed_24h: number;
  docs_failed_7d: number;
  recent_failures: { at: string; agent: string; purpose: string; error: string }[];
}
